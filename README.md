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
├── dsp-core/                        # Portable C++20 SDR DSP library + unit tests (links rf-decoders-rs)
│   ├── include/airwavelog/          # IqSource, FftEngine, Demodulator, Scanner, VoicePipeline, DSP backends
│   ├── src/
│   └── tests/test_dsp_core.cpp
├── rf-decoders-rs/                  # Memory-safe Rust RF packet decoders (ADS-B DF17, AX.25/APRS, AIS)
├── server-dotnet/                   # Primary self-hosted .NET 10 Native AOT Web Hub (SQLite WAL/FTS5 + SSE)
├── server/                          # Reference Python FastAPI server + shared web/ static UI + adapters
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── airwave_server/              # DB, SSE broker, keyword/entity indexer, Whisper HTTP hook, REST routes
│   ├── web/                         # Zero-dependency map (offline vectors + optional OSM), timeline, Rigs/RFI modal
│   └── tests/test_server.py         # Integration, simulator & Bearer auth tests
├── tools/
│   ├── sdr_simulator.py             # Hardware sync simulator (GPS tracks, telemetry, WAV clips)
│   ├── sidecar_bridge.py            # Pipe rtl_433 / AIS-catcher / dumpvdl2 stdout -> Web Hub ingest API
│   ├── vendor_librtlsdr_android.sh  # Stage optional librtlsdr + libusb for direct USB-OTG builds
│   └── benchmark_vs_competitors.py  # Reproducible .NET vs Python + Rust ADS-B benchmark suite
├── android/                         # Multi-module Kotlin + Compose + NDK client (API 29+, arm64-v8a & x86_64)
│   ├── dsp-native/                  # CMake JNI bridge -> dsp-core (FFT, RFI mask, Close Call) + DualDongleManager
│   ├── ai-pipeline/                 # AudioGatePipeline (500ms pre-roll), WhisperTranscriber, LocalEntityTagger
│   ├── data/                        # Room DB + FTS4 + bundled uk_eu_nafrica.json + CHIRP parser
│   ├── sync/                        # OkHttp AirwaveSyncApi + WorkManager SyncWorker & SyncScheduler
│   ├── car-auto/                    # Android Auto Media3 MediaLibraryService + ForwardingPlayer + TTS
│   └── app/                         # ForegroundService + Jetpack Compose live spectrum, Car Dash & Sync UI
└── docker-compose.yml               # One-command self-hosted .NET 10 Native AOT deployment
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

---

## Testing Without Hardware (Android Emulator + Android Auto DHU + Virtual Dual RTL2832U)

You can test the **entire stack end-to-end** on your computer before your dongles arrive:

### 1. Start the Self-Hosted Web Hub
```bash
AIRWAVE_SEED_DEMO=1 docker compose up --build
# Or local Python:
AIRWAVE_SEED_DEMO=1 PYTHONPATH=server python3 -m uvicorn airwave_server.main:app --host 0.0.0.0 --port 8765
```

### 2. Start the Virtual Dual RTL2832U Emulator
```bash
python3 tools/virtual_rtltcp.py --host 0.0.0.0 --port1 1234 --port2 1235
```
* **Stick #1 (`:1234`):** Marine Ch 16/67 NFM, Aviation Guard 121.5 AM, London Info, PMR446 Ch 8, CEPT CB Ch 19.
* **Stick #2 (`:1235`):** Permanent vehicle RFI spurs (`446.048` / `145.125 MHz`), periodic Close Call desert pop-up (`446.15625 MHz`), and genuine **1090 MHz ADS-B Mode-S DF17** IQ pulses (`KLM1023`, `4840D6`).
* Replay a real recorded `.cu8` IQ capture with `--cu8-file path/to/capture.cu8`.

### 3. Run the Multi-ABI Android APK in Android Studio Emulator
1. Download **`airwave-log-debug-apk`** from the latest green GitHub Actions run (includes both **`arm64-v8a`** and **`x86_64`** native libraries!).
2. Drag the APK onto a running Android Emulator (`Pixel Tablet` / `10.1" Tablet`).
3. In **Home Monitor**, connect to `10.0.2.2:1234` (or `10.0.2.2:1235` for RFI spurs / Close Call / `1090 ADS-B` `KLM1023` decode!).
4. In **Overland & Sync**, leave Server URL at `http://10.0.2.2:8765` → tap **Test** → **Log Sample Tx** → **Sync Now** and watch it appear live in `http://localhost:8765` via SSE.
5. **Android Auto DHU:** Install *Android Auto Desktop Head Unit Emulator* in Android Studio SDK Tools, run `adb forward tcp:5277 tcp:5277`, start DHU, and test Airwave Log's Media3 profiles and steering-wheel controls.

