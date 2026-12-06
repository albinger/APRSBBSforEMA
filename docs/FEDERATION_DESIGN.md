# APRS BBS for EMS — Federation Design (statewide linking of regional nodes over MQTT)

Status: **DRAFT v3** (2026-12-05). v3 adopts MQTT retained topics as the store for shared
content (decision D10). **Bench test complete 2026-12-05** (§4.6.1): D10 confirmed, MQTT v5
bridges mandatory, deletes are always tombstones.
Phase 0 complete.

> ⚠️ **NOT FOR PRIVATE COMMUNICATIONS.** Everything in this system — RF packets, MQTT traffic between
> nodes, and the data on every node — is **unencrypted plain text** and is copied to every
> regional node statewide. Do **not** use it for anything requiring privacy: patient/medical
> information, personal identifying information, victim or evacuee details, law-enforcement
> sensitive traffic, etc. Use an appropriate channel for those.

## 1. Design principles (decided)

| # | Decision | Consequence for the code |
|---|---|---|
| D1 | **No encryption anywhere.** All APRS and inter-node traffic is plain text. | No TLS on MQTT bridges; works the same over Internet, VPN or AREDN. |
| D2 | **Not for privacy-required comms** (banner above). | Short notice in help text and README. |
| D3 | **One radio per instance**, always via **KISS** (serial or TCP). | One KISS connection, owned by one module. |
| D4 | **The BBS never initiates RF transmissions.** It only *responds* to queries. | No "you have a message" packets, no BLN broadcasts, no beacons. Federation traffic never goes to RF. |
| D5 | **Retries are the operator's job.** | No outbound retry machinery. Re-sent commands must be safe (§6). |
| D6 | **Open system, governed by FCC licensing rules**, not access control. | No allow-lists, PINs, or broker accounts/ACLs. |
| D7 | **Signed / serialized / uniquely keyed records.** | Every record has `<origin>-<seq>` ID and a SHA-256 hash (§4.2). |
| D8 | **Rate limiting** is the control against a rogue node or misconfigured client. | Limits on RF and federation ingress/egress (§7). |
| D9 | **Urgent = priority only.** | Listed first and flagged in replies; never transmitted unsolicited. |
| D10 | **Content lives in MQTT; state lives in SQLite.** Each record is one retained MQTT message. Mosquitto bridges replicate it, and MQTT v5 expiry ages it out. SQLite keeps only node-local state plus a rebuildable index. | §4. *Confirmed by bench test 2026-12-05 (§4.6.1): MQTT v5 bridges mandatory; deletes are always tombstones.* |

## 2. Goals

| # | Goal | Phase |
|---|---|---|
| G1 | Each region runs its own BBS, reachable by RF, and works **fully standalone** when the link is down | 1 |
| G2 | **Statewide bulletins** posted at any node and available at every node | 3 |
| G3 | **Urgent bulletins sort first** and are flagged in replies | 3 |
| G4 | **Rate limiting** at every ingress (RF and MQTT) | 1 (RF), 3 (MQTT) |
| G5 | Node health visible statewide | 4 |
| G6 | **Direct messages between users on different nodes**; the recipient finds them with `M` | 5 |
| G7 | Posts made while the link is down are delivered when it returns; a new or long-offline node catches up automatically | 3 |

**Non-goals:** replacing Winlink, web UI, real-time chat, attachments, any private traffic.

## 3. Topology

```
        RF (VHF APRS, non-144.39)            IP link (Internet / AREDN / HamWAN / VPN) — plain text
 HTs ───────────────┐                       ┌──────────────────────────────────────┐
                    ▼                       │                                      │
         ┌───────────────────────┐          │       ┌──────────────────────┐       │
         │  Region NE  (Pi)      │          │       │  State hub broker    │       │
         │  1 radio via KISS     │          │       │  (Mosquitto, VPS or  │       │
         │  BBS  ◄──► local      │◄─bridge──┼──────►│   EOC server)        │◄──────┤
         │        mosquitto      │  MQTT v5 │       └──────────────────────┘       │
         │  (holds the records)  │          │                 ▲                    │
         └───────────────────────┘          │                 │ bridge             │
         ┌───────────────────────┐          │       ┌─────────┴────────────┐       │
         │  Region SW  (Pi) ...  │◄─bridge──┘       │  Region C  (Pi) ...  │◄──────┘
         └───────────────────────┘                  └──────────────────────┘
```

