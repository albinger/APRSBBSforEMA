# APRS BBS for EMS — Fork Notes

**APRS BBS for EMS** is a fork of [TC²-BBS APRS](https://github.com/TheCommsChannel/TC2-APRS-BBS)
by TheCommsChannel, adapted for emergency-communications use. Regional BBS nodes are reachable by RF,
and they share statewide bulletins (and later, messages) with each other over MQTT.

> ⚠️ **Not for private communications.** All traffic (RF, MQTT between nodes, every node's database)
> is unencrypted plain text and is copied statewide. Never use it for patient, personal, or otherwise
> sensitive information.

| Document | What's in it |
|---|---|
| `docs/FEDERATION_DESIGN.md` | Design decisions D1–D10 (D10: content stored as retained MQTT records), architecture, records, topics, commands, **rate limiting** |
| `docs/CODE_REVIEW.md` | Findings R1–R21 on the upstream code; matching `# FORK-NOTE [Rn]` comments in the source |
| `docs/ROADMAP.md` | Phased plan with checklists and exit criteria (Phase 0 complete) |
| `docs/DEV_ENVIRONMENT.md` | Windows 11 dev setup, Raspberry Pi deployment, field-node checklist |
| `deploy/` | systemd units, Mosquitto node-bridge and hub examples |
| `tools/bridge_spike.py` | Bench test for the MQTT retained-store design (roadmap Phase 2); run it on the Pi |

## Status

* **Phase 0 complete:** the upstream code runs unchanged on the Pi.
* **Next:** Phase 2 bench test (`tools/bridge_spike.py`) decides whether MQTT can be the content store.
* The Python source is still **unchanged from upstream** apart from added `# FORK-NOTE` review comments.
  User-visible renaming (startup banner, welcome text) is the first item in Phase 1.
* `example_config.ini` has commented-out `[FEDERATION]` and `[LIMITS]` blocks documenting planned settings.

## Renaming the repository

On GitHub: your fork → **Settings → General → Repository name** → `APRS-BBS-for-EMS`. GitHub
redirects the old URL, and your `upstream` remote is unaffected. Update your local clone with:
```bash
git remote set-url origin https://github.com/<you>/APRS-BBS-for-EMS.git
```
Keep the line "forked from TheCommsChannel/TC2-APRS-BBS" in the GitHub sidebar. It's automatic for a
real fork, and it's good attribution.

## Pulling upstream changes

```bash
git fetch upstream && git merge upstream/main
```
Keeping fork-specific code in **new modules** (`core.py`, `radio.py`, `store.py`, `index.py`, `records.py`, `ratelimit.py`)
rather than heavily editing upstream files makes those merges much easier.

## License obligations (GPLv3)

Upstream is GPLv3, so APRS BBS for EMS is GPLv3 too:
* Keep `LICENSE` and the existing copyright notices, and credit TC²-BBS as the original work in the README.
* Mark modified files as changed, with a date (GPLv3 §5a). A header line such as
  `# Modified 2026-12 by <CALL> for APRS BBS for EMS; see FORK_NOTES.md` is enough.
* If you give the software to other groups, give them the source too. A public GitHub repo does that.
* A rename is fine under GPLv3. Just don't present it as the upstream author's product.
