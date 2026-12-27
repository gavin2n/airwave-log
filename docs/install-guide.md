# Airwave Log — Installation & Deployment Guide

This guide walks through installing every part of **Airwave Log v1**: the self-hosted **`.NET 10 Native AOT` Web Hub**, the **Android tablet/phone client** (plus **Android Auto**), **dual RTL2832U** receiver connection modes (`rtl_tcp` vs optional USB-OTG), optional **Whisper** transcription, and **external SDR sidecars**.

> For antenna/splitter wiring (`SMA-KE` FM bandstop, RG-316, ferrites, PD hub) and UK/EU/North Africa band rules, see [`docs/hardware-and-compliance.md`](hardware-and-compliance.md).

---

## Deployment Options at a Glance

| Component | Recommended Option | Alternative |
| :--- | :--- | :--- |
| **Web Hub (Archive, Search, Live Map)** | Docker Compose (`.NET 10 Native AOT` on `:8765`) | Standalone Linux `x64` AOT binary, or Python FastAPI (`server/`) |
| **Heavy Server Re-Transcription** | `faster-whisper-server` Docker sidecar (`AIRWAVE_WHISPER_URL`) | Local Whisper HTTP API (OpenAI-compatible `/v1/audio/transcriptions`) |
| **Android Hardware Client** | Download `airwave-log-debug-apk` from GitHub Actions | Build locally with Gradle + Android NDK 27.2 + Rust targets |
| **Dual RTL2832U Transport** | Glovebox Raspberry Pi running `rtl_tcp` (`:1234` / `:1235`) | Direct USB-OTG (requires vendoring `librtlsdr` — see Section 6) |
| **Extra Digital Decoders (Optional)** | `rtl_433` / `AIS-catcher` / `dumpvdl2` via `sidecar_bridge.py` | Built-in Rust ADS-B DF17, AX.25/APRS, AIS, and C++20 TPMS |
| **No-Hardware Testing** | `tools/virtual_rtltcp.py` + Android Emulator + Android Auto DHU | Replay real `.cu8` IQ files with `--cu8-file` |

---

## 1. Self-Hosted Web Hub (Recommended: Docker Compose)

`docker-compose.yml` builds and runs the zero-NuGet **`.NET 10 Native AOT`** single-binary server (`server-dotnet/Dockerfile`) backed by SQLite WAL + FTS5.

### Prerequisites
- Docker Engine + Docker Compose v2 (home NAS, mini-PC, Linux server, or workstation).
- ~150 MB disk for the image plus storage for archived WAV/Opus clips in the `airwave_data` volume.

### First Boot
```bash
git clone https://github.com/gavin2n/airwave-log.git
cd airwave-log

# Generate a strong Bearer token for /api/v1/sync/*
export AIRWAVE_API_TOKEN="$(openssl rand -hex 24)"

# Optional: seed UK Channel & Morocco Overland demo logs on first boot
export AIRWAVE_SEED_DEMO=1

docker compose up -d --build
```

Open **`http://localhost:8765`** in your browser and verify:
```bash
curl http://localhost:8765/api/v1/health
```

> **Security Note:** Never expose plain HTTP `:8765` directly to the public internet. For remote access while travelling, put the hub behind **Tailscale** / **WireGuard** or a reverse proxy with TLS (Caddy / Nginx / Traefik), and always set `AIRWAVE_API_TOKEN`.

### Environment Variables

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `AIRWAVE_DATA_DIR` | `/data` (container) or `./data` | Directory holding the SQLite WAL database and uploaded audio clips. |
| `AIRWAVE_API_TOKEN` | *(empty — open LAN)* | If set, requires `Authorization: Bearer <token>` on `/api/v1/sync/*`. |
| `AIRWAVE_SEED_DEMO` | `0` | Set to `1` on an empty DB to load UK Channel & Morocco Overland sample data. |
| `AIRWAVE_WHISPER_URL` | *(empty)* | OpenAI-compatible transcription endpoint (e.g. `http://whisper:8000/v1/audio/transcriptions`) for `POST /api/v1/transmissions/{id}/retranscribe`. |
| `AIRWAVE_WEB_DIR` | `/app/server/web` | Override path to static Web UI files when running outside Docker. |
| `AIRWAVE_PRESETS_PATH` | `/app/shared/presets/uk_eu_nafrica.json` | Override path to channel presets JSON. |
| `AIRWAVE_COT_TCP_PORT` | *(0 — disabled)* | Optional TCP port (e.g. `8088`) streaming live CoT XML to ATAK / WinTAK / iTAK. |
| `ASPNETCORE_URLS` | `http://0.0.0.0:8765` | Listen interface and port. |

### Optional: Local `faster-whisper` Sidecar
Uncomment the `whisper` service and `AIRWAVE_WHISPER_URL` line in `docker-compose.yml`, then run:
```bash
docker compose up -d --build
```
The first boot downloads the configured Whisper model (`Systran/faster-whisper-small` by default) into the `whisper_cache` volume. On an NVIDIA GPU host, switch to a CUDA `faster-whisper-server` image and set the matching model size (`medium` / `large-v3`).