* Every node runs its own Mosquitto broker; the BBS only talks to `localhost:1883`.
* Each node's broker holds that node's **local** records plus a full copy of all **statewide**
  records. The hub holds the statewide set too, which is what lets new nodes catch up.
* RF and MQTT are separate paths. RF is request/response with users; MQTT only moves records
  between brokers. Nothing from MQTT is transmitted on RF unsolicited (D4).

## 4. Storage model (D10)

### 4.1 Content in MQTT, state in SQLite

| Lives in MQTT (retained, replicated) | Lives in SQLite (this node only) |
|---|---|
| Statewide bulletins | Index of current records (rebuildable from the broker) |
| Local bulletins (on a topic the bridge does not forward) | Short display IDs (`B12`) |
| Messages, local and cross-node | Per-user message state: read / deleted |
| Node status, user directory | Own sequence counter |
| Deletions (tombstones, §4.5) | Rate-limit counters, suppressed origins/authors |
| | Audit log, user last-seen |

Rule of thumb: **if another node needs it, or it must survive losing the SD card's SQLite file, it's
an MQTT record. If it describes this node's view or users, it's SQLite.** Deleting `bbs.db` loses
read flags and counters, but no bulletins or messages: the index rebuilds on startup.

### 4.2 Record format

One record = one retained QoS 1 message, JSON, UTF-8, ≤ 1 KB.

```json
{
  "v": 1,
  "id": "NE-000142",
  "origin_node": "NE",
  "seq": 142,
  "type": "bulletin",
  "scope": "state",
  "priority": "urgent",
  "author": "KD0ABC",
  "created": "2026-12-05T21:48:00Z",
  "expires": "2026-12-12T21:48:00Z",
  "text": "EOC activated Level 2. Nets on 146.82",
  "hash": "sha256:9f2c…"
}
```

* `id` = `<origin_node>-<seq>`; `seq` increases per origin and is stored in SQLite. On startup the
  node also scans its own retained records and continues from the higher of the two values.
* `hash` = SHA-256 over the canonical JSON of every other field (sorted keys, no whitespace).
  A record whose hash doesn't verify is ignored and logged.
* `expires` is in the JSON **and** sent as the MQTT v5 *Message Expiry Interval*, so the broker
  drops it and the app can check it as well.
* Messages (Phase 5) add `"to": "K0XYZ"`, `"to_node": "SW"`.

### 4.3 Topics

Root `emsbbs/<st>/v1` (`<st>` = state postal code, lower-case). Only `…/state/#` is bridged.

| Topic | Retained | Content |
|---|---|---|
| `…/state/bulletin/<ORIGIN>/<seq>` | yes | Statewide bulletin |
| `…/state/msg/<TO_NODE>/<ORIGIN>/<seq>` | yes | Cross-node direct message (Phase 5) |
| `…/state/status/<NODE>` | yes | online/offline (Last-Will), version, counts, throttle state |
| `…/state/directory/<NODE>` | yes | Callsigns active at that node in the last N days (Phase 5) |
| `…/local/<NODE>/bulletin/<seq>` | yes | Local bulletin (not bridged) |
| `…/local/<NODE>/msg/<CALL>/<seq>` | yes | Local direct message (not bridged) |

Bridge line on every node: `topic emsbbs/<st>/v1/state/# both 1` (see `deploy/mosquitto/`).

### 4.4 How the app uses the broker

* **Startup:** connect with MQTT v5 and subscribe to `emsbbs/<st>/v1/#`. The broker sends every
  retained record (flag `retain=1`). Verify the hash, upsert into the SQLite index, then drop index
  rows whose topic no longer exists (expired or deleted while the BBS was down).
  Bulk startup records do **not** count against rate limits; only live (`retain=0`) arrivals do.
* **Live:** each arriving record → verify → rate-limit check (§7.3) → index. A record from a
  throttled origin or author is indexed as `suppressed` and not shown to users.
