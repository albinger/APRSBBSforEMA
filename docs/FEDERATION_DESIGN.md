# APRS BBS for EMS — Federation Design (statewide linking of regional nodes over MQTT)

Status: **DRAFT v2** (revised 2026-12-05 with project decisions below). Phase 0 complete.

> ⚠️ **NOT FOR PRIVATE COMMUNICATIONS.** Everything in this system — RF packets, MQTT traffic between
> nodes, and the database on every node — is **unencrypted plain text** and is copied to every
> regional node statewide. Do **not** use it for anything requiring privacy: patient/medical
> information, personal identifying information, victim or evacuee details, law-enforcement
> sensitive traffic, etc. Use an appropriate channel for those.

## 1. Design principles (decided)

| # | Decision | Consequence for the code |
|---|---|---|
| D1 | **No encryption anywhere.** All APRS and inter-node traffic is plain text. | No TLS on MQTT bridges; works the same over Internet, VPN or AREDN. |
| D2 | **Not for privacy-required comms** (banner above). | Show a short notice in the help/welcome text and README. |
| D3 | **One radio per instance**, always via **KISS** (serial or TCP). | One KISS connection, owned by one module. No multi-port logic. |
| D4 | **The BBS never initiates RF transmissions.** It only *responds* to queries. | Remove the "you have a message" notification on `S`, and the BLN broadcast on `PU`. No beacons. Federation traffic never goes to RF. |
| D5 | **Retries are the operator's job.** No response → operator re-sends the command. | No outbound retry/ACK-tracking machinery. The BBS must handle re-sent commands gracefully (§6). |
| D6 | **Open system, governed by FCC licensing rules**, not by system access control. | No allow-lists, PINs, or broker ACLs. Any licensed op may post local or statewide. |
| D7 | **Signed / serialized / uniquely keyed records** in every DB. | Every record has a global ID, a per-origin sequence number and a content hash (§4). Used for integrity, de-duplication and gap detection — not for security. |
| D8 | **Rate limiting** is the control against a rogue node or misconfigured client. | Limits on RF commands, posting, replies, and inbound/outbound federation traffic (§7). |
| D9 | **Urgent = priority only.** Not transmitted unsolicited. | Urgent items are listed first and flagged in replies to users who query the BBS. |

## 2. Goals

| # | Goal | Phase |
|---|---|---|
| G1 | Each region runs its own BBS, reachable by RF, and works **fully standalone** when the link is down | 1 |
| G2 | **Statewide bulletins**: posted at any node, stored in the DB of every node, listed by `L` | 3 |
| G3 | **Urgent bulletins sort first** and are flagged in every reply where relevant | 3 |
| G4 | **Rate limiting** at every ingress (RF and MQTT) | 1 (RF), 3 (MQTT) |
| G5 | Node health visible statewide (which regions are up, last-seen, throttled) | 4 |
| G6 | **Direct messages between users on different nodes** — delivered into the destination node's DB; the recipient finds them with `M` | 5 |
| G7 | Store-and-forward: posts made while the link is down are delivered when it returns | 3 |

**Non-goals:** replacing Winlink for formal traffic (ICS-213 etc.), web UI, real-time chat,
attachments, any private traffic.

## 3. Topology

```
        RF (VHF APRS, non-144.39)            IP link (Internet / AREDN / HamWAN / VPN) — plain text
 HTs ───────────────┐                       ┌──────────────────────────────────────┐
                    ▼                       │                                      │
         ┌───────────────────────┐          │       ┌──────────────────────┐       │
         │  Region NE  (Pi)      │          │       │  State hub broker    │       │
         │  1 radio via KISS     │          │       │  (Mosquitto, VPS or  │       │
         │  BBS      ◄──► local  │◄─bridge──┼──────►│   EOC server)        │◄──────┤
         │           mosquitto   │          │       └──────────────────────┘       │
         └───────────────────────┘          │                 ▲                    │
                                            │                 │ bridge             │
         ┌───────────────────────┐          │       ┌─────────┴────────────┐       │
         │  Region SW  (Pi) ...  │◄─bridge──┘       │  Region C  (Pi) ...  │◄──────┘
         └───────────────────────┘                  └──────────────────────┘
```

**Every node runs its own local Mosquitto broker; the BBS only talks to `localhost:1883`.** The local
broker is bridged to a state hub broker (optionally two hub addresses for failover).