---

## 2. Web Hub Alternative A: Standalone `.NET 10` Native AOT Binary

If you prefer systemd over Docker on Ubuntu/Debian:

1. **Download** the prebuilt `airwave-server-dotnet-linux-x64-aot` artifact from the latest green GitHub Actions run, **or build from source**:
   ```bash
   sudo apt-get install -y clang zlib1g-dev libsqlite3-dev
   dotnet publish server-dotnet/AirwaveLog.Server.csproj \
     -c Release -r linux-x64 -p:PublishAot=true -o out-aot
   ```
2. **Ensure runtime SQLite library is present:**
   ```bash
   sudo apt-get install -y libsqlite3-0
   ```
3. **Run it:**
   ```bash
   ASPNETCORE_URLS=http://0.0.0.0:8765 \
   AIRWAVE_DATA_DIR=$HOME/airwave-data \
   AIRWAVE_WEB_DIR=$(pwd)/server/web \
   AIRWAVE_PRESETS_PATH=$(pwd)/shared/presets/uk_eu_nafrica.json \
   AIRWAVE_API_TOKEN="your-secret-token" \
   ./out-aot/airwave-server-dotnet
   ```

---

## 3. Web Hub Alternative B: Python FastAPI Reference Server

The original Python server (`server/`) remains in the repo as a reference implementation and for local adapter experiments (e.g. `pyais`):

```bash
pip install -r server/requirements.txt
# Optional adapter packages (pyais, faster-whisper):
# pip install -r server/requirements-optional.txt

AIRWAVE_SEED_DEMO=1 PYTHONPATH=server \
  python3 -m uvicorn airwave_server.main:app --host 0.0.0.0 --port 8765
```

For performance comparisons between `.NET 10` and FastAPI, see [`docs/benchmarks.md`](benchmarks.md).

---

## 4. Android Client & Android Auto

### Option A: Install Prebuilt APK (Fastest)
1. Download **`airwave-log-debug-apk`** from the latest green GitHub Actions run (contains both **`arm64-v8a`** and **`x86_64`** native libraries with the cross-compiled Rust RF decoders linked in).
2. Enable **Install unknown apps** on your Android tablet/phone (API 29+ / Android 10+).
3. Install via file manager or `adb`:
   ```bash
   adb install -r airwave-log-debug.apk
   ```

### Option B: Build from Source
Prerequisites:
- JDK 17+, Android SDK (API 34+), **Android NDK `27.2.12479018`**, CMake 3.22+, Gradle.
- Rust toolchain with Android targets:
  ```bash
  rustup target add aarch64-linux-android x86_64-linux-android
  ```
- Cross-compile `rf-decoders-rs` staticlibs (see `.github/workflows/ci.yml` for the exact NDK clang linker flags) and build:
  ```bash
  cd android
  gradle :app:assembleDebug
  ```
The APK is written to `android/app/build/outputs/apk/debug/`.

### First-Time App Configuration
1. Grant **Location** permission if you want GPS-stamped transmissions and track logging (`RadioForegroundService` degrades gracefully to media playback foreground mode without location permission on Android 14+).
2. Open the **Sync** tab:
   - Set **Server URL** to your hub (e.g. `http://100.x.y.z:8765` over Tailscale, or `http://10.0.2.2:8765` from the Android Emulator).
   - Enter your `AIRWAVE_API_TOKEN` if enabled.
   - Tap **Test** to verify connectivity.
3. Open the **Monitor** tab and connect to your `rtl_tcp` endpoints (`<pi-ip>:1234` and `<pi-ip>:1235`, or `10.0.2.2:1234` / `:1235` on emulator).
4. Once installed in a quiet spot with vehicle electronics running, go to **Sync → Calibrate RFI** to record your 4×4's permanent spur mask.

### Android Auto & DHU Testing
Because a single USB-C port cannot act as both wired Android Auto peripheral and USB-OTG host:
- Use **wireless Android Auto** (built-in or AAWireless) if running dongles directly on your phone, **or**
- Use a **glovebox Raspberry Pi `rtl_tcp` server** so your tablet/phone has zero SDR cables on the dash.

To test with the **Android Auto Desktop Head Unit (DHU)**:
1. Install *Android Auto Desktop Head Unit Emulator* via Android Studio → SDK Manager → SDK Tools.
2. Enable developer mode in Android Auto on your phone/tablet and start the Head Unit Server.
3. On your computer:
   ```bash
   adb forward tcp:5277 tcp:5277
   ~/Android/Sdk/extras/google/auto/desktop-head-unit
   ```

---

## 5. Recommended Field Hardware Setup: Raspberry Pi `rtl_tcp` Box

A headless Raspberry Pi Zero 2 W or Pi 4 tucked into a glovebox or home attic running two `rtl_tcp` instances keeps USB cables off the dash and works cleanly with **both** Android Auto and the desktop Web Hub.