* **Expiry:** MQTT does **not** notify anyone when a retained message expires. So every query
  filters on `expires < now`, and a daily cleanup removes expired index rows.
* **Posting:** RF command → rate limit and duplicate check → assign `seq` → build record and hash →
  publish retained to the local broker with expiry → **wait for PUBACK** → reply `Posted B12`.
  If the local broker doesn't confirm within 3 s, reply `BBS store busy, resend later` (D5).
  The bridge does the rest: store-and-forward, delivery to the hub and the other nodes.
* **No outbox table and no sync protocol.** The bridge queue covers outages. Retained-on-subscribe
  covers catch-up, which is the main simplification over design v2.

### 4.5 Deleting records

Most records simply **expire**. Explicit deletes (`D <id>`, retracting a bulletin) **must** use a **tombstone** (bench tests T7/T8 confirmed the zombie problem):
a retained record with the same topic, `"type":"tombstone"` and `"ref":"NE-000142"`, which keeps the
original expiry. A tombstone is used rather than an empty retained message because:

* an empty delete leaves nothing behind, so a stale copy that a reconnecting broker re-sends
  (a "zombie") can silently bring the record back (bench tests T7/T8);
* a tombstone is itself retained and replicated. Every node remembers tombstoned IDs in SQLite and
  never shows them again. The **node that issued the tombstone** re-publishes it if it ever sees the
  deleted record reappear on the broker, which self-heals zombies. (That node is the origin for a
  retracted bulletin, or the recipient's node for a deleted message.)

Tombstones expire along with the record they replace, so nothing accumulates. Re-assert runs both
live and at BBS startup (bench tests T11/T12 verified the mechanism).

### 4.6 Bench test gate — run `tools/bridge_spike.py` before Phase 3

The design depends on Mosquitto bridge behavior that hasn't been verified in this project yet. The
script starts three throw-away brokers (node A ↔ hub ↔ node B) on your Pi and runs twelve tests:

| Test | Checks | If it fails |
|---|---|---|
| T1 | Retained record crosses two bridges and is still retained | **Blocking.** Re-run with `--bridge-proto mqttv311`. If both fail, fall back to §4.7 |
| T2 | One delivery per node, no echo loop | Duplicates are harmless (dedup on `id`); an endless loop would be blocking. Check logs |
| T3 | v5 expiry crosses the bridge and is enforced | App still enforces `expires`; add a janitor at the **origin** node to publish tombstones at expiry |
| T4 | Empty retained delete propagates | Tombstones (§4.5) don't depend on this; note only |
| T5 | Post while hub down arrives after restore | **Blocking** for G7. Check bridge session settings in the logs |
| T6 | Post while other node down arrives after restore | Retained-on-subscribe may cover this anyway; check whether it arrived late or not at all |
| T7 | Deleted record does not come back when an offline node returns | Expected risk. Tombstones + re-assert (§4.5) handle it |
| T8 | Deleted record does not come back when the hub returns | Same as T7 |
| T9 | Record survives `kill -9` 0.5 s after publish | Raise durability: keep `autosave_on_changes true`/`autosave_interval 1`; check SD card/SSD |
| T10 | Record expired during downtime is gone on restart | App filters on `expires` anyway; cosmetic |
| T11 | Tombstone + re-assert heals the T7 zombie | **Blocking** for D10 now that T7 fails: without it, deletes are unreliable |
| T12 | Tombstone + re-assert heals the T8 zombie | Same as T11 |

**Go / no-go:** T1, T5 and T9 must pass (with either bridge protocol), and T11/T12 must pass
if T7/T8 fail. Everything else has a mitigation above. Keep the `spike-results-*` folder: it has `results.json` and every broker's log.

### 4.6.1 Results log

**Run 1: 2026-12-05, Raspberry Pi, Mosquitto 2.0.21, bridges MQTT v5: 8/10 passed. Gate: GO.**

| Test | Result | Notes |
|---|---|---|
| T1, T2, T4, T5, T6, T9, T10 | PASS | Retain flag preserved across two bridges; no echo; store-and-forward both ways; survives `kill -9` |
| T3 | PASS | v5 expiry crosses the bridge (B saw 9 s remaining of 10 s) and is enforced on every broker |
| T7 | **FAIL** | Record deleted while B was offline came back on **A, H and B**. B re-sent its stale retained copy when its bridge reconnected, and that copy spread statewide |
| T8 | **FAIL** | Record deleted on A while the hub was offline came back on **A only**. The hub's stale copy was sent to A when A's bridge re-subscribed, after A had already deleted locally |

Conclusions:
* D10 holds. Retained MQTT works as the shared store on this Mosquitto version.
* **Zombies are real**, in both directions, exactly as predicted. Plain empty-message deletes must
  **not** be used by the BBS, so tombstones with re-assert (§4.5) are **required**, not optional.
* Expiry is safe: it carries across the bridge, and a broker that was down while a record expired
  doesn't bring it back (T10). Since most records simply expire, zombies only affect explicit
  deletes and retractions.
* The MQTT 3.1.1 comparison run isn't needed: v5 passed the gate, and only v5 carries expiry.

**Run 2: 2026-12-05, Mosquitto 2.0.21, MQTT v5, all 12 tests: 10/12. Tombstone fix CONFIRMED.**

| Test | Result | Notes |
|---|---|---|
| T1–T6, T9, T10 | PASS | Same as run 1 |
| T7, T8 | FAIL (expected) | Plain deletes. This time T8 brought the record back on **all three** brokers (run 1: A only). Zombie outcomes depend on timing, so plain deletes are unreliable |
| T11 | **PASS** | Tombstone ended on A, H and B; re-published 2× |
| T12 | **PASS** | Tombstone ended on A, H and B; re-published 4× |

**Run 3: 2026-12-05, Mosquitto 2.0.21, MQTT 3.1.1 bridges: 8/12. v3.1.1 REJECTED.**

| Test | Result | Notes |
|---|---|---|
| T3 | FAIL | Expiry is not carried over a v3.1.1 bridge; H and B kept the record indefinitely |
| T10 | FAIL | A copy without an expiry flowed back and brought an expired record back on A, H and B. On v3.1.1, expired records come back and never expire again |
| T7, T8 | FAIL (expected) | Zombies on A and H |
| T11, T12 | PASS | Tombstones still work |

**Final decisions from the bench test (Phase 2 complete):**
1. **D10 confirmed:** retained MQTT records are the shared store.
2. **MQTT v5 bridges are mandatory** on every node and the hub (`bridge_protocol_version mqttv50`).
3. **Deletes are always tombstones with re-assert** (§4.5). The BBS never publishes an empty retained message to a record topic.
4. Re-assert runs **live and at startup**. On startup the BBS checks its broker for any record it has
   tombstoned and re-publishes the tombstone if the original is back. Several re-publishes in a
   row are normal (stale copies arrive by more than one path), and it settles.

### 4.7 Fallback (if the gate fails)

If the gate fails, revert to design v2: SQLite as the store, a transactional outbox, non-retained
QoS 1 publishes, and a sync-request topic for catch-up. Everything else in this document (records,
hashes, topics under `…/state/`, rate limits, commands) carries over unchanged. Only `store.py` differs.

## 5. Record lifetime defaults

| Record | Default expiry | Config key |
|---|---|---|
| Local bulletin | 7 days | `BULLETIN_EXPIRATION_DAYS` (existing) |
| Statewide bulletin | 7 days | `STATE_BULLETIN_EXPIRATION_DAYS` |
| Message (local or cross-node) | 14 days | `MESSAGE_EXPIRATION_DAYS` |
| Status / directory | no expiry; status uses Last-Will | — |

`0` means "never expire" (no expiry property is set).

## 6. User-facing commands (RF)

The BBS only transmits in **response** to a received command (D4).

| Command | Meaning |
|---|---|
| `L` | List bulletins: **urgent first** (`!`), then newest; capped at N lines. Statewide tagged `[ST]`, other regions `[NE]` |
| `L S` / `L L` / `L U` / `L <n>` | Statewide only / local only / urgent only / next page |
| `R <id>` | Read one bulletin or message in full |
| `P <text>` / `PU <text>` | Post local bulletin / local urgent bulletin |
| `PS <text>` / `PSU <text>` | Post statewide bulletin / statewide urgent bulletin |
| `M` | Your messages (count + headers) |
| `S <call> <text>` | Leave a message. No RF notification; the recipient sees it on their next contact. Phase 5: goes to another node if `<call>` is active there |
| `S <call>@<NODE> <text>` | Explicit cross-node message (Phase 5) |
| `D <id>` | Delete one of your messages (tombstone) |
| `N` | Node status: regions online / last seen |
| anything else | Help, with a status line: `NE BBS: 2 URGENT, 9 bulletins, 1 msg for you. Send L, M or ?` |

**Handling operator retries (D5):**
* Read commands: simply answer again.
* Radio auto-retry (same source + msgno within ~60 s): re-ACK, re-send the cached reply, don't re-run.
* Operator re-post (same author + same text within 30 min): no new record; reply `Already posted B12`.

Example `L` output (each line ≤ 67 chars):
```
!B12 [ST] DEC05 21:48 KD0ABC: EOC activated Level 2. Nets on 146.82
 B11      DEC05 20:10 N0CALL: Shelter Lincoln HS open, need 2 ops
 B10 [SW] DEC05 19:02 K0XYZ: I-35 closed MM 120-128 both directions
```

## 7. Rate limiting (D8)

All limits are configurable (`[LIMITS]` in `example_config.ini`). They're implemented as token buckets
in `ratelimit.py`, and every limit hit is logged in the audit log and shown in `status/<NODE>`.

### 7.1 RF ingress, per callsign (SSID stripped)

| Limit | Default | When exceeded |
|---|---|---|
| Commands per minute / hour | 6 / 60 | Reply once `Rate limit - try again in 5 min`, then silent until the window clears |
| Local posts per hour | 10 | `Post limit reached` |
| Statewide posts per hour / day | 4 / 20 | `Statewide post limit reached` |
| Messages sent per hour | 20 | `Message limit reached` |

### 7.2 RF egress (protects the channel)

Max 5 frames per reply (then `L 2 for more`), at least 2 s between frames, at most 20 frames/min per node.

### 7.3 Federation ingress (live records only), per origin node and per author

| Limit | Default | When exceeded |
|---|---|---|
| Records/min from one origin | 10 | Mark origin **throttled** for 15 min; its records are indexed as suppressed |
| Records/hour from one origin | 120 | Same |
| Statewide posts/hour per author (any node) | 6 | Suppress that author's excess records |
| Payload > 1 KB, text > 67 chars, bad hash, `created` > 10 min in future | — | Ignore and log |
| Indexed statewide bulletins | 500 | Hide oldest non-urgent beyond the cap |

Suppressed records stay in the brokers (MQTT can't refuse them). A node operator can clear out a
misbehaving node's records with the purge tool (Phase 4), which publishes tombstones for them.

### 7.4 Federation egress (protects others from this node)

A node won't publish more than 10 statewide records/min or 120/hour. Beyond that, `PS`/`PSU` get
`Statewide busy, resend later` (D5).

### 7.5 Broker level (coarse backstop)

`max_packet_size 4096`, `max_queued_messages 10000`, `max_inflight_messages 20`,
`autosave_on_changes true` + `autosave_interval 1` (durability; tiny write volume).

## 8. Data flows

### 8.1 Statewide bulletin
```mermaid
sequenceDiagram
    participant HT as Operator HT (RF)
    participant NE as BBS NE
    participant BNE as Broker NE
    participant HUB as Hub broker
    participant BSW as Broker SW
    participant SW as BBS SW
    participant HT2 as User in SW (RF)
    HT->>NE: PSU EOC activated Level 2
    NE->>NE: rate limit, dedup, assign NE-000142, hash
    NE->>BNE: publish retained, QoS1, expiry 7d
    BNE-->>NE: PUBACK
    NE-->>HT: ack + "Statewide URGENT B12 posted"
    BNE->>HUB: bridge (queued if link down)
    HUB->>BSW: bridge
    BSW->>SW: deliver (live)
    SW->>SW: verify hash, rate limit, index
    Note over SW: nothing transmitted on RF
    HT2->>SW: L
    SW-->>HT2: !B40 [ST] DEC05 21:48 KD0ABC: EOC activated Level 2…
```

### 8.2 New or long-offline node catches up
1. The node's broker starts, and its bridge subscribes to `…/state/#` on the hub.
2. The hub sends every current retained statewide record; expired ones are already gone.
3. The BBS subscribes locally, receives them all with `retain=1`, and builds its index.
   No sync protocol is needed.

### 8.3 Cross-node direct message (Phase 5)
1. User at NE: `S K0XYZ Need status of shelter`. K0XYZ isn't local; the directory says SW.
2. NE publishes retained `…/state/msg/SW/NE/000143` (expiry 14 days).
3. SW indexes it into K0XYZ's mailbox. **No RF notification.** K0XYZ sees `1 msg for you` on next contact.
4. When K0XYZ deletes it with `D`, SW publishes a tombstone, and the record disappears statewide.

Messages are visible on every broker (they replicate via the hub), consistent with D2.

## 9. Code architecture after refactor

```
main.py          -- args (--config), logging, start threads
config.py        -- load + validate ([FEDERATION], [LIMITS])
store.py         -- MQTT client to local broker: publish records, subscribe, startup load,
                    tombstones, status/LWT. The ONLY module that knows about MQTT.
index.py         -- SQLite: record index (rebuildable) + local state (read flags, seq,
                    short IDs, rate counters, audit). WAL mode, migrations.
core.py          -- business logic used by RF commands: post, list, read, delete, message
records.py       -- record build/validate/hash, ID and topic helpers
ratelimit.py     -- token buckets
commands.py      -- parse RF text -> core -> reply lines (no I/O)
radio.py         -- the ONE KISS connection: RX loop, ACKs, reply cache, paced replies
```

Local bulletins go through `store.py` too, so a node with federation **off** uses the same code path
with a broker that simply has no bridge. Mosquitto becomes a required local service, on the same
footing as Direwolf.

Threads: RF loop, paho network loop, daily cleanup. Only the RF thread writes to the TNC.

## 10. SQLite schema (index + local state)

```sql
CREATE TABLE schema_version (version INTEGER);
CREATE TABLE records (                 -- rebuildable cache of what the broker holds
  topic TEXT PRIMARY KEY, record_id TEXT UNIQUE, origin_node TEXT, seq INTEGER,
  type TEXT, scope TEXT, priority TEXT, author TEXT, to_call TEXT, to_node TEXT,
  created TEXT, expires TEXT, text TEXT, hash TEXT, suppressed INTEGER DEFAULT 0);
CREATE TABLE short_ids  (record_id TEXT PRIMARY KEY, short_id INTEGER UNIQUE);   -- B12
CREATE TABLE msg_state  (record_id TEXT PRIMARY KEY, read_at TEXT);
CREATE TABLE tombstoned (record_id TEXT PRIMARY KEY, at TEXT);
CREATE TABLE node_seq   (origin_node TEXT PRIMARY KEY, last_seq INTEGER);
CREATE TABLE users      (callsign TEXT PRIMARY KEY, last_seen TEXT);
CREATE TABLE throttle   (key TEXT PRIMARY KEY, until TEXT, reason TEXT);
CREATE TABLE audit      (ts TEXT, actor TEXT, action TEXT, detail TEXT);
```

Migration from upstream: on first start, existing `bulletins` and `messages` rows are published as
local records, and the old tables are renamed `*_legacy`.

## 11. Configuration additions

See the commented `[FEDERATION]` and `[LIMITS]` blocks in `example_config.ini`. Federation is **off by
default**. With federation off, the node still uses its local broker as the store.

## 12. Notes on Part 97

* No encryption anywhere (D1), which is consistent with §97.113(a)(4) on RF and on AREDN links.
* The BBS identifies with its own callsign on its replies. Each bulletin shown on RF keeps its
  author's callsign, and the audit log records origin node and author.
* Content enters only from licensed operators over RF; there is no Internet/web entry path.

## 13. Open questions for leadership

1. Where does the hub broker live (cloud VPS, EOC, both)? Who administers it?
2. AREDN/HamWAN coverage between regions, or Internet only?
3. Region IDs (match districts?).
4. Statewide bulletin and message retention periods.
5. Starting values for rate limits — review after the first exercise.
6. Export of the bulletin log for after-action reports?
