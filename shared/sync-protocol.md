# Airwave Log Sync Protocol (v1)

This document defines the REST contract between the offline-first Android hardware client (`android/sync`) and the self-hosted Airwave Log Web Hub (`server/`).

## Authentication

When the server environment variable `AIRWAVE_API_TOKEN` is set, every `/api/v1/sync/*` endpoint requires:

```http
Authorization: Bearer <AIRWAVE_API_TOKEN>
```

When `AIRWAVE_API_TOKEN` is unset or empty, authentication is disabled for local LAN testing.

## Endpoints

### 1. `GET /api/v1/sync/status`

Health check and device sync status.

**Optional query params:** `device_id`

**Response (`200 OK`):**
```json
{
  "status": "ok",
  "server_time_utc": "2026-12-26T12:00:00Z",
  "auth_required": false,
  "capabilities": {
    "fts5": true,
    "retranscribe": false,
    "audio_variants": ["raw", "denoised"]
  },
  "counts": {
    "devices": 1,
    "trips": 2,
    "transmissions": 18,
    "telemetry_points": 24,
    "track_points": 42
  },
  "device": null
}
```

### 2. `POST /api/v1/sync/batch`

Idempotent batch upsert of device metadata, trip metadata, RF transmissions, telemetry snapshots (ADS-B / AIS / APRS / TPMS), GPS drive-track points, and vehicle RFI spur masks.

**Request (`application/json`):**
```json
{
  "device": {
    "id": "tablet-active5-01",
    "name": "Galaxy Tab Active5",
    "model": "SM-X306B",
    "app_version": "0.1.0"
  },
  "trip": {
    "id": "trip-morocco-2026",
    "name": "Atlas & Merzouga Overland",
    "mode": "DESERT",
    "region": "NAFRICA",
    "started_utc": "2026-12-20T06:30:00Z",
    "ended_utc": null,
    "notes": "Two RTL2832U dongles via PD hub"
  },
  "transmissions": [
    {
      "client_uuid": "550e8400-e29b-41d4-a716-446655440000",
      "trip_id": "trip-morocco-2026",
      "started_utc": "2026-12-20T09:14:22Z",
      "ended_utc": "2026-12-20T09:14:31Z",
      "duration_ms": 9000,
      "freq_hz": 446093750,
      "modulation": "NFM",
      "bandwidth_hz": 12500,
      "channel_label": "PMR446 Ch 8 (Calling)",
      "band": "PMR446",
      "mode": "DESERT",
      "tuner_id": "SDR_VOICE",
      "rssi_db": -61.5,
      "snr_db": 18.2,
      "lat": 31.1024,
      "lon": -4.0118,
      "alt_m": 720.0,
      "heading_deg": 142.0,
      "speed_mps": 12.4,
      "gps_accuracy_m": 4.0,
      "transcript": "Convoy lead, dune crest clear ahead, watch soft sand near the wash.",
      "transcript_source": "device_whisper",
      "transcript_confidence": 0.87,
      "language": "en",
      "starred": false,
      "notes": "",
      "has_raw_audio": true,
      "has_denoised_audio": true
    }
  ],
  "telemetry_points": [
    {
      "client_uuid": "660e8400-e29b-41d4-a716-446655440001",
      "trip_id": "trip-morocco-2026",
      "source": "APRS",
      "target_id": "CN8XX-9",
      "callsign_or_name": "CN8XX-9",
      "observed_utc": "2026-12-20T09:14:00Z",
      "lat": 31.12,
      "lon": -4.03,
      "alt_m": 710.0,
      "heading_deg": 180.0,
      "speed_mps": 10.0,
      "metadata": {"comment": "Overland Land Cruiser"}
    }
  ],
  "track_points": [
    {
      "trip_id": "trip-morocco-2026",
      "observed_utc": "2026-12-20T09:14:22Z",
      "lat": 31.1024,
      "lon": -4.0118,
      "alt_m": 720.0,
      "heading_deg": 142.0,
      "speed_mps": 12.4
    }
  ],
  "rfi_masks": [
    {
      "vehicle_name": "Overland 4x4",
      "calibrated_utc": "2026-12-20T06:15:00Z",
      "bins": [{"freq_hz": 145125000, "power_db": -48.2}]
    }
  ]
}
```

**Response (`200 OK`):**
```json
{
  "accepted": 1,
  "duplicates": 0,
  "telemetry_accepted": 1,
  "telemetry_duplicates": 0,
  "track_points_accepted": 1,
  "rfi_masks_accepted": 1,
  "missing_audio_uuids": ["550e8400-e29b-41d4-a716-446655440000"],
  "server_time_utc": "2026-12-26T12:00:01Z"
}
```

- `client_uuid` guarantees idempotent retries over flaky cellular/Starlink links.
- For each transmission accepted (or already existing) without stored audio on the server, its `client_uuid` is returned in `missing_audio_uuids`.

### 3. `POST /api/v1/sync/audio/{client_uuid}`

Uploads an audio clip (`.opus`, `.ogg`, `.wav`, `.flac`, or `.m4a`) linked to an existing `transmissions.client_uuid`.

**Query params:**
- `variant`: `raw` or `denoised` (default: `denoised`)

**Headers:**
- `X-Content-SHA256` (optional): hex-encoded SHA-256 digest of the uploaded file. If provided and mismatched, the server rejects with `422 Unprocessable Entity`.

**Body:** `multipart/form-data` with field `file`.

**Response (`200 OK`):**
```json
{
  "client_uuid": "550e8400-e29b-41d4-a716-446655440000",
  "variant": "denoised",
  "sha256": "e3b0c442...",
  "bytes": 18432,
  "audio_url": "/api/v1/transmissions/12/audio?variant=denoised"
}
```