```bash
# On Raspberry Pi OS (Debian/Ubuntu)
sudo apt-get update
sudo apt-get install -y rtl-sdr

# Blacklist the default DVB-T TV driver so RTL2832U stays free for SDR
echo 'blacklist dvb_usb_rtl28xxu' | sudo tee /etc/modprobe.d/blacklist-rtlsdr.conf
sudo modprobe -r dvb_usb_rtl28xxu || true

# Verify both dongles are visible
rtl_test -t

# Start Stick #1 (Voice) and Stick #2 (Hunter / Telemetry)
# Note: generic dongles often share serial "00000001"; use device index -d 0 / -d 1
# or program unique serials with `rtl_eeprom -d 1 -s 00000002` (unplug other stick first).
rtl_tcp -d 0 -a 0.0.0.0 -p 1234 -s 2048000 &
rtl_tcp -d 1 -a 0.0.0.0 -p 1235 -s 2048000 &
```

Tip: Create two small `systemd` units (with `Restart=always`) so both tuners come back automatically when the vehicle ignition powers the Pi.

---

## 6. Direct Android USB-OTG (`librtlsdr`, Optional)

Out of the box, the Android client talks to **`rtl_tcp`** (works with zero GPL native dependencies in the APK). To enable direct USB-OTG support via `librtlsdr`:

```bash
./tools/vendor_librtlsdr_android.sh
```

This clones `rtlsdrblog/rtl-sdr-blog` (RTL-SDR Blog V3/V4 bias-tee & notch support) and `libusb` under `android/dsp-native/third_party/`.

> **Note:** `nativeConfigureUsbFd()` stays disabled (`return JNI_FALSE`) until the vendored CMake/`Android.mk` targets are wired up and built with `-DENABLE_LIBRTLSDR=ON` (`-PenableLibrtlsdr=true`). Review **GPL-2.0 / LGPL-2.1+** obligations before distributing APKs built with `librtlsdr`/`libusb`.

---

## 7. Optional External SDR Sidecars (`sidecar_bridge.py`)

Feed mature GPL/external decoders directly into Airwave Log's Web Hub without tainting the core codebase. `tools/sidecar_bridge.py` reads stdout lines and POSTs them to the hub's ingest API (add `--token "$AIRWAVE_API_TOKEN"` if auth is enabled, and `--trip-id <id>` to attach events to a trip).

```bash
# 1. 433.92 / 868 MHz TPMS, weather stations & ISM sensors (rtl_433)
rtl_433 -d 1 -f 433.92M -F json \
  | python3 tools/sidecar_bridge.py --mode rtl433 --server http://127.0.0.1:8765

# 2. Marine AIS NMEA stream (AIS-catcher)
AIS-catcher -d:1 -N 8100 # or pipe !AIVDM lines on stdout:
# ... | python3 tools/sidecar_bridge.py --mode ais --server http://127.0.0.1:8765

# 3. Aviation VDL2 / ACARS decoded JSON (dumpvdl2 / acarsdec)
dumpvdl2 --rtlsdr 1 --output decoded:json:file:path=- \
  | python3 tools/sidecar_bridge.py --mode acars --server http://127.0.0.1:8765
```

---

## 8. Install & Test Without Hardware (Full Emulator Stack)

You can exercise the entire stack before your dongles arrive:

```bash
# Terminal 1: Web Hub with demo data
AIRWAVE_SEED_DEMO=1 docker compose up --build

# Terminal 2: Virtual Dual RTL2832U (Stick #1 voice on :1234, Stick #2 RFI/CloseCall/ADS-B on :1235)
python3 tools/virtual_rtltcp.py --host 0.0.0.0 --port1 1234 --port2 1235

# Terminal 3 (optional): Replay real GPX routes or push simulated traffic
python3 tools/sdr_simulator.py --server http://127.0.0.1:8765 --route morocco --count 4 --interval 2.0
```

Load [`docs/gpx-routes/morocco_overland.gpx`](gpx-routes/morocco_overland.gpx) or [`docs/gpx-routes/uk_channel_coast.gpx`](gpx-routes/uk_channel_coast.gpx) in Android Studio Emulator → **Extended Controls → Location** to test geofencing and GPS logging.

---

## 9. Verifying Your Installation (Automated Tests & Benchmarks)

```bash
# Rust RF packet decoders (ADS-B DF17, AX.25/APRS, Marine AIS)
cargo test --manifest-path rf-decoders-rs/Cargo.toml

# C++20 DSP Core + rtl_tcp loopback
cmake -S dsp-core -B dsp-core/build -DBUILD_TESTING=ON
cmake --build dsp-core/build
ctest --test-dir dsp-core/build --output-on-failure

# Full-stack E2E against .NET 10 + Playwright Chromium
dotnet build server-dotnet/AirwaveLog.Server.csproj -c Release
python3 tools/e2e_stack_test.py --server-backend dotnet --require-browser -v

# Reproducible server & ADS-B benchmark
python3 tools/benchmark_vs_competitors.py
```

When your physical dongles arrive, follow [`docs/v1-field-test-checklist.md`](v1-field-test-checklist.md) for day-1 bring-up, PPM/gain/RFI calibration, and side-by-side competitor checks.
