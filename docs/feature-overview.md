# Airwave Log — Feature Overview (v1)

**Airwave Log** turns two inexpensive RTL2832U SDR dongles and an Android tablet into an **offline-first RF recorder, signal hunter, and car-friendly scanner**, backed by a fast **self-hosted `.NET 10 Native AOT` web hub** for long-term spatiotemporal indexing, playback, and analytics.

It is purpose-built for **UK + Europe + North Africa** across three everyday scenarios:

- **Home Base Monitoring:** Park one tuner on UK/EU aviation (118–137 MHz AM + HF VOLMET) and marine VHF (Ch 16/67 Coastguard, port ops) while the second tracks `1090 MHz` ADS-B or `162 MHz` AIS continuously.
- **Overland Desert Roadtrips:** Zero-cell logging of PMR446, 27 MHz CEPT CB, Close Call unknown signal hunting, APRS, and 433.92 MHz TPMS — all GPS-stamped and buffered locally until you hit Wi-Fi or Starlink.
- **City Driving & Android Auto:** Urban overload protection, automatic skipping of encrypted/digital buzz, steering-wheel replay/lockout via `Media3`, audio ducking, and a Night-Vision Red dashboard.

---

## 1. Dual-Dongle Modes & Role Matrix

Airwave Log keeps two tuners assigned to complementary roles so you never miss a voice call while hunting telemetry:

| Mode | Dongle #1 (`VOICE`) | Dongle #2 (`HUNTER_TELEMETRY`) | Automatic Protections |
| :--- | :--- | :--- | :--- |
| **HOME** | Airband AM + Marine VHF (Ch 16/67/72/77/12/14) | Continuous `1090 MHz` ADS-B or `162 MHz` AIS | Optional LAN `faster-whisper` re-transcription |
| **CITY** | Local legal voice (Air / Port / PMR446 / Ham) | Urban overload watch or helicopter ADS-B | ADC overload gain step-down + aggressive digital/TETRA buzz skip |
| **DESERT** | PMR446 (Ch 1–16) + CEPT CB 27 MHz + Air Guard | Wideband Close Call hunter with RFI mask subtracted, or `144.800` APRS / `433.92` TPMS | 100% offline Room + WAV buffer, GPS track black box, Night-Vision Red UI |
| **CAMP** | Duty-cycle watch on emergency / weather channels | Weather sat (`137 MHz`) or APRS / TPMS | Low-power thermal guard + emergency-only audio wake |

---

## 2. RF & DSP Core (`dsp-core` C++20 + `rf-decoders-rs` Rust)

All untrusted packet parsing runs in memory-safe **Rust** (`rf-decoders-rs`), linked behind clean C++20 adapter interfaces inside `dsp-core`:

- **Live Spectrum & Waterfall (`FftEngine`):** Real-time 1024+ point FFT feeding the Android Compose UI and noise-floor estimation.
- **Vehicle RFI Spur Masking (`RfiSpurMask`):** Record your 4×4's baseline RF noise (chargers, LED bars, alternator, inverter) so constant in-cab spurs are subtracted automatically during Close Call hunting and synced to the Web Hub.
- **Close Call Unknown Signal Hunter (`CloseCallDetector`):** Flags sudden strong nearby transmissions outside your scan list (e.g., convoys, marshals, nearby repeaters) and logs frequency, RSSI, and GPS coordinates.
- **Multi-VFO Demodulation & Squelch:** AM, NFM, and WFM demodulators with CTCSS tone detection and multi-channel digital down-conversion.
- **500 ms Pre-Roll Audio Gate:** Keeps a rolling pre-trigger buffer so the first syllable of a call isn't clipped when squelch opens.
- **Digital / Encrypted Buzz Auto-Skip:** Detects unmodulated/constant digital buzz (e.g. encrypted TETRA/DMR noise on a voice dongle) and skips immediately so driving audio stays quiet.
- **Built-in Digital Packet Decoders:**
  - **Mode-S DF17 ADS-B (`1090 MHz`, Rust):** Benchmarked at **238.45 MSPS (~119× real-time @ 2 MSPS)** with 100% decode rate down to `σ = 0.12` synthetic noise.
  - **AX.25 / APRS (`144.800 MHz`, Rust):** Position and status packets from amateur stations and overland rigs.
  - **Marine AIS (`161.975 / 162.025 MHz`, Rust):** Vessel MMSI, position, speed, and heading.
  - **TPMS `433.92 MHz` (C++20):** Tire-pressure sensor burst detection for proximity/follower awareness.