* The BBS code never deals with WAN outages or remote host names — the bridge does.
* Bridges with `cleansession false` + QoS 1 + persistence queue traffic while the WAN is down (G7).
* Later, regions can bridge to each other directly without changing application code.

RF and MQTT are **completely separate paths**: RF is request/response with users; MQTT only moves
records between databases. Nothing received over MQTT is ever transmitted on RF unsolicited (D4).

## 4. Records: signed, serialized, uniquely keyed

Every federated record (bulletin or message) carries:

| Field | Meaning |
|---|---|
| `id` | Global unique key: `<origin_node>-<seq>`, e.g. `NE-000142`. Primary de-dup key. |
| `origin_node` | Node where the record was created |
| `seq` | Per-origin monotonically increasing integer. Lets receivers detect **gaps** (missed records) |
| `hash` | SHA-256 over the canonical record (all fields except `hash`/`sig`). Integrity check and the record's "signature" in Phase 3 |
| `sig` | *(reserved, Phase 4+, optional)* Ed25519 signature by the origin node for attribution. Not access control (D6) |

### Envelope (JSON, UTF-8)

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

Direct messages (Phase 5) add `"to": "K0XYZ"`, `"to_node": "SW"`.

Rules:
* The record is created and hashed **once**, at the origin, and stored verbatim on every node.
  A node that receives a record whose `hash` doesn't match its content drops it and logs it.
* Every node stores `id`, `origin_node`, `seq`, `hash` in its DB (UNIQUE on `id`).
  Receiving an `id` already in the DB → ignore (loop/duplicate guard independent of the broker).
* A node ignores records whose `origin_node` is itself.
* Each node remembers the highest `seq` seen per origin. A jump (e.g. 140 → 145) is logged as a gap;
  Phase 4 adds a *sync request* so a node can ask the origin to re-publish missing records — this also
  lets a brand-new or long-offline node catch up on current statewide bulletins.
* All times UTC ISO-8601 (`Z`). (Requires fix R7.)
* `text` ≤ 67 chars (APRS message limit), since all entry is via RF.

## 5. Topic namespace

Root: `emsbbs/<st>/v1` (`<st>` = state postal code, lower-case).

| Topic | Retained | QoS | Purpose |
|---|---|---|---|
| `…/bulletin/state` | no | 1 | Statewide bulletins (normal + urgent) |
| `…/msg/<NODE>` | no | 1 | Direct-message inbox for a node (Phase 5) |
| `…/status/<NODE>` | **yes** | 1 | `online`/`offline` (Last-Will), version, last `seq`, throttle state |
| `…/directory/<NODE>` | **yes** | 1 | Callsigns recently active at that node (Phase 5 routing) |
| `…/sync/<NODE>` | no | 1 | Requests to `<NODE>` to re-publish a `seq` range (Phase 4) |

`<NODE>` is a short upper-case region ID (≤ 4 chars) shown on RF as `[NE]`.

## 6. User-facing commands (RF)

The BBS only ever transmits in **response** to a received command (D4).

| Command | Meaning |
|---|---|
| `L` | List bulletins, **urgent first** (marked `!`), then newest first; capped at N lines. Statewide tagged `[ST]`, other regions `[NE]` |
| `L S` / `L L` / `L U` | Statewide only / local only / urgent only |
| `L <n>` | Next page |
| `R <id>` | Read one bulletin or message in full |
| `P <text>` | Post local bulletin |
| `PU <text>` | Post local **urgent** bulletin (priority only — not transmitted) |
| `PS <text>` | Post **statewide** bulletin |
| `PSU <text>` | Post **statewide urgent** bulletin |
| `M` | List your messages (count + headers) |
| `S <call> <text>` | Leave a message. No RF notification is sent; the recipient sees it next time they send `M` (or any command — see below). Phase 5: delivered to another node if `<call>` is active there |
| `S <call>@<NODE> <text>` | Explicit cross-node message (Phase 5) |
| `D <id>` | Delete one of your messages |
| `N` | Node status: which regions are online / last seen |
| anything else | Help text, with a one-line status summary |

**Status hint on every help/unknown reply** (a response, not an unsolicited transmission):
```
NE BBS: 2 URGENT, 9 bulletins, 1 msg for you. Send L, M or ? for help
```
This replaces the old "you have a new message" notification.

### Handling operator retries (D5)

Because operators simply re-send when they don't see a reply, the BBS must be safe to repeat:

* **Read commands** (`L`, `M`, `R`, `N`, help) — just answer again. Cheap and correct.
* **Radio auto-retries** (same source + same message number within ~60 s): re-send the ACK, and
  re-send the cached reply, but **do not run the command again**.
