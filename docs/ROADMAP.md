# Development Roadmap — APRS BBS for EMS

Each phase ends with something you can deploy and use. Don't start a phase until the previous
one has run on a real Pi + radio for at least a week. `R`-numbers refer to `CODE_REVIEW.md`;
`D`-numbers to the design decisions in `FEDERATION_DESIGN.md` §1.

Rough effort assumes evenings/weekends for one developer comfortable with Python.

---

## Phase 0 — Fork, baseline, and lab setup — ✅ **COMPLETE (2026-12-05)**

- [x] Fork upstream, set up `upstream` remote and branches
- [x] Upstream code running unchanged on the Pi; L/M/S/P/PU verified from a handheld

Remaining housekeeping, if not already done:
- [ ] Rename the GitHub repo to `APRS-BBS-for-EMS` (see `FORK_NOTES.md`)
- [ ] Install `deploy/ems-bbs.service` so it starts at boot

## Phase 1 — Hardening a standalone node  *(~2–3 weekends)*  ← **required before federation**

Goal: one regional node reliable enough for an activation, following D3–D5, D8 and D9.
Storage stays in SQLite for this phase; Phase 3 moves it to MQTT. Keep fixes small where Phase 3
will replace the code (e.g. the R7 timestamp fix).
Fixes that don't depend on the fork's design decisions (R2, R5, R7, R9–R12, R14) could also go
upstream as pull requests.

- [ ] Add `pytest` tests for `commands.handle_command()` and `database.py` *before* changing them (R20)
- [ ] Rename user-visible strings: startup banner and welcome text to "APRS BBS for EMS";
      add the "not for private traffic" notice to the help reply (D2)
- [ ] `--config` CLI argument; `DB_PATH`/`DATA_DIR` in config; absolute paths (R11)
- [ ] `logging` module; journald-friendly; audit log of posts, messages, rate-limit events (R12)
- [ ] **Respond-only radio (D4):** delete `send_direct_message()` and `send_bulletin()`; `S` no longer
      notifies; `PU` no longer transmits (R1, R6)
- [ ] Remove the unused ACK-tracking code; decide whether replies carry a msgno; only ACK incoming
      messages that have a msgno (R3, R4)
- [ ] Reconnect loop for the KISS connection (R10)
- [ ] Duplicate handling: radio auto-retry → resend cached reply; operator re-post → `Already posted` (R2)
- [ ] **Rate limiting, RF side:** `ratelimit.py`; per-callsign command and post limits; frames per
      reply, pacing, and frames/min caps (R21, R17)
- [ ] 67-char limits; capped/paged `L`; `R <id>`; `D <id>`; read status for messages (R5, R13)
- [ ] **Urgent = priority (D9):** `type='urgent'`, urgent first in `L` with `!`, `L U` filter (R8)
- [ ] Status hint in help/unknown replies: `2 URGENT, 9 bulletins, 1 msg for you`
- [ ] UTC timestamps; `0` = never expire; display local time (R7)
- [ ] Validate callsigns in `S` (R14)
- [ ] TOCALL lookup: timeout, bundled fallback, optional (R9)
- [ ] Fix help typo (R18); remove circular import (R19)

**Exit:** 7 days on the Pi with no unplanned restarts. A test with a digipeater in range creates no
duplicate posts. Re-sending the same `P` twice gives `Already posted`. A scripted flood of commands
from one call gets throttled while other users are still served. Pulling and restoring the KISS
connection recovers without intervention.

## Phase 2 — Storage bench test (gate) — ✅ **COMPLETE (2026-12-05): GO**

Verifies decision D10 (MQTT retained topics as the shared store) on real hardware.

- [x] On the Pi: `sudo apt install mosquitto` and `./venv/bin/pip install "paho-mqtt>=2.0"`
- [x] Run 1 (2026-12-05, Mosquitto 2.0.21, MQTT v5): 8/10. T1/T5/T9 pass → **GO**. T7/T8 zombies confirmed
- [x] Run 2 (MQTT v5, all tests): 10/12; T11/T12 pass, so the **tombstone fix is confirmed**
- [x] Run 3 (MQTT 3.1.1): 8/12; expiry lost across the bridge (T3, T10), so **v3.1.1 is rejected, v5 mandatory**
- [ ] Keep the `spike-results-*` folders; results are logged in FEDERATION_DESIGN §4.6.1

**Exit:** a documented go/no-go on D10, with the Mosquitto version that was tested.

## Phase 3 — Store refactor (MQTT-backed, still standalone)  *(~2 weekends)*

Moves the single node onto the new storage model **before** any linking, so federation becomes a
bridge config change plus statewide commands.

- [ ] Mosquitto as a required local service (`deploy/mosquitto/node-bridge.conf`, bridge section
      commented out); `autosave_on_changes` for durability
