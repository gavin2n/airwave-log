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
├── dsp-core/                        # Portable C++20 SDR DSP library + 14 unit tests
│   ├── include/airwavelog/          # IqSource, FftEngine, Demodulator, Scanner, VoicePipeline, ADS-B/APRS/AIS
│   ├── src/
│   └── tests/test_dsp_core.cpp
├── server/                          # Self-hosted FastAPI + SQLite WAL/FTS5 + SSE + Vanilla Web UI
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── airwave_server/              # DB, SSE broker, keyword/entity indexer, Whisper HTTP hook, REST routes
│   ├── web/                         # Zero-dependency map (offline vectors + optional OSM), timeline, Rigs/RFI modal
│   └── tests/test_server.py         # Integration, simulator & Bearer auth tests
├── tools/
│   └── sdr_simulator.py             # Hardware sync simulator (GPS tracks, telemetry, WAV clips)
├── android/                         # Multi-module Kotlin + Compose + NDK client (API 29+, arm64-v8a)
│   ├── dsp-native/                  # CMake JNI bridge -> dsp-core (FFT, RFI mask, Close Call) + DualDongleManager
│   ├── ai-pipeline/                 # AudioGatePipeline (500ms pre-roll), WhisperTranscriber, LocalEntityTagger
│   ├── data/                        # Room DB + FTS4 + bundled uk_eu_nafrica.json + CHIRP parser
│   ├── sync/                        # OkHttp AirwaveSyncApi + WorkManager SyncWorker & SyncScheduler
│   ├── car-auto/                    # Android Auto Media3 MediaLibraryService + ForwardingPlayer + TTS
│   └── app/                         # ForegroundService + Jetpack Compose live spectrum, Car Dash & Sync UI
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
Open `http://localhost:8765`. Set `AIRWAVE_API_TOKEN` to require `Authorization: Bearer <token>` on `/api/v1/sync/*`. Set `AIRWAVE_WHISPER_URL` (e.g., `http://whisper:8000/v1/audio/transcriptions`) to enable `POST /api/v1/transmissions/{id}/retranscribe` against a local `faster-whisper` sidecar.

### Local Python & Live Hardware Simulator
```bash
pip install -r server/requirements.txt
AIRWAVE_SEED_DEMO=1 PYTHONPATH=server python3 -m uvicorn airwave_server.main:app --host 0.0.0.0 --port 8765
```

In a second terminal, stream simulated Morocco overland or UK Channel traffic straight into the live UI (updates automatically via SSE):
```bash
python3 tools/sdr_simulator.py --server http://127.0.0.1:8765 --route morocco --count 4 --interval 2.0
```

### Run Tests
```bash
# C++20 DSP Core + ADS-B/APRS/AIS decoders + VoicePipeline + rtl_tcp loopback (14 tests)
cmake -S dsp-core -B dsp-core/build -DBUILD_TESTING=ON
cmake --build dsp-core/build
ctest --test-dir dsp-core/build --output-on-failure

# Self-Hosted Server, Sync API, Simulator & Bearer Auth (6 tests)
PYTHONPATH=server python3 -m unittest discover -s server/tests -v
```

---

## Android Client Build

GitHub Actions builds a ready-to-sideload **`airwave-log-debug-apk`** artifact on every push/PR to `main` or `feat/**`. You can also open `android/` in **Android Studio** (SDK 35, NDK 27.2, CMake 3.22.1) or run:

```bash
cd android && gradle :app:assembleDebug
```

Point the **Overland & Sync** tab at your self-hosted server URL (LAN IP, Tailscale, or WireGuard address) and tap **Test** → **Sync Now**. See [`shared/sync-protocol.md`](shared/sync-protocol.md) for the exact sync contract.
