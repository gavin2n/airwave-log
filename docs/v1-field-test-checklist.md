# Airwave Log v1 Hardware Arrival & Side-by-Side Test Checklist

## 1. Hardware Bring-Up (1 Dipole -> 2 Generic RTL2832U Sticks)
- [ ] Wrap bare `SMA-KE` FM bandstop filter PCB in heat-shrink/tape (prevents shorts in a 4×4 or desk tray).
- [ ] Verify standard **SMA** pins (not RP-SMA): Dipole (`SMA-M`) → FM Bandstop (`SMA-F`/`SMA-F`) → RG-316 (`SMA-M/M`) → 2-Way Splitter (`SMA-F` in, 2× `SMA-F` out) → 2× RG-316 (`SMA-M/M`) → Stick #1 & Stick #2 (`SMA-F`).
- [ ] Connect both dongles through **USB-A extensions with snap-on ferrites** into a **45W+ powered USB PD hub** → tablet.
- [ ] Confirm both dongles enumerate cleanly (`lsusb` on Pi or Android USB prompt).

## 2. RF Calibration
- [ ] **PPM Frequency Offset:** Tune a known strong local reference (e.g., ATIS/VOLMET or local 2 m repeater) and record PPM offset per stick.
- [ ] **Gain / Overload Check:** Start manual gain ~28–36 dB in city (watch the `OVERLOAD` flag); raise to ~40–48 dB in desert.
- [ ] **Vehicle RFI Masking (4×4):** Engine idling + LED lightbar + USB chargers ON → open **Sync → Calibrate RFI** → verify spurs are masked in Web Hub **Rigs** modal.

## 3. Side-by-Side Competitor / Reference Testing
Run these against the **same antenna splitter port** to benchmark Airwave Log's real-world sensitivity, decode rate, and CPU/battery draw:

| What to Compare | Competitor / Reference Tool | Command / App |
| :--- | :--- | :--- |
| **ADS-B 1090 MHz** | `readsb` / `dump1090-fa` | `readsb --device-type rtlsdr --net` vs Airwave Log `rust-rf` |
| **Marine AIS** | `AIS-catcher` | `AIS-catcher -d:1 -N 8100` (feed into `/api/v1/ingest/ais` via `sidecar_bridge.py`) |
| **433/868 MHz TPMS & Sensors** | `rtl_433` | `rtl_433 -f 433.92M -F json \| python3 tools/sidecar_bridge.py --mode rtl433` |
| **Aviation ACARS / VDL2** | `dumpvdl2` / `acarsdec` | `dumpvdl2 --rtlsdr 1 --output decoded:json:file:path=- \| python3 tools/sidecar_bridge.py --mode acars` |
| **Digital Voice (DMR / dPMR446 / TETRA)** | `dsd-neo` | Run alongside Stick #2 for talkgroup/radio-ID checks |
| **Android Mobile UX / TPMS Follower** | `RFSentinel` / `SDR++` | Compare SNR sensitivity, battery draw, and Android Auto behavior |

Run `python3 tools/benchmark_vs_competitors.py` anytime to record your host's reproducible server + ADS-B metrics.

## 4. Android Auto & Field Smoke Test
- [ ] Remember single USB-C port rule: use **wireless Android Auto** (phone) or **glovebox Pi `rtl_tcp`** when driving.
- [ ] Verify Android Auto **DHU**: `adb forward tcp:5277 tcp:5277` → test profile switch (`HOME` / `CITY` / `DESERT`) and steering-wheel Skip / Replay callbacks.
- [ ] Load `docs/gpx-routes/morocco_overland.gpx` and verify GPS track logging + offline queue + auto-sync when back on Wi-Fi/LTE.
- [ ] Self-hosted hub boot: `AIRWAVE_SEED_DEMO=1 docker compose up --build` (runs `.NET 10 Native AOT` binary on `:8765`).
