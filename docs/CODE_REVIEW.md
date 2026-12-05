# Code Review — upstream TC²-BBS APRS, as the baseline for APRS BBS for EMS

Reviewed: upstream `main` as of the fork snapshot (≈510 lines of Python across 5 modules).
Each finding has an ID (`R1`, `R2`, …). The same IDs appear in the source as
`# FORK-NOTE [Rn]` comments so you can jump from this document to the exact line.

**Severity key**

| Level | Meaning |
|---|---|
| **Critical** | Will cause wrong behavior or failures in normal emergency-comms use, and blocks federation work |
| **High** | Real bug or reliability gap that will bite during an activation |
| **Medium** | Correctness/maintainability problem worth fixing before adding features |
| **Low** | Cosmetic or nice-to-have |

---

## Summary

The codebase is small, readable, and a good foundation. The command set (L/M/S/P/PU) maps
well to ARES needs. However, it was written as a single-threaded, single-station hobby
BBS, and a few assumptions break as soon as a second thread (the MQTT link) needs to
transmit on RF or write to the database. **Phase 1 of the roadmap (hardening) should be done
before any federation code is added.** Most fixes are small.

> **Revised 2026-12-05** for the project decisions in `FEDERATION_DESIGN.md` §1: the BBS never
> initiates RF transmissions, retries are the operator's job, urgent means priority only, the system
> is open (no access control), and rate limiting is the main control. Findings R1, R3, R4, R6, R13 and
> R17 were updated to match.

The three issues that matter most for your project:

1. **R2 — No duplicate suppression on received packets.** Digipeated copies and radio retries
   cause the same bulletin/message to be stored (and in the future, *published statewide*)
   more than once. Because operators will re-send commands when they don't see a reply, the BBS
   must be safe to repeat.
2. **R1 — The two unsolicited-transmit functions open a *second* KISS connection.** Under the new
   "respond only" rule, those functions (`send_direct_message`, `send_bulletin`) are simply
   removed, which fixes this bug and leaves exactly one thread writing to the radio.
3. **R5 — No APRS length limits and no reply cap.** One `L` can tie up the channel. Together with
   rate limiting (new **R21**) this is the main protection for shared airtime.

---

## Findings

### R1 — Second KISS connection opened per outbound packet — **Critical**
`aprs_comm.py` → `send_bulletin()` and `send_direct_message()`

Both functions create a brand-new `SerialKISS`/`TCPKISS`, `start()` it, write one frame, and
`stop()` it, while `start()` already holds an open connection in the main receive loop.

* **SERIAL / Bluetooth (`/dev/rfcomm0`)**: two handles on one serial port. Depending on the
  driver this fails outright, interleaves bytes, or steals received frames from the main loop.
* **TCP (Direwolf)**: works, but opens/closes a TCP session per packet and gives no ordering
  guarantee relative to frames written by the main loop.
* **Threading**: `ki.write()` is not protected by a lock. Once the MQTT thread transmits,
  two threads can write to the TNC concurrently.

**Fix (per design decision D4 — the BBS never initiates transmissions):** delete both functions.
`SEND` no longer notifies the recipient over RF (the recipient sees a "1 msg for you" hint in the
next reply they get from the BBS), and `PU` no longer broadcasts a BLN (urgent = listed first).
After that, only the receive loop ever writes to the TNC, so no TX queue or lock is needed. If you
later send these changes upstream, put the notification behind a config flag
(`NOTIFY_RECIPIENT = False`) so upstream users keep their current behavior.

### R2 — No duplicate-packet suppression — **Critical**
`aprs_comm.py` → main loop in `start()`

APRS stations routinely hear the same packet more than once (direct + via one or more
digipeaters), and radios resend a message when they don't hear the ACK. Each copy is
handled as a new command, so a single `P` can create two or three identical bulletins.
With federation those duplicates would then be published statewide.

**Fix:** keep a short-lived cache keyed on `(source, msgno)` (or `(source, text)` when there is
no msgno) for ~60 s. For a duplicate, re-send the ACK and the cached reply (the sender may have
missed them) but do not run the command again.

Operators will also re-send commands themselves with a *new* message number (decision D5). Read
commands can simply be answered again. For posts and `S`, treat the same author + same text within
30 min as already done and reply `Already posted B12`. See FEDERATION_DESIGN §6.

### R3 — Unused ACK-tracking code; replies request ACKs nobody uses — **Medium**
`aprs_comm.py` → `unacknowledged_messages`, `wait_for_ack()`, every `{msgno` send

