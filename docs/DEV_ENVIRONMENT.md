# Development Environment — APRS BBS for EMS (Windows 11 dev, Raspberry Pi deploy)

## Target platform

* **Raspberry Pi OS Lite (64-bit)**, currently based on Debian 13 "Trixie" (Python 3.13).
  The previous Bookworm-based release (Python 3.11) also works. Pi 4 or Pi 5 recommended; a Pi 3B+ is fine for one node.
* Debian/Raspberry Pi OS block `pip install` into the system Python (PEP 668),
  so always use a **virtual environment** (the upstream README already does this).
* Keep code compatible with **Python 3.11+** so both OS releases work.

## Windows 11 development setup

Python code is portable here; only the TNC connection differs. Two options:

### Option A — native Windows (simplest)
1. Install Python 3.13 from python.org (check "Add to PATH"), Git for Windows, and VS Code.
2. In the repo:
   ```powershell
   py -3.13 -m venv venv
   .\venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   pip install pytest paho-mqtt
   ```
3. Install **Mosquitto for Windows** (mosquitto.org) — it can run as a service on `localhost:1883`.
4. For RF testing from Windows, **Direwolf has a Windows build**; KISS TCP on port 8001 works
   exactly as on the Pi. Or point `KISS_HOST` at the Pi on your LAN and develop against its Direwolf.

### Option B — WSL2 (Ubuntu/Debian)
Closer to the Pi (same paths, systemd, bash scripts). USB/Bluetooth radios are awkward in WSL2,
so use TCP KISS to a Direwolf on the Pi or on Windows.

### Running two instances on one machine (federation testing)
After roadmap item R11 (`--config`), create `lab/ne/config.ini` and `lab/sw/config.ini` with different
`TACTICAL_CALL`, `NODE_ID`, and `DB_PATH`, then:
```powershell
python main.py --config lab\ne\config.ini
python main.py --config lab\sw\config.ini
```
With the Phase 3 simulated interface (`KISS_INTERFACE = SIM`) you don't need a radio at all.

### Storage bench test (roadmap Phase 2)
Run on the Pi, as your normal user (not sudo), from the repo folder:
```bash
sudo apt install mosquitto            # the test starts its own brokers on ports 18830-18832
./venv/bin/pip install "paho-mqtt>=2.0"
./venv/bin/python tools/bridge_spike.py
./venv/bin/python tools/bridge_spike.py --bridge-proto mqttv311
```
Each run prints a PASS/FAIL table and leaves a `spike-results-<time>/` folder with `results.json`
and every broker's log. FEDERATION_DESIGN §4.6 explains what each result means.
Your normal Mosquitto on port 1883 is not touched.

### Watching MQTT traffic
```powershell
mosquitto_sub -h localhost -t "emsbbs/#" -v -V mqttv5
```
MQTT Explorer (GUI) is handy too.

## Raspberry Pi deployment

```bash
sudo apt update && sudo apt full-upgrade
sudo apt install git python3-venv direwolf mosquitto mosquitto-clients sqlite3
# Bluetooth TNC users also: sudo apt install expect

sudo useradd -r -m -d /opt/ems-bbs -s /usr/sbin/nologin emsbbs
sudo usermod -aG dialout,audio emsbbs   # serial/Bluetooth TNC + sound card
sudo -u emsbbs git clone https://github.com/<you>/APRS-BBS-for-EMS.git /opt/ems-bbs/app
cd /opt/ems-bbs/app
sudo -u emsbbs python3 -m venv venv
sudo -u emsbbs ./venv/bin/pip install -r requirements.txt
sudo -u emsbbs cp example_config.ini config.ini   # then edit
sudo cp deploy/ems-bbs.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now ems-bbs
journalctl -u ems-bbs -f
```

Direwolf: run it as its own systemd service with `KISSPORT 8001` in `direwolf.conf` and set
`KISS_INTERFACE = TCP` in the BBS config. A sound-card interface (e.g. Digirig, DRA-series) plus
a mobile radio is more robust for a 24/7 regional node than a Bluetooth HT.

Mosquitto: see `deploy/mosquitto/` for the local-listener + bridge example.

### Reliability checklist for a field node
* Quality power supply; UPS HAT or battery with low-voltage shutdown
* SSD boot or high-endurance SD card; consider overlayfs (raspi-config → Performance) once stable
* `systemctl enable` for direwolf, mosquitto, ems-bbs; test a cold power-cycle
* NTP when online; consider an RTC module (Pi 5 has an RTC connector) — correct UTC time matters
  for bulletin expiry and federation ordering
