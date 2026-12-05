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
- [ ] DB: WAL mode, `schema_version` table + migration runner
- [ ] Fix help typo (R18); remove circular import (R19)

**Exit:** 7 days on the Pi with no unplanned restarts. A test with a digipeater in range creates no
duplicate posts. Re-sending the same `P` twice gives `Already posted`. A scripted flood of commands
from one call gets throttled while other users are still served. Pulling and restoring the KISS
connection recovers without intervention.

## Phase 2 — Refactor to a core service layer  *(~1–2 weekends)*

- [ ] `core.py` with `post_bulletin()`, `send_message()`, `list_bulletins()`, etc.
- [ ] `commands.py` becomes parse-only (text in → core call → reply lines out)
- [ ] `radio.py` owns the one KISS connection (D3)
- [ ] Migration v2 (FEDERATION_DESIGN §10): `record_id`, `seq`, `hash`, `scope`, `priority`, etc.
      Every new local record gets `<NODE>-<seq>` and a SHA-256 hash, even before federation exists (D7)
- [ ] Simulated KISS interface (`KISS_INTERFACE = SIM`) so two instances can run on the Windows
      laptop without radios

**Exit:** all tests green; RF behavior identical to Phase 1.

## Phase 3 — Statewide bulletins over MQTT  *(~2–3 weekends)*

- [ ] `federation.py` using `paho-mqtt` 2.x (`CallbackAPIVersion.VERSION2`), plain TCP to the **local** broker
- [ ] `[FEDERATION]` config section; disabled by default
- [ ] Envelope + validation; hash verification; dedup on `record_id`; per-origin `seq` gap logging (D7)
- [ ] Outbox table + publisher thread; QoS 1; delete on PUBACK
- [ ] **Rate limiting, federation side:** ingress per origin node and per author, payload/length/time
      checks, throttling with cool-down; egress limits on own outbox (FEDERATION_DESIGN §7.3–7.4)
- [ ] `PS` / `PSU` commands (open to all, rate-limited)
- [ ] `L` tags `[ST]` / `[NE]`; `L S`, `L L` filters; urgent statewide sorts first
- [ ] Status topic with Last-Will (`online`/`offline`), plus throttle state
- [ ] Mosquitto bridge config per node + hub, plain text (see `deploy/mosquitto/`)

**Test plan:**
1. Two instances + Mosquitto on the Windows laptop (SIM interface).
2. Two Pis on the bench with real radios on different test frequencies, bridged through a hub.
3. Take one node's WAN down, post 5 bulletins on the other, restore the WAN: all 5 arrive exactly once.
4. Flood test: a script publishes 200 records as a fake node. Receivers throttle it and keep working,
   and the throttle shows in logs and status.
5. Confirm nothing received over MQTT is ever transmitted on RF.

**Exit:** two regional nodes in the field for a month, used for at least one net or exercise.

## Phase 4 — Operations  *(~2 weekends)*

- [ ] `N` command: node status table from retained status topics
- [ ] **Sync request** topic: a node asks an origin to re-publish a missing `seq` range; new or
      long-offline nodes catch up on current statewide bulletins (D7)
- [ ] Optional Ed25519 per-node signature (`sig`) for attribution (not access control)
- [ ] Health status: uptime, outbox depth, last RF heard, rate-limit counters, version
- [ ] Nightly `sqlite3 .backup` to USB stick or remote
- [ ] Install script or Ansible playbook for building new nodes reproducibly

## Phase 5 — Cross-node direct messages  *(~2–3 weekends)*

- [ ] `users` table populated on every RF interaction; retained `directory/<NODE>` publish
- [ ] `S <call>` routing: local → directory → `@NODE` explicit
- [ ] `…/msg/<NODE>` inbox handling: store in the recipient's mailbox; **no RF notification** (D4).
      The recipient sees the "msg for you" hint on their next contact
- [ ] Optional read receipts back to the sender's node, shown in `M`
- [ ] Unknown recipient / destination offline: keep in the outbox with a TTL, then mark failed in the
      sender's `M`

## Phase 6 — Exercise, document, deploy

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
