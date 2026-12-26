# Airwave Log

**Airwave Log** is an offline-first **dual RTL2832U Android hardware client** paired with a **self-hosted spatiotemporal web hub**, built for:
- **Home Base Monitoring (UK / Europe):** Aviation (118–137 MHz AM + HF VOLMET), Marine VHF (156–162 MHz + Ch 16/67 Coastguard), AIS, and ADS-B.
- **Overland Desert Roadtrips (Europe → North Africa):** Zero-cell PMR446, 27 MHz CEPT CB, GPS-stamped RF logging, vehicle RFI spur masking, Close Call unknown signal hunting, APRS, and TPMS.
- **City Driving & Android Auto:** Urban overload guard, digital/encrypted buzz auto-skip, `Media3` steering-wheel replay/lockout, audio ducking, and night-vision red dashboard mode.

---

## Repository Structure

```text
airwave-log/
├── shared/
│   ├── sync-protocol.md             # v1 REST contract between Android & server
│   └── presets/uk_eu_nafrica.json   # 48 UK / EU / North Africa channel presets
├── dsp-core/                        # Portable C++20 SDR DSP library + unit tests
│   ├── include/airwavelog/          # IqSource, FftEngine, RfiSpurMask, CloseCall, VfoChannel, ParkWindowPlanner
│   ├── src/
│   └── tests/test_dsp_core.cpp
├── server/                          # Self-hosted FastAPI + SQLite WAL/FTS5 + Vanilla Web UI
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── airwave_server/              # DB, keyword/entity indexer, sync/query/export API, demo seeder
│   ├── web/                         # Zero-dependency interactive map, timeline scrubber & audio inspector
│   └── tests/test_server.py
├── android/                         # Multi-module Kotlin + Compose + NDK client (API 29+, arm64-v8a)
│   ├── dsp-native/                  # CMake JNI bridge -> dsp-core + DualDongleManager
│   ├── ai-pipeline/                 # AudioGatePipeline (500ms pre-roll), WhisperTranscriber, LocalEntityTagger
│   ├── data/                        # Room DB + FTS4 + presets/telemetry/RFI entities
│   ├── sync/                        # OkHttp AirwaveSyncApi + WorkManager SyncWorker
│   ├── car-auto/                    # Android Auto Media3 MediaLibraryService + TTS readback
│   └── app/                         # ForegroundService + Jetpack Compose Home / Car / Overland UI
└── docker-compose.yml               # One-command self-hosted deployment
```

---

## Dual RTL2832U Hardware Wiring (1 Dipole → 2 Sticks)

For generic RTL2832U sticks (`SMA-Female`), an `SMA-KE` FM bandstop filter (88–108 MHz), and a 50 Ω 2-way `SMA-Female` RF power splitter:

```text
[Dipole Coax] ──► (SMA-F) [FM Bandstop] (SMA-F) ──► [RG-316 SMA-M/M] ──► (SMA-F) [2-Way Splitter]
  (SMA-Male)                                                                      (SMA-F)  (SMA-F)
                                                                                     │        │
                                                                           [RG-316 SMA-M/M] [RG-316 SMA-M/M]
                                                                                     │        │
                                                                                     ▼        ▼
                                                                                 (SMA-F)    (SMA-F)
                                                                                [Stick 1]  [Stick 2]
                                                                                     │        │
                                                                            [USB-A Ext+Ferr] [USB-A Ext+Ferr]
                                                                                     └───┬────┘
                                                                                         ▼
                                                               [45W+ PD Power] ──► [USB PD Hub] ──► [Tablet]
```

> Use standard **SMA** connectors (inner pin on male, pinhole on female), **not** RP-SMA. Protect bare `SMA-KE` PCB boards with heat-shrink tubing or tape.

---

## Quickstart: Self-Hosted Web Hub

### Docker Compose (Recommended for Home NAS / Server)
```bash
AIRWAVE_SEED_DEMO=1 docker compose up --build
```
Open `http://localhost:8765`. Set `AIRWAVE_API_TOKEN` in your environment to require `Authorization: Bearer <token>` on `/api/v1/sync/*`.

### Local Python
```bash
pip install -r server/requirements.txt
AIRWAVE_SEED_DEMO=1 PYTHONPATH=server python3 -m uvicorn airwave_server.main:app --host 0.0.0.0 --port 8765
```

### Run Tests
```bash
# C++20 DSP Core (8 tests)
cmake -S dsp-core -B dsp-core/build -DBUILD_TESTING=ON
cmake --build dsp-core/build
ctest --test-dir dsp-core/build --output-on-failure

# Self-Hosted Server & Sync API
PYTHONPATH=server python3 -m unittest discover -s server/tests -v
```

---

## Android Client Build

Open `android/` in **Android Studio** (with Android SDK 35, NDK 27.x, and CMake 3.22.1 installed) or build via Gradle:

```bash
cd android && gradle :app:assembleDebug
```

Point the **Overland & Sync** tab at your self-hosted server URL (LAN IP, Tailscale, or WireGuard address). See [`shared/sync-protocol.md`](shared/sync-protocol.md) for the exact sync contract.