- **Offline Geofencing & Presets:** Pure offline bounding-box classifier (`UK`, `EU`, `GIBRALTAR_STRAIT`, `NAFRICA`) backed by **48 curated channel presets** (`uk_eu_nafrica.json`) across 8 bands (`AIRBAND`, `CB27`, `HAM`, `HF_VOLMET`, `MARINE`, `PMR446`, `TELEMETRY`, `WEATHER_SAT`), with downloadable **CHIRP CSV** export (`/api/v1/presets/chirp.csv`).
- **Serial Collision Handling:** `DualDongleManager` handles budget RTL2832U sticks that share EEPROM serial `00000001` and tracks per-stick PPM offset.

---

## 3. Android Tablet/Phone Client & Android Auto

The Kotlin + Jetpack Compose app (`android/`, API 29+) is organised into **4 tabs**:

- **Monitor:** Live `rtl_tcp` dual-stick connection controls, spectrum/waterfall view, tuning, overload/thermal status, and live decoded callsigns/telemetry.
- **Car Dash:** Large high-contrast driving controls (HOLD / RESUME, Lockout, Skip, Replay) with a **Night-Vision Red** theme for desert night driving.
- **Presets:** Browse and one-tap tune the 48 UK/EU/North Africa presets bundled in Room.
- **Sync:** Server URL & Bearer token config, connectivity **Test**, **Calibrate RFI** capture, offline queue counters, sample log trigger, and manual **Sync Now**.

### Android Auto (`car-auto` module, `Media3`)
- Exposes Airwave Log as a `MediaLibraryService` for head-unit browsing and profile switching (`HOME` / `CITY` / `DESERT`).
- Maps steering-wheel buttons to **Skip / Replay / Lockout** via `ForwardingPlayer`.
- Handles **audio ducking** and UK **TTS** callouts for urgent or nearby alerts.

### On-Device AI & Offline Pipeline (`ai-pipeline` & `data`)
- Clean port interfaces in `AudioBackends.kt` (`AudioDenoiser`, `VoiceActivityDetector`, `AudioEncoder`, `SpeechToTextEngine`) with zero-dependency default shims so native engines (`whisper.cpp`, `sherpa-onnx`, `rnnoise`, `opus`) can plug in cleanly.
- `LocalEntityTagger` flags urgency, callsigns, frequencies, and keywords locally.
- Every transmission is saved in **Room + FTS4** with a stable `client_uuid` and local WAV clip, plus continuous `LocationManager` GPS track logging (permission-checked and API 34+ safe).

---

## 4. Self-Hosted `.NET 10 Native AOT` Web Hub

The web hub (`server-dotnet/`) is a zero-NuGet, zero-reflection `.NET 10` Minimal API compiled to a standalone single binary via `PublishAot=true`, backed by SQLite WAL + FTS5.

### Performance Snapshot
*(Measured locally against identical SQLite FTS5 workloads — full details in [`docs/benchmarks.md`](benchmarks.md).)*

- **Cold start:** `427.4 ms` (`.NET 10` Release DLL) vs `633.2 ms` (Python FastAPI)
- **Sync write latency (`POST /api/v1/sync/batch` p50):** **`1.53 ms`** vs `20.79 ms` (~13.6× faster)
- **FTS5 search latency (p50):** **`1.88 ms`** vs `4.61 ms` (~2.5× faster)
- **CI Native AOT artifact:** ~`5.8 MB` zipped Linux `x64` binary (`airwave-server-dotnet-linux-x64-aot`)

