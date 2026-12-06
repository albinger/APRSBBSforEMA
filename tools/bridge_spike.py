#!/usr/bin/env python3
"""
APRS BBS for EMS -- MQTT retained-store bench test ("bridge spike").

Question this answers: can Mosquitto retained messages, replicated over
bridges, act as the statewide store for BBS records? See
docs/FEDERATION_DESIGN.md section 4 (storage model).

What it does
------------
Starts THREE throw-away Mosquitto brokers on this machine (your real broker on
port 1883 is not touched):

    node A  (port 18831) --bridge--> hub H (port 18830) <--bridge-- node B (port 18832)

Then runs twelve tests (propagation, duplicates, expiry, delete, store-and-forward,
"zombie" resurrection of deleted records, crash durability, and T11/T12: the
tombstone + re-assert fix for zombies) and prints a
PASS/FAIL table. Logs and a results.json are kept in ./spike-results-<time>/ so
you can review them or send them back for analysis.

Requirements (Raspberry Pi OS):
    sudo apt install mosquitto
    ./venv/bin/pip install "paho-mqtt>=2.0"

Run as your NORMAL user (not sudo), from the repo directory:
    ./venv/bin/python tools/bridge_spike.py
    ./venv/bin/python tools/bridge_spike.py --bridge-proto mqttv311   # compare
    ./venv/bin/python tools/bridge_spike.py --tests T11,T12           # subset

Takes about 4-5 minutes for all tests.
"""
import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

try:
    import paho.mqtt.client as mqtt
    from paho.mqtt.packettypes import PacketTypes
    from paho.mqtt.properties import Properties
except ImportError:
    sys.exit('paho-mqtt is not installed. Run:  ./venv/bin/pip install "paho-mqtt>=2.0"')

if not hasattr(mqtt, "CallbackAPIVersion"):
    sys.exit("paho-mqtt 2.x is required. Run:  ./venv/bin/pip install -U \"paho-mqtt>=2.0\"")

HOST = "127.0.0.1"
PORT_H, PORT_A, PORT_B = 18830, 18831, 18832
ROOT = "emsbbs/test/v1"
REC = f"{ROOT}/bulletin/state"     # records: REC/<origin>/<seq>
PROBE = f"{ROOT}/probe"            # link checks, excluded from record snapshots

EXPIRY_S = 10        # message expiry used in expiry tests
SETTLE_S = 6         # time to let bridges settle before checking a negative result
LINK_TIMEOUT_S = 45  # max wait for a bridge to (re)connect


# ----------------------------------------------------------------------------
# Broker process management
# ----------------------------------------------------------------------------
def find_mosquitto():
    for cand in (shutil.which("mosquitto"), "/usr/sbin/mosquitto", "/usr/local/sbin/mosquitto"):
        if cand and os.path.exists(cand):
            return cand
    sys.exit("mosquitto not found. Run:  sudo apt install mosquitto")