Every reply is sent with a `{msgno` suffix, which asks the receiving radio to ACK it. The code
for tracking those ACKs (`unacknowledged_messages`, `wait_for_ack()`) is never actually used,
and nothing is retried.

**Fix (per decision D5 — retries are the operator's job):** delete the tracking code and
`wait_for_ack()`. Then choose one of these for replies:
* **Send replies without a msgno.** No ACK is requested, so each reply is one frame instead of
  reply + ACK. Most APRS radios display these fine. This option is simpler and uses less airtime.
* **Keep the msgno**, ignore the ACKs that come back, and use sequential IDs instead of random ones.

Test the first option with the radios your operators actually use (some older firmware handles
messages without a msgno differently).

Related: `send_ack()` ACKs every incoming message, including ones that arrived **without** a
message number, producing `ackNone`. Only ACK when the incoming message actually carries a number.
**Keep** ACKing incoming commands: that's a response, and it stops the user's radio from auto-retrying.

### R4 — Dict modified while iterating (latent crash) — **Low**
`aprs_comm.py` → ACK handling loop

`for … in unacknowledged_messages.items(): … del unacknowledged_messages[...]` would raise
`RuntimeError` the first time it actually deleted something. It's latent because the dict is always
empty, and it goes away when the dead code is deleted (R3).

### R5 — No APRS length limits; LIST can flood the channel — **High**
`commands.py` → `LIST`, `MSG`; `aprs_comm.py` → response sending

APRS message text is limited to **67 characters**. Responses such as
`"{time} {poster}: {text}"` easily exceed that, and many radios silently truncate. `LIST` and `MSG`
return *every* bulletin/message with no cap — after a busy week, one `L` could key the
transmitter for minutes.

**Fix:**
* Enforce ≤67 chars on input (reject or warn on long posts) and on output (split with a
  `(1/3)` style continuation, or truncate with a "R <id> for more" hint).
* `L` returns the newest N (e.g. 5) as one-liners with short IDs; add `R <id>` to read one in
  full and `L <n>` for paging.
* `M` returns a count + headers; `R <id>` reads; add `D <id>` to delete (see R13).

### R6 — `PU` transmits an unsolicited BLN — **Medium** (design change)
`aprs_comm.py` → `send_bulletin()`; `commands.py` → `PU`

Under decision D9 (urgent = priority only) and D4 (never initiate transmissions), `PU` should
**not** broadcast anything. Store it with `type = 'urgent'` (R8), list urgent bulletins first in
`L` with a `!` marker, and include the urgent count in the help/status reply. Delete
`send_bulletin()`. (For reference, the current BLN code also had format problems: bulletins
shouldn't carry a `{msgno`, and the fixed `BLN1` slot overwrote earlier bulletins. Those go away
with the function.)

### R7 — Time-zone and expiration bugs — **High**
`database.py` → `init_db()`, `delete_expired_bulletins()`, `format_timestamp()`

* SQLite `CURRENT_TIMESTAMP` is **UTC**. `delete_expired_bulletins()` compares against
  `datetime.now()`, which is **local** time. On a Pi set to Central time bulletins expire about
  6 hours late; displayed times are UTC with no label.
* **`BULLETIN_EXPIRATION_DAYS = 0` deletes almost everything** instead of disabling expiration as
  `example_config.ini` documents (threshold becomes "now").
* Passing a `datetime` straight to `sqlite3` relies on the default adapter, which is deprecated
  since Python 3.12 (Raspberry Pi OS Trixie ships 3.13) and emits warnings.

**Fix:** store UTC ISO-8601 strings explicitly (`datetime.now(timezone.utc).isoformat()`),
compare UTC to UTC, treat `0` as "never expire", and convert to local time (or label `Z`) only
for display. For federation, UTC everywhere is mandatory — nodes will compare timestamps.

### R8 — `urgent` flag never used — **Low**
`database.py` → `add_bulletin(urgent=False)`; `commands.py` → `PU`

`PU` stores `"URGENT: …"` as text but the row's `type` is still `normal`. Pass `urgent=True`
so the type column is usable for sorting, filtering, and federation priority.

### R9 — Startup depends on the internet; HTTP call has no timeout — **High**
`aprs_comm.py` → `fetch_device_data()`

The TOCALL device list is downloaded at startup with `requests.get()` **without a timeout**.
In an activation the internet is often the first thing to go; a stalled connection can block
startup indefinitely. The data is only used for a cosmetic console line.

**Fix:** add `timeout=5`, ship a bundled fallback copy, never block startup on it, and make it
optional in config. (This also removes the `requests` dependency from the critical path.)

### R10 — No reconnect if the TNC drops — **High**
`aprs_comm.py` → `start()`

`ki.read()` sits outside the per-frame `try`. If Direwolf restarts or the Bluetooth link drops,
the exception kills the program. **Fix:** wrap the read loop in a reconnect loop with back-off,
and run under systemd with `Restart=always` (see `deploy/ems-bbs.service`).

### R11 — Relative file paths; single instance per directory — **Medium**
`config.py`, `database.py`, `aprs_comm.py`

`config.ini`, `aprs.db` and `tocalls_cache.json` are resolved against the *current working
directory*. Under systemd that's `/` unless `WorkingDirectory` is set, and you cannot run two
instances side-by-side for federation testing.

**Fix:** `main.py --config /path/to/config.ini`; put `DB_PATH` and `DATA_DIR` in config; default
them relative to the config file's directory.

### R12 — `print()` + ANSI colors instead of logging — **Medium**
everywhere

Under systemd, output goes to journald with raw escape codes, and there are no levels. **Fix:**
use the `logging` module (keep colors only when `sys.stdout.isatty()`). Add an audit log of every
post/message (who/when/what) — useful for after-action reports.

### R13 — Identity and message lifecycle — **Medium**
`commands.py`, `database.py`

* SSIDs are stripped: `N0CALL-7` and `N0CALL-9` share a mailbox. Reasonable, but document it.
* APRS has no authentication, so anyone can transmit as any callsign. **By design decision D6**
  the system is open and governed by FCC licensing rules, not access control, and it is **not for
  any communication that needs privacy** (D2). Say so in the README and the help text.
  Abuse is contained by rate limiting (R21) and recorded in the audit log (R12).
* Messages are never marked read or deleted, so `M` grows forever (and see R5). Add read status
  and `D <id>`.

### R14 — `SEND` recipient not validated — **Medium**
`commands.py` → `SEND`

The raw recipient string is used in the notification addressee. Lower-case input,
>9 characters, or junk produces malformed frames. **Fix:** upper-case, validate against a callsign
regex (`^[A-Z0-9]{1,6}(-[0-9]{1,2})?$`, plus tactical-call allowance), reject otherwise.

### R15 — Auto-generated `config.ini` differs from `example_config.ini` — **Low**
`config.py`

The generated file defaults to TCP, the example to SERIAL; the generated one omits
`RAW_PACKET_DISPLAY`. Pick one source of truth (copy `example_config.ini`).

### R16 — Bluetooth binding is manual — **Low**
`rfcomm_bind.sh`

Needs `sudo` after every reboot. For an unattended Pi, a small systemd oneshot unit that runs
before `ems-bbs.service` fixes this. Not needed if you use Direwolf + a sound-card interface.

### R17 — Multi-frame responses sent with no pacing — **Medium**
`aprs_comm.py` → response loop

Back-to-back frames are often dropped by handheld radios and are unfriendly to a shared
channel. Pace reply frames (about 2 s apart) and cap frames per reply. These are the RF egress
limits in R21.

### R18 — Help text typo — **Low**
`commands.py`: `(S)SEND` → `(S)END`.

### R19 — Circular import between `commands` and `aprs_comm` — **Medium**
Works today because the calls happen inside functions, but it is fragile and makes testing
hard. The refactor in the roadmap (commands → core service → radio/federation) removes it.

### R20 — No tests — **Medium**
There's no test suite. `commands.handle_command()` and `database.py` are easy to unit test once
the DB path is configurable (R11). Add `pytest` before refactoring so behavior is locked in.

### R21 — No rate limiting anywhere — **High** (new, per decision D8)
`aprs_comm.py` main loop; future `federation.py`

Nothing limits how often a station can send commands, how many posts it can make, or how much a
reply can transmit. A stuck radio, a misconfigured client, or a misbehaving node could fill the
database and the channel. Since the system is open (D6), rate limiting is **the** control.

**Fix:** a small token-bucket module (`ratelimit.py`) applied at RF ingress (per callsign), RF
egress (frames per reply, pacing, frames/min), and later at federation ingress/egress (per origin
node and per author). Defaults and behavior are in FEDERATION_DESIGN §7. Log every limit hit to the
audit log. The RF ingress and egress limits belong in Phase 1, since they're useful even for a
standalone node.

---

## What's good and worth keeping

* Simple, memorable command set that works from any APRS messaging radio.
* SQLite: perfect for a Pi — zero admin, a single file to back up.
* Support for both Direwolf (TCP KISS) and Bluetooth KISS HTs — good flexibility for field deployment.
* Tactical call + FCC call separation is the right idea for ARES.
* GPLv3 — your fork must stay GPLv3 and keep the license. See `FORK_NOTES.md`.