- [ ] `records.py`: build/validate/hash records, IDs `<NODE>-<seq>`, topic helpers (D7)
- [ ] `store.py`: paho-mqtt 2.x client (`CallbackAPIVersion.VERSION2`, MQTT v5) to localhost; publish
      retained with expiry and wait for PUBACK; startup load; live subscription
- [ ] `index.py`: SQLite index + local state (FEDERATION_DESIGN §10), WAL; rebuild from broker on startup
- [ ] `core.py` + parse-only `commands.py`; `radio.py` owns the one KISS connection (D3)
- [ ] Tombstones for `D <id>` (never empty-message deletes); re-assert live and at startup; expiry filtering in every query
- [ ] One-time migration: upstream `bulletins`/`messages` rows → local records
- [ ] Simulated KISS interface (`KISS_INTERFACE = SIM`) for testing without radios

**Exit:** all tests green; RF behavior identical to Phase 1. Deleting `bbs.db` and restarting loses no
bulletins or messages.

## Phase 4 — Statewide bulletins over MQTT  *(~2 weekends)*

- [ ] `[FEDERATION]` config; enable the bridge section (`topic emsbbs/<st>/v1/state/# both 1`, MQTT v5)
- [ ] Hub broker (`deploy/mosquitto/hub.conf`)
- [ ] `PS` / `PSU` commands (open to all, rate-limited); records under `…/state/bulletin/<NODE>/<seq>`
- [ ] **Rate limiting, federation side:** live-ingress limits per origin and per author, suppression,
      egress cap (FEDERATION_DESIGN §7.3–7.4)
- [ ] `L` tags `[ST]` / `[NE]`; `L S`, `L L`, `L U`; urgent sorts first
- [ ] Status topic with Last-Will; throttle state in status
- [ ] Tombstone re-assert for zombies (§4.5)

**Test plan:**
1. Two instances + three brokers on one machine (SIM interface), the same layout as the bench test.
2. Two Pis on the bench with real radios on different test frequencies, bridged through a hub.
3. Take one node's WAN down, post 5 bulletins on the other, restore the WAN: all 5 arrive exactly once.
4. Bring up a brand-new third node: it shows all current statewide bulletins within a minute.
5. Flood test: a script publishes 200 records as a fake node. Receivers suppress them and keep
   working, and the throttle shows in logs and status.
6. Retract a bulletin while a node is offline, then bring the node back: the bulletin stays gone.
7. Confirm nothing received over MQTT is ever transmitted on RF.

**Exit:** two regional nodes in the field for a month, used for at least one net or exercise.

## Phase 5 — Operations  *(~2 weekends)*

- [ ] `N` command: node status table from retained status topics
- [ ] Purge tool (`tools/purge_origin.py`): tombstone every record from a misbehaving origin or author
- [ ] Optional Ed25519 per-node signature (`sig`) for attribution (not access control)
- [ ] Health status: uptime, bridge queue/link state, last RF heard, rate-limit counters, version
- [ ] Nightly backup: `mosquitto.db` (the content) and `sqlite3 .backup` of `bbs.db` (local state)
- [ ] Install script or Ansible playbook for building new nodes reproducibly

## Phase 6 — Cross-node direct messages  *(~2 weekends)*

- [ ] `users` table populated on every RF interaction; retained `…/state/directory/<NODE>`
- [ ] `S <call>` routing: local → directory → `@NODE` explicit
- [ ] Messages as retained records under `…/state/msg/<TO_NODE>/<ORIGIN>/<seq>` (14-day expiry);
      indexed into the recipient's mailbox; **no RF notification** (D4)
- [ ] `D <id>` publishes a tombstone, so the message disappears statewide
- [ ] Destination node offline: nothing extra is needed, because the record waits retained on the
      hub until the node returns. Unknown recipient: reply `No such user - use CALL@NODE`

## Phase 7 — Exercise, document, deploy

- [ ] Use it in a Simulated Emergency Test (SET); write an after-action review; tune rate limits
- [ ] Operator quick-reference card (one page: commands, examples, the "not private" notice)
- [ ] Node operator runbook (install, update, backup, restore, troubleshooting)
- [ ] Power: UPS or battery; SSD boot or overlayfs to protect against power loss
- [ ] Version-compatibility rule: nodes accept `v` ≤ their own version; additive fields only

---

## Ideas parking lot (not scheduled)

- Meshtastic gateway (the upstream author also has a Meshtastic TC²-BBS; the same topics could link both)
- Check-in command for nets (`CI <status>`) with a roster export
- Bulletin categories (WX, ROADS, SHELTER, LOGISTICS)
- CSV export of the bulletin log for after-action reports