* **Operator re-issues a post** (new message number, same author + same text within 30 min):
  do not create a second record; reply `Already posted B12`. Same for `S` with identical text.

Example `L` output (each line ≤ 67 chars):

```
!B12 [ST] DEC05 21:48 KD0ABC: EOC activated Level 2. Nets on 146.82
 B11      DEC05 20:10 N0CALL: Shelter Lincoln HS open, need 2 ops
 B10 [SW] DEC05 19:02 K0XYZ: I-35 closed MM 120-128 both directions
```

## 7. Rate limiting (D8)

Rate limiting is the system's defense against a misconfigured radio, a stuck client, or a rogue
node. All limits are configurable; defaults below are starting points to tune in exercises.
Implementation: a small token-bucket class (`ratelimit.py`), counters in memory, keyed as shown.
Exceeding a limit is **logged** (and visible in `status/<NODE>`), never silently ignored in the logs.

### 7.1 RF ingress — per callsign (SSID stripped)

| Limit | Default | When exceeded |
|---|---|---|
| Commands per minute | 6 | Reply once `Rate limit - try again in 5 min`, then stay silent until the window clears (saves airtime) |
| Commands per hour | 60 | Same |
| Local posts (`P`,`PU`) per hour | 10 | Reply `Post limit reached` |
| Statewide posts (`PS`,`PSU`) per hour / per day | 4 / 20 | Reply `Statewide post limit reached` |
| Messages sent (`S`) per hour | 20 | Reply `Message limit reached` |

### 7.2 RF egress — protects the channel

| Limit | Default |
|---|---|
| Max frames per reply (then "L 2 for more") | 5 |
| Min gap between transmitted frames | 2 s |
| Max frames per minute (whole node) | 20 |

### 7.3 Federation ingress — per origin node, and per author

| Limit | Default | When exceeded |
|---|---|---|
| Records per minute from one origin node | 10 | Drop, log, mark origin **throttled** for 15 min |
| Records per hour from one origin node | 120 | Same |
| Statewide posts per hour per author (any node) | 6 | Drop and log |
| Max payload size | 1 KB | Drop and log |
| Text length | 67 chars | Drop and log |
| `created` more than 10 min in the future / already expired | — | Drop and log |
| Stored statewide bulletins (all origins) | 500 | Prune oldest non-urgent first |

A throttled node's records are dropped, not queued — the origin still holds them, and Phase 4
sync can recover anything legitimate later.

### 7.4 Federation egress — protects everyone else from *this* node

The publisher applies the same per-node limits to its own outbox (10/min, 120/h). If a local bug
or a flood of RF posts would exceed them, records stay in the outbox and drain at the allowed rate.

### 7.5 Broker level (coarse backstop)

Mosquitto: `max_packet_size 4096`, `max_queued_messages 10000`, `max_inflight_messages 20`.
Mosquitto has no per-client message-rate limit, so the application-level limits above are the real control.

## 8. Data flows

### 8.1 Statewide bulletin
```mermaid
sequenceDiagram
    participant HT as Operator HT (RF)
    participant NE as BBS node NE
    participant BR as Brokers (local+hub)
    participant SW as BBS node SW
    participant HT2 as User in SW (RF)
    HT->>NE: PSU EOC activated Level 2
    NE-->>HT: ack + "Statewide URGENT B12 posted"
    NE->>NE: rate-limit check, dedup, assign NE-000142, hash, store + outbox row
    NE->>BR: publish …/bulletin/state (QoS1), within egress limit
    BR->>SW: deliver
    SW->>SW: verify hash, dedup on id, ingress rate limit, store
    Note over SW: nothing transmitted on RF
    HT2->>SW: L
    SW-->>HT2: !B40 [ST] DEC05 21:48 KD0ABC: EOC activated Level 2…
```

### 8.2 Cross-node direct message (Phase 5)
1. User at NE sends `S K0XYZ Need status of shelter`.
2. NE checks its own users; not found. Looks up retained `directory/*` → K0XYZ last active at SW.
3. NE assigns `NE-000143`, stores (status `forwarded`), publishes to `…/msg/SW`.
4. SW stores it in K0XYZ's mailbox. **No RF notification.**
5. Next time K0XYZ sends anything to the SW BBS, the reply hint shows `1 msg for you`; `M` lists it.
6. (Optional) SW publishes a `read` receipt back so the sender sees it in `M` at NE.