class Broker:
    def __init__(self, name, port, workdir, mosq, bridge_to=None, bridge_proto="mqttv50"):
        self.name, self.port, self.mosq = name, port, mosq
        self.dir = workdir / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.conf = self.dir / "mosquitto.conf"
        self.log = self.dir / "mosquitto.log"
        self.proc = None
        lines = [
            f"# bench-test broker {name}",
            f"listener {port} {HOST}",
            "allow_anonymous true",
            "persistence true",
            f"persistence_location {self.dir}/",
            # save to disk after every change (durability on power loss)
            "autosave_on_changes true",
            "autosave_interval 1",
            "max_queued_messages 10000",
            f"log_dest file {self.log}",
            "log_type all",
            "log_timestamp_format %Y-%m-%dT%H:%M:%S",
        ]
        if bridge_to:
            lines += [
                "",
                "connection hub",
                f"address {HOST}:{bridge_to}",
                f"bridge_protocol_version {bridge_proto}",
                "cleansession false",
                f"remote_clientid bridge-{name}",
                f"local_clientid bridge-{name}-local",
                "try_private true",
                "restart_timeout 1 5",
                f"topic {ROOT}/# both 1",
            ]
        self.conf.write_text("\n".join(lines) + "\n")

    def start(self):
        logf = open(self.dir / "stdout.log", "a")
        self.proc = subprocess.Popen([self.mosq, "-c", str(self.conf)],
                                     stdout=logf, stderr=subprocess.STDOUT)
        deadline = time.time() + 10
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"broker {self.name} exited; see {self.log} and stdout.log")
            try:
                with socket.create_connection((HOST, self.port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError(f"broker {self.name} did not open port {self.port}")

    def stop(self, sig=signal.SIGTERM):
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(sig)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None
        time.sleep(0.5)

    def kill(self):
        self.stop(signal.SIGKILL)


# ----------------------------------------------------------------------------
# MQTT helpers (paho-mqtt 2.x, MQTT v5)
# ----------------------------------------------------------------------------
_cid = 0


def _client(port):
    global _cid
    _cid += 1
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"spike-{_cid}",
                    protocol=mqtt.MQTTv5)
    ready = threading.Event()
    c.on_connect = lambda cl, ud, flags, rc, props: ready.set()
    c.connect(HOST, port, keepalive=30, clean_start=True)
    c.loop_start()
    if not ready.wait(5):
        c.loop_stop()
        raise RuntimeError(f"could not connect to port {port}")
    return c


def publish(port, topic, payload, expiry=None):
    """Retained QoS1 publish; returns after the broker PUBACKs."""
    c = _client(port)
    props = None
    if expiry:
        props = Properties(PacketTypes.PUBLISH)
        props.MessageExpiryInterval = int(expiry)
    data = payload.encode() if isinstance(payload, str) else payload
    info = c.publish(topic, data, qos=1, retain=True, properties=props)
    info.wait_for_publish(timeout=5)
    ok = info.is_published()
    c.disconnect()
    c.loop_stop()
    if not ok:
        raise RuntimeError(f"publish to {port} {topic} not acknowledged")


def delete(port, topic):
    publish(port, topic, b"")


def snapshot(port, filt=f"{REC}/#", wait=1.5):
    """Fresh subscription; returns {topic: {payload, retain, expiry_left}} of retained records."""
    got = {}
    c = _client(port)

    def on_msg(cl, ud, msg):
        if msg.payload:
            left = getattr(msg.properties, "MessageExpiryInterval", None) if msg.properties else None
            got[msg.topic] = {"payload": msg.payload.decode(errors="replace"),
                              "retain": bool(msg.retain), "expiry_left": left}
    c.on_message = on_msg
    c.subscribe(filt, qos=1)
    time.sleep(wait)
    c.disconnect()
    c.loop_stop()
    return got


class Listener:
    """Live subscriber that counts deliveries per topic."""

    def __init__(self, port, filt=f"{REC}/#"):
        self.counts = {}
        self.c = _client(port)
        self.c.on_message = self._on
        self.c.subscribe(filt, qos=1)
        time.sleep(0.5)

    def _on(self, cl, ud, msg):
        self.counts[msg.topic] = self.counts.get(msg.topic, 0) + 1

    def close(self):
        self.c.disconnect()
        self.c.loop_stop()


def wait_until(fn, timeout, interval=1.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if fn():
            return True
        time.sleep(interval)
    return False


_probe = 0


def wait_link(src_port, dst_port, timeout=LINK_TIMEOUT_S):
    """Publish a probe on src and wait until it is visible on dst."""
    global _probe
    _probe += 1
    t = f"{PROBE}/{_probe}"
    publish(src_port, t, f"probe {_probe}")
    ok = wait_until(lambda: t in snapshot(dst_port, f"{PROBE}/#", wait=0.7), timeout, 0.5)
    delete(src_port, t)
    return ok


def where(topic, brokers):
    return [b.name for b in brokers if topic in snapshot(b.port)]




class Reasserter:
    """Stand-in for the BBS app on the node that issued a delete: if the deleted
    record (anything that is not the tombstone) shows up on its broker, publish
    the tombstone again."""

    def __init__(self, port, topic, tomb):
        self.port, self.topic, self.tomb, self.count = port, topic, tomb, 0
        self.c = _client(port)
        self.c.on_message = self._on
        self.c.subscribe(topic, qos=1)
        time.sleep(0.5)

    def _on(self, cl, ud, msg):
        if msg.payload and b"tombstone" not in msg.payload:
            self.count += 1
            cl.publish(self.topic, self.tomb.encode(), qos=1, retain=True)

    def close(self):
        self.c.disconnect()
        self.c.loop_stop()

# ----------------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------------
def run(args):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        sys.exit("Run as your normal user, not root/sudo (mosquitto would drop privileges "
                 "and could not write the test directories).")
    mosq = find_mosquitto()
    ver = subprocess.run([mosq, "-h"], capture_output=True, text=True).stdout.splitlines()
    ver = ver[0] if ver else "unknown"

    work = Path.cwd() / f"spike-results-{datetime.now():%Y%m%d-%H%M%S}"
    work.mkdir()
    H = Broker("H", PORT_H, work, mosq)
    A = Broker("A", PORT_A, work, mosq, bridge_to=PORT_H, bridge_proto=args.bridge_proto)
    B = Broker("B", PORT_B, work, mosq, bridge_to=PORT_H, bridge_proto=args.bridge_proto)
    allb = [A, H, B]
    results = []

    def record(tid, name, passed, detail):
        results.append({"id": tid, "name": name, "pass": bool(passed), "detail": detail})
        print(f"  {'PASS' if passed else 'FAIL'}  {tid} {name}  -- {detail}", flush=True)

    def want(tid):
        return not args.tests or tid in args.tests

    def tombstone_test(tid, name, offline):
        """Like T7/T8, but delete = retained TOMBSTONE record, and a 'reasserter' on node A
        (the node that issued the delete) re-publishes the tombstone whenever the deleted
        record reappears on A. This is the mitigation in FEDERATION_DESIGN 4.5."""
        n = tid[1:].zfill(6)
        t = f"{REC}/A/{n}"
        original = json.dumps({"id": f"A-{n}", "type": "bulletin", "text": f"{tid} original"})
        tomb = json.dumps({"id": f"A-{n}", "type": "tombstone", "ref": f"A-{n}"})
        publish(PORT_A, t, original)
        wait_until(lambda: t in snapshot(PORT_B), 15)
        offline.stop()
        publish(PORT_A, t, tomb)                      # the delete
        r = Reasserter(PORT_A, t, tomb)
        time.sleep(1)
        offline.start()
        wait_link(PORT_A, PORT_B)
        wait_link(PORT_B, PORT_A)
        time.sleep(SETTLE_S + 4)
        states = {}
        for b in allb:
            p = snapshot(b.port).get(t, {}).get("payload")
            states[b.name] = "tombstone" if p and "tombstone" in p else ("ORIGINAL" if p else "absent")
        r.close()
        ok = all(v == "tombstone" for v in states.values())
        record(tid, name, ok, f"final state {states}; tombstone re-published {r.count}x")

    print(f"mosquitto: {ver}\nbridge protocol: {args.bridge_proto}\ntests: {','.join(args.tests) if args.tests else 'all'}\nwork dir: {work}\n")
    try:
        for b in (H, A, B):
            b.start()
        if not (wait_link(PORT_A, PORT_B) and wait_link(PORT_B, PORT_A)):
            raise RuntimeError("bridges A<->H<->B never came up; check */mosquitto.log")
        print("brokers up, bridges connected\n")

        if want("T1"):
            # T1 propagation with retain flag preserved ---------------------------
            t = f"{REC}/A/000001"
            publish(PORT_A, t, "T1 shelter open")
            ok = wait_until(lambda: t in snapshot(PORT_B), 15)
            snap = snapshot(PORT_B)
            record("T1", "retained record reaches other node", ok and snap.get(t, {}).get("retain"),
                   f"on B: {snap.get(t)}; present on: {where(t, allb)}")

        if want("T2"):
            # T2 exactly one delivery, no echo -------------------------------------
            la, lb = Listener(PORT_A), Listener(PORT_B)
            t = f"{REC}/A/000002"
            publish(PORT_A, t, "T2 count me once")
            time.sleep(SETTLE_S)
            ca, cb = la.counts.get(t, 0), lb.counts.get(t, 0)
            la.close(); lb.close()
            record("T2", "one delivery per node, no echo loop", ca == 1 and cb == 1,
                   f"deliveries: A={ca} B={cb} (expect 1/1)")

        if want("T3"):
            # T3 expiry propagates and is enforced everywhere -----------------------
            t = f"{REC}/A/000003"
            publish(PORT_A, t, "T3 expires soon", expiry=EXPIRY_S)
            arrived = wait_until(lambda: t in snapshot(PORT_B), 8, 0.5)
            left = snapshot(PORT_B).get(t, {}).get("expiry_left")
            time.sleep(EXPIRY_S + 3)
            still = where(t, allb)
            record("T3", "expiry carried over bridge and enforced", arrived and left and not still,
                   f"arrived on B={arrived}, expiry_left on B={left}, still present after expiry on: {still}")

        if want("T4"):
            # T4 delete (empty retained) propagates ----------------------------------
            t = f"{REC}/A/000001"
            delete(PORT_A, t)
            gone = wait_until(lambda: not where(t, allb), 15)
            record("T4", "delete propagates to all brokers", gone, f"present on: {where(t, allb)}")

        if want("T5"):
            # T5 hub down: store-and-forward via node bridge queue -------------------
            H.stop()
            t = f"{REC}/A/000005"
            publish(PORT_A, t, "T5 posted while hub down")
            time.sleep(2)
            H.start()
            ok = wait_until(lambda: t in snapshot(PORT_B), LINK_TIMEOUT_S)
            record("T5", "post while hub down arrives after restore", ok, f"present on: {where(t, allb)}")

        if want("T6"):
            # T6 destination node down: hub queues for it ---------------------------
            B.stop()
            t = f"{REC}/A/000006"
            publish(PORT_A, t, "T6 posted while B down")
            wait_until(lambda: t in snapshot(PORT_H), 15)
            B.start()
            ok = wait_until(lambda: t in snapshot(PORT_B), LINK_TIMEOUT_S)
            record("T6", "post while other node down arrives after restore", ok,
                   f"present on: {where(t, allb)}")

        if want("T7"):
            # T7 ZOMBIE: delete while a node is offline -----------------------------
            t = f"{REC}/A/000007"
            publish(PORT_A, t, "T7 will be deleted while B is down")
            wait_until(lambda: t in snapshot(PORT_B), 15)
            B.stop()
            delete(PORT_A, t)
            wait_until(lambda: t not in snapshot(PORT_H), 15)
            B.start()
            wait_link(PORT_B, PORT_A)
            time.sleep(SETTLE_S)
            still = where(t, allb)
            record("T7", "deleted record does NOT come back when offline node returns", not still,
                   f"present on: {still or 'none'} (any presence = resurrected/stale)")

        if want("T8"):
            # T8 ZOMBIE: delete while the hub is offline ----------------------------
            t = f"{REC}/A/000008"
            publish(PORT_A, t, "T8 will be deleted while hub is down")
            wait_until(lambda: t in snapshot(PORT_B), 15)
            H.stop()
            delete(PORT_A, t)
            time.sleep(1)
            H.start()
            wait_link(PORT_A, PORT_B)
            time.sleep(SETTLE_S)
            still = where(t, allb)
            record("T8", "deleted record does NOT come back when hub returns", not still,
                   f"present on: {still or 'none'} (any presence = resurrected/stale)")

        if want("T9"):
            # T9 crash durability (SIGKILL right after PUBACK) -----------------------
            t = f"{REC}/A/000009"
            publish(PORT_A, t, "T9 must survive power loss")
            time.sleep(0.5)
            A.kill()
            A.start()
            ok = t in snapshot(PORT_A)
            wait_link(PORT_A, PORT_B)
            record("T9", "record survives broker crash (kill -9) 0.5 s after publish", ok,
                   f"present on: {where(t, allb)}")

        if want("T10"):
            # T10 expiry while a broker is down ---------------------------------------
            t = f"{REC}/A/000010"
            publish(PORT_A, t, "T10 expires while B is down", expiry=EXPIRY_S)
            wait_until(lambda: t in snapshot(PORT_B), 8, 0.5)
            B.stop()
            time.sleep(EXPIRY_S + 4)
            B.start()
            early = t in snapshot(PORT_B, wait=1.0)   # before bridge resync matters
            wait_link(PORT_B, PORT_A)
            time.sleep(2)
            record("T10", "record expired during downtime is gone on restart", not early,
                   f"present on B right after restart={early}; now on: {where(t, allb) or 'none'}")

        # T11 tombstone + re-assert: delete while a node is offline ----------
        if want("T11"):
            tombstone_test("T11", "tombstone heals zombie when offline node returns", B)

        # T12 tombstone + re-assert: delete while the hub is offline -----------
        if want("T12"):
            tombstone_test("T12", "tombstone heals zombie when hub returns", H)

    except Exception as e:  # keep going to cleanup and report
        print(f"\nABORTED: {e}")
        results.append({"id": "ABORT", "name": "run aborted", "pass": False, "detail": str(e)})
    finally:
        for b in allb:
            b.stop()

    passed = sum(r["pass"] for r in results)
    print(f"\n{passed}/{len(results)} passed")
    (work / "results.json").write_text(json.dumps({
        "mosquitto": ver, "bridge_proto": args.bridge_proto, "tests": args.tests or "all",
        "paho": getattr(mqtt, "__version__", None) or _paho_version(),
        "python": sys.version.split()[0], "when": datetime.now().isoformat(),
        "results": results}, indent=2))
    print(f"results + broker logs: {work}")
    print("\nHow to read this: docs/FEDERATION_DESIGN.md section 4.6 says what each "
          "failure means for the design.")
    return 0 if passed == len(results) else 1


def _paho_version():
    try:
        from importlib.metadata import version
        return version("paho-mqtt")
    except Exception:
        return None


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--bridge-proto", choices=["mqttv50", "mqttv311"], default="mqttv50",
                    help="bridge protocol to test (default mqttv50)")
    ap.add_argument("--tests", type=lambda v: [x.strip().upper() for x in v.split(",") if x.strip()],
                    default=None, help="comma-separated subset, e.g. T11,T12 (T4 needs T1)")
    sys.exit(run(ap.parse_args()))