### Web Hub Features & API
- **Idempotent Offline-First Sync:** `POST /api/v1/sync/batch` upserts by `client_uuid`, deduplicates RFI masks, handles orphan `trip_id` safely, and returns `missing_audio_uuids[]` so interrupted uploads resume automatically. Verified WAV/Opus uploads check `X-Content-SHA256` on `POST /api/v1/sync/audio/{clientUuid}`.
- **Real-Time Live Feed (`GET /api/v1/events`):** Server-Sent Events push new transmissions, telemetry, and alerts straight to open browsers.
- **Zero-Dependency Spatiotemporal Web UI (`server/web/`):**
  - Offline vector coastlines (UK / EU / North Africa) with optional dark OSM underlay.
  - Full-text search (`FTS5`), bounding-box, time-window, band, mode, urgency, trip, and starred filters.
  - Interactive timeline activity scrubber and per-transmission **RSSI proximity sparkline** (`/rssi-trend`).
  - Waveform audio player, **Trip Digest** modal (`/api/v1/trips/{tripId}/digest`), **Band & Urgency stats** (`/api/v1/stats/bands`), and **Rigs / RFI Masks** modal.
  - One-click **GeoJSON**, **GPX**, and **CSV** exports (`/api/v1/export/{geojson,gpx,csv}`).
- **Overland & Tactical Analytics:**
  - **Follower Alerts (`GET /api/v1/analytics/followers`):** Highlights repeated TPMS/device IDs appearing across multiple spaced GPS checkpoints.
  - **Camp Watch Diff (`POST /api/v1/analytics/camp-diff`):** Compares baseline vs current RF captures to spot new arrivals at a remote camp.
- **Server Re-Transcription:** `POST /api/v1/transmissions/{id}/retranscribe` forwards archived audio to any OpenAI-compatible `faster-whisper` HTTP server (`AIRWAVE_WHISPER_URL`).
- **Interoperability & External Ingest:**
  - **Rdio Scanner compatibility:** `POST /api/call-upload`.
  - **External SDR sidecar endpoints:** `POST /api/v1/ingest/rtl433`, `/api/v1/ingest/ais`, and `/api/v1/ingest/acars` (fed by [`tools/sidecar_bridge.py`](../tools/sidecar_bridge.py)).
  - **Presets & CHIRP export:** `GET /api/v1/presets` and `GET /api/v1/presets/chirp.csv`.

---

## 5. Modular Ports & Adapters

To keep core logic clean and avoid hard-locking GPL/heavy dependencies:

| Layer | Port / Abstraction | Current Adapters |
| :--- | :--- | :--- |
| **C++20 `dsp-core/`** | `IFftBackend`, `IDemodBackend`, `IAdsbDecoderBackend` | Built-in C++20, **Rust `rf-decoders-rs`** (`AIRWAVE_HAS_RUST_RF`), optional `liquid-dsp` shim (`AIRWAVE_USE_LIQUID_DSP`) |
| **Kotlin `ai-pipeline/`** | `AudioDenoiser`, `VoiceActivityDetector`, `AudioEncoder`, `SpeechToTextEngine` | Zero-dep default shims (ready for `whisper.cpp`, `sherpa-onnx`, `rnnoise`, `opus`) |
| **Python `server/`** | `adapters/` (`base.py`, `ais.py`, `acars.py`, `rtl433.py`, `transcription.py`) | `PyAisAdapter` + fallback, JSON ACARS/`rtl_433` adapters, `FasterWhisperAdapter` / `HttpWhisperAdapter` / `NullTranscriberAdapter` |

---

## 6. v1 Scope Notes (What Still Needs Hardware or Optional Weights)

To stay transparent about what is already verified vs what activates on delivery day:

- **Direct USB-OTG (`librtlsdr`):** Out of the box, Android connects over `rtl_tcp` (e.g. a glovebox Pi or `tools/virtual_rtltcp.py`). `tools/vendor_librtlsdr_android.sh` stages `rtlsdrblog/rtl-sdr-blog` + `libusb`, and wiring `ENABLE_LIBRTLSDR=ON` enables `nativeConfigureUsbFd()`.
- **On-device AI model weights:** `AudioBackends.kt` ships with clean zero-dep shims so the APK stays small (~14 MB) until you bundle `whisper.cpp` / `rnnoise` / `opus` native libs and model weights (server-side `faster-whisper` works immediately via Docker).
- **Real-world competitor benchmarks:** Reference tools (`readsb`, `AIS-catcher`, `rtl_433`, `dumpvdl2`, `acarsdec`, `dsd-neo`, `RFSentinel`, `SDR++`) are not installed in the cloud CI VM; see [`docs/v1-field-test-checklist.md`](v1-field-test-checklist.md) to run them side-by-side once your hardware arrives.