If the recipient appears in more than one directory, deliver to the most recent; users can force a node with `@NODE`.

## 9. Code architecture after refactor

```
main.py            -- arg parsing (--config), logging, start threads
config.py          -- load + validate config (adds [FEDERATION] and [LIMITS])
db.py              -- SQLite, WAL, schema migrations, UTC handling
core.py            -- business logic used by BOTH RF commands and MQTT handler:
                      post_bulletin(), send_message(), list_*(), dedup, record id/seq/hash
ratelimit.py       -- token buckets for RF ingress/egress and federation ingress/egress
commands.py        -- parse RF command text -> core -> reply lines (no I/O)
radio.py           -- the ONE KISS connection: RX loop, ACKs, reply cache, paced replies
federation.py      -- paho-mqtt client (localhost), outbox publisher, inbound -> core, status/LWT
```

Because of D4, **only the RF thread ever writes to the TNC**, which removes the threading hazard
around the radio entirely. The MQTT thread only reads/writes the database.

Threads: RF RX/reply loop, MQTT network loop (`loop_start()`), outbox publisher, daily cleanup.
Each thread uses its own SQLite connection (`journal_mode=WAL`, `busy_timeout=5000`).

**Transactional outbox:** a post inserts the bulletin and an `outbox` row in one transaction; the
publisher sends outbox rows when connected (and within egress limits) and deletes them on PUBACK.
Nothing posted during an outage is lost, even across a reboot.

## 10. Database changes (migration v2)

```sql
CREATE TABLE schema_version (version INTEGER);

ALTER TABLE bulletins ADD COLUMN record_id TEXT;      -- 'NE-000142', UNIQUE index
ALTER TABLE bulletins ADD COLUMN origin_node TEXT;
ALTER TABLE bulletins ADD COLUMN seq INTEGER;
ALTER TABLE bulletins ADD COLUMN hash TEXT;
ALTER TABLE bulletins ADD COLUMN scope TEXT DEFAULT 'local';      -- local|state
ALTER TABLE bulletins ADD COLUMN priority TEXT DEFAULT 'normal';  -- normal|urgent
ALTER TABLE bulletins ADD COLUMN expires_at TEXT;                 -- UTC ISO
ALTER TABLE bulletins ADD COLUMN short_id INTEGER;                -- the B12 shown on RF

ALTER TABLE messages ADD COLUMN record_id TEXT;
ALTER TABLE messages ADD COLUMN origin_node TEXT;
ALTER TABLE messages ADD COLUMN seq INTEGER;
ALTER TABLE messages ADD COLUMN hash TEXT;
ALTER TABLE messages ADD COLUMN dest_node TEXT;
ALTER TABLE messages ADD COLUMN status TEXT DEFAULT 'new';   -- new|read|forwarded
ALTER TABLE messages ADD COLUMN read_at TEXT;

CREATE TABLE node_seq  (origin_node TEXT PRIMARY KEY, last_seq INTEGER);  -- own counter + highest seen
CREATE TABLE outbox    (id INTEGER PRIMARY KEY, topic TEXT, payload TEXT, created TEXT);
CREATE TABLE users     (callsign TEXT PRIMARY KEY, last_seen TEXT);
CREATE TABLE audit     (ts TEXT, actor TEXT, action TEXT, detail TEXT);  -- incl. rate-limit events
```

## 11. Configuration additions

See the commented `[FEDERATION]` and `[LIMITS]` blocks in `example_config.ini`. Federation is
**off by default**, so the fork remains a drop-in replacement for upstream.

## 12. Notes on Part 97

* No encryption anywhere (D1) — consistent with §97.113(a)(4) on RF and on AREDN links.
* The BBS identifies with its own callsign on every transmission it makes (replies only). Each
  bulletin keeps its author's callsign in the text shown on RF, and the audit log records origin
  node and author.
* Content is entered only by licensed operators over RF; there is no Internet/web entry path
  that could put non-amateur traffic on the air.

## 13. Open questions for ARES leadership

1. Where does the hub broker live (cloud VPS, EOC, both)? Who administers it?
2. Is there AREDN/HamWAN coverage between regions, or is the link Internet-only?
3. Region IDs and naming (match ARES districts?).
4. Retention for statewide bulletins — same 7 days as local, or different?
5. Starting values for rate limits — review after the first exercise.
6. Do served agencies want an export (CSV/PDF) of the bulletin log for after-action reports?