### 4. Run All Automated & End-to-End Tests
```bash
# C++20 DSP Core + ADS-B/APRS/AIS + VoicePipeline + Geofence/CTCSS/TPMS + rtl_tcp loopback (18 tests)
cmake -S dsp-core -B dsp-core/build -DBUILD_TESTING=ON
cmake --build dsp-core/build
ctest --test-dir dsp-core/build --output-on-failure

# C++20 <-> Virtual Dual RTL2832U end-to-end integration (4 tests)
python3 -m unittest tools/test_virtual_rtltcp.py -v

# Self-Hosted Server, Sync API, Stats, Delete, Simulator & Bearer Auth (7 tests)
PYTHONPATH=server python3 -m unittest discover -s server/tests -v

# Layer 1 Full-Stack E2E (Virtual Dual RTL2832U -> C++20 Probe WAV/ADS-B/CloseCall -> FastAPI/SSE -> Playwright Chromium)
python3 tools/e2e_stack_test.py -v

# Layer 1 Full-Stack E2E against .NET 10 / Native AOT server backend
dotnet build server-dotnet/AirwaveLog.Server.csproj -c Release
python3 tools/e2e_stack_test.py --server-backend dotnet --require-browser -v
# Native AOT single-binary publish (requires clang + zlib1g-dev + libsqlite3-dev):
# dotnet publish server-dotnet/AirwaveLog.Server.csproj -c Release -r linux-x64 -p:PublishAot=true -o out-aot

# Rust memory-safe RF packet decoders (ADS-B DF17, AX.25/APRS, Marine AIS) linked into C++20 dsp-core
cargo test --manifest-path rf-decoders-rs/Cargo.toml
cargo build --release --manifest-path rf-decoders-rs/Cargo.toml

# Layer 2 Android Emulator Instrumented E2E (with a running AVD in `adb devices`)
./tools/run_emulator_e2e.sh
```

### Documentation & Emulator Routes
* [`docs/feature-overview.md`](docs/feature-overview.md) — Complete Airwave Log v1 feature overview across DSP, Android/Auto, and `.NET 10 Native AOT` hub.
* [`docs/install-guide.md`](docs/install-guide.md) — Step-by-step install guide (Docker Compose AOT, standalone binary, Python hub, Android APK/DHU, Pi `rtl_tcp`, sidecars & emulator).
* [`docs/ideas-and-roadmap.md`](docs/ideas-and-roadmap.md) — v2+ roadmap and brainstorm of extra uses for dual RTL2832U tuners in UK/EU/North Africa.
* [`docs/architecture.md`](docs/architecture.md) — End-to-end system diagram, dual-dongle role matrix, threading & sync design.
* [`docs/hardware-and-compliance.md`](docs/hardware-and-compliance.md) — `SMA-KE` dual-stick wiring, Android Auto USB-OTG rules, 4x4 RFI checklist, and UK/EU/Morocco band notes.
* [`docs/v1-field-test-checklist.md`](docs/v1-field-test-checklist.md) — Day-1 hardware bring-up, RF calibration, and side-by-side competitor test matrix.
* [`docs/benchmarks.md`](docs/benchmarks.md) — `.NET 10` vs Python FastAPI and `rust-rf` ADS-B throughput benchmarks.
* [`docs/gpx-routes/morocco_overland.gpx`](docs/gpx-routes/morocco_overland.gpx) & [`docs/gpx-routes/uk_channel_coast.gpx`](docs/gpx-routes/uk_channel_coast.gpx) — Ready-to-load GPX tracks for Android Studio Emulator → Extended Controls → Location.

### Android Studio Build
```bash
cd android && gradle :app:assembleDebug
```
See [`shared/sync-protocol.md`](shared/sync-protocol.md) for the exact sync contract.
