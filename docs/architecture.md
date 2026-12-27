# Airwave Log — System Architecture

Airwave Log splits radio reception into two cooperating halves so the mobile hardware stays lean, cool, and off-grid capable while heavy archiving, indexing, and optional GPU transcription live on self-hosted hardware.

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│                         ANDROID HARDWARE CLIENT                              │
│                                                                              │
│  [RTL2832U #1 USB-OTG] ──┐                          ┌─ [GPS / GNSS]          │
│  [RTL2832U #2 USB-OTG] ──┼─► :dsp-native (C++20) ──►├─ [Thermal Guard (°C)]  │
│  [rtl_tcp / Pi / Emu ] ──┘    • FftEngine (1024+)   │                        │
│                               • RfiSpurMask         ▼                        │
│                               • CloseCallDetector   :app RadioSessionCtrl    │
│                               • Multi-VFO DDC       • Dual-tuner roles       │
│                               • AM/NFM/WFM + CTCSS  • Geofence auto-switch   │
│                               • 500ms Pre-Roll      • Room FTS + WAV clips   │
│                               • Digital Buzz Skip   • Compose Home/Car/Sync  │
│                               • ADS-B / APRS / AIS                           │
│                               • TPMS 433.92 MHz     ▼                        │
│                                      │        :car-auto (Android Auto)       │
│                                      ▼        • Media3 MediaLibraryService   │
│                               :ai-pipeline    • Steering-wheel Skip/Replay   │
│                               • AudioGate     • Audio ducking + UK TTS       │
│                               • LocalTagger                                  │
│                               • WavWriter           ▼                        │
│                               • Whisper hook  :sync (WorkManager + OkHttp)   │
└─────────────────────────────────────────────────────┼────────────────────────┘
                                                      │ HTTPS/HTTP + Bearer
                                                      │ SHA-256 audio verify
                                                      ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                    SELF-HOSTED WEB HUB  (Docker / NAS)                       │
│                                                                              │
│  FastAPI (server/airwave_server/)                                            │
│  • POST /api/v1/sync/batch          (idempotent client_uuid upsert)          │
│  • POST /api/v1/sync/audio/{uuid}   (raw/denoised + SHA-256 check)           │
│  • GET  /api/v1/events              (SSE live push to open browsers)         │
│  • GET  /api/v1/transmissions       (FTS5 + bbox + time + freq + urgency)    │
│  • GET  /api/v1/stats/bands         (band & urgency analytics)               │
│  • POST /api/v1/transmissions/{id}/retranscribe (optional faster-whisper)    │
│  • DELETE /api/v1/transmissions/{id} (DB + FTS + audio file cleanup)         │
│  • SQLite WAL + FTS5 triggers       (zero-maintenance single file DB)        │
│                                                                              │
│  Zero-Dependency Web UI (server/web/)                                        │
│  • Offline vector coastlines (UK/EU/NAfrica) + optional dark OSM underlay    │
│  • Live SSE feed + timeline activity scrubber + RSSI proximity sparkline     │
│  • Waveform audio player + correlated ±5m telemetry + GPX/GeoJSON/CSV export │
└──────────────────────────────────────────────────────────────────────────────┘
```

## Dual-Dongle Role Matrix

| Operating Mode | Dongle #1 (`VOICE`) | Dongle #2 (`HUNTER_TELEMETRY`) | Automatic Guards |
| :--- | :--- | :--- | :--- |
| **HOME (UK/EU)** | Park-Window Airband AM + Marine VHF Ch 16/67/72/77/12/14 | Continuous `1090 MHz` ADS-B or `162 MHz` AIS | Optional LAN `faster-whisper` re-transcription |
| **CITY** | Local curated legal voice (Air/Port/PMR446/Ham) | Urban overload watch or heli ADS-B | ADC overload gain step-down + aggressive digital/TETRA buzz skip |
| **DESERT** | Priority PMR446 (Ch 1–16) + CEPT CB 27 MHz + Air Guard | Wideband Close Call Hunter subtracting Vehicle RFI Mask, or `144.800` APRS / `433.92` TPMS | 100% offline Room/WAV buffer, GPS black box, Night-Vision Red UI |
| **CAMP** | Duty-cycle watch on emergency/weather channels | Weather sat (`137 MHz` NOAA/Meteor) or APRS/TPMS | Low-power thermal guard + emergency-only audio wake |

## Threading & Memory Model

* **DSP Core (`dsp-core/`):** Zero heap churn in hot sample loops where possible, strict C++20 `-Wall -Wextra -Wpedantic`, compiles identically on Linux (`g++` / `clang++`) and Android NDK 27.2 (`arm64-v8a` + `x86_64`).
* **Offline-First Sync:** Every transmission receives a stable `client_uuid` on the Android client. Metadata batches return `missing_audio_uuids[]` so interrupted cellular or Starlink uploads resume without duplicating rows or re-uploading verified WAV/Opus clips.
* **Geofencing (`geofence.hpp`):** Pure offline bounding-box classifier distinguishing `UK`, `EU`, `GIBRALTAR_STRAIT`, and `NAFRICA` regions so band plans and whisper prompt hints adapt automatically without cell service.
