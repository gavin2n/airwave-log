from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from airwave_server.auth import get_api_token, require_sync_auth
from airwave_server.db import get_audio_dir, get_conn
from airwave_server.events import broker
from airwave_server.indexer import TranscriptionWorker, analyze_transmission, assign_thread_id, format_utc

router = APIRouter(prefix="/api/v1/sync", tags=["sync"])
_worker = TranscriptionWorker()
_SAFE_UUID_RE = re.compile(r"\A[A-Za-z0-9_-]{4,128}\Z")
_ALLOWED_EXTS = {".opus", ".ogg", ".wav", ".flac", ".m4a"}
_MAX_AUDIO_BYTES = 25 * 1024 * 1024


class DevicePayload(BaseModel):
    id: str
    name: str
    model: str = ""
    app_version: str = ""


class TripPayload(BaseModel):
    id: str
    name: str
    mode: str = "HOME"
    region: str = "UK"
    started_utc: str
    ended_utc: str | None = None
    notes: str = ""


class TransmissionPayload(BaseModel):
    client_uuid: str
    trip_id: str | None = None
    started_utc: str
    ended_utc: str | None = None
    duration_ms: int = 0
    freq_hz: int
    modulation: str = "NFM"
    bandwidth_hz: int = 12500
    channel_label: str = ""
    band: str = "OTHER"
    mode: str = "HOME"
    tuner_id: str = "SDR_VOICE"
    rssi_db: float | None = None
    snr_db: float | None = None
    lat: float | None = None
    lon: float | None = None
    alt_m: float | None = None
    heading_deg: float | None = None
    speed_mps: float | None = None
    gps_accuracy_m: float | None = None
    transcript: str = ""
    transcript_source: str = "device_whisper"
    transcript_confidence: float | None = None
    language: str = "en"
    starred: bool = False
    notes: str = ""
    has_raw_audio: bool = False
    has_denoised_audio: bool = False


class TelemetryPayload(BaseModel):
    client_uuid: str
    trip_id: str | None = None
    source: str
    target_id: str
    callsign_or_name: str = ""
    observed_utc: str
    lat: float | None = None
    lon: float | None = None
    alt_m: float | None = None
    heading_deg: float | None = None
    speed_mps: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TrackPointPayload(BaseModel):
    trip_id: str | None = None
    observed_utc: str
    lat: float
    lon: float
    alt_m: float | None = None
    heading_deg: float | None = None
    speed_mps: float | None = None


class RfiMaskPayload(BaseModel):
    vehicle_name: str
    calibrated_utc: str
    bins: list[dict[str, Any]] = Field(default_factory=list)


class SyncBatchRequest(BaseModel):
    device: DevicePayload
    trip: TripPayload | None = None
    transmissions: list[TransmissionPayload] = Field(default_factory=list)
    telemetry_points: list[TelemetryPayload] = Field(default_factory=list)
    track_points: list[TrackPointPayload] = Field(default_factory=list)
    rfi_masks: list[RfiMaskPayload] = Field(default_factory=list)


@router.get("/status")
def sync_status(device_id: str | None = Query(default=None), _: None = Depends(require_sync_auth)) -> dict[str, Any]:
    with get_conn() as conn:
        counts = {
            "devices": conn.execute("SELECT COUNT(*) AS c FROM devices").fetchone()["c"],
            "trips": conn.execute("SELECT COUNT(*) AS c FROM trips").fetchone()["c"],
            "transmissions": conn.execute("SELECT COUNT(*) AS c FROM transmissions").fetchone()["c"],
            "telemetry_points": conn.execute("SELECT COUNT(*) AS c FROM telemetry_points").fetchone()["c"],
            "track_points": conn.execute("SELECT COUNT(*) AS c FROM track_points").fetchone()["c"],
        }
        device_row = None
        if device_id:
            row = conn.execute("SELECT * FROM devices WHERE id = ?", (device_id,)).fetchone()
            device_row = dict(row) if row else None

    from airwave_server.adapters import adapter_capabilities

    return {
        "status": "ok",
        "server_time_utc": format_utc(),
        "auth_required": bool(get_api_token()),
        "capabilities": {
            "fts5": True,
            "retranscribe": _worker.enabled,
            "audio_variants": ["raw", "denoised"],
            "adapters": adapter_capabilities(),
        },
        "counts": counts,
        "device": device_row,
    }


@router.post("/batch")
def sync_batch(payload: SyncBatchRequest, _: None = Depends(require_sync_auth)) -> dict[str, Any]:
    now_utc = format_utc()
    accepted = 0
    duplicates = 0
    tel_accepted = 0
    tel_duplicates = 0
    track_accepted = 0
    rfi_accepted = 0
    missing_audio_uuids: list[str] = []

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO devices (id, name, model, app_version, last_sync_utc, created_utc)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                model = excluded.model,
                app_version = excluded.app_version,
                last_sync_utc = excluded.last_sync_utc
            """,
            (
                payload.device.id,
                payload.device.name,
                payload.device.model,
                payload.device.app_version,
                now_utc,
                now_utc,
            ),
        )

        if payload.trip:
            conn.execute(
                """
                INSERT INTO trips (id, device_id, name, mode, region, started_utc, ended_utc, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    mode = excluded.mode,
                    region = excluded.region,
                    ended_utc = COALESCE(excluded.ended_utc, trips.ended_utc),
                    notes = CASE WHEN excluded.notes <> '' THEN excluded.notes ELSE trips.notes END
                """,
                (
                    payload.trip.id,
                    payload.device.id,
                    payload.trip.name,
                    payload.trip.mode,
                    payload.trip.region,
                    payload.trip.started_utc,
                    payload.trip.ended_utc,
                    payload.trip.notes,
                ),
            )

        def _ensure_trip_exists(tid: str | None, started_utc: str, mode: str = "HOME") -> None:
            if not tid:
                return
            conn.execute(
                """
                INSERT OR IGNORE INTO trips (id, device_id, name, mode, region, started_utc, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (tid, payload.device.id, tid, mode, "AUTO", started_utc, "Auto-created on sync"),
            )

        for tx in payload.transmissions:
            existing = conn.execute(
                "SELECT id, raw_audio_path, denoised_audio_path FROM transmissions WHERE client_uuid = ?",
                (tx.client_uuid,),
            ).fetchone()
            if existing:
                duplicates += 1
                needs_raw = tx.has_raw_audio and not existing["raw_audio_path"]
                needs_den = tx.has_denoised_audio and not existing["denoised_audio_path"]
                if needs_raw or needs_den:
                    missing_audio_uuids.append(tx.client_uuid)
                continue

            trip_id = tx.trip_id or (payload.trip.id if payload.trip else None)
            _ensure_trip_exists(trip_id, tx.started_utc, tx.mode)
            ended_utc = tx.ended_utc or tx.started_utc
            analysis = analyze_transmission(tx.transcript, band=tx.band, freq_hz=tx.freq_hz)
            thread_id = assign_thread_id(conn, tx.freq_hz, tx.started_utc)

            conn.execute(
                """
                INSERT INTO transmissions (
                    client_uuid, device_id, trip_id, thread_id, started_utc, ended_utc,
                    duration_ms, freq_hz, modulation, bandwidth_hz, channel_label, band,
                    mode, tuner_id, rssi_db, snr_db, lat, lon, alt_m, heading_deg, speed_mps,
                    gps_accuracy_m, transcript, transcript_source, transcript_confidence,
                    language, urgency, entities_json, keywords_json, starred, notes,
                    created_utc, updated_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tx.client_uuid,
                    payload.device.id,
                    trip_id,
                    thread_id,
                    tx.started_utc,
                    ended_utc,
                    tx.duration_ms,
                    tx.freq_hz,
                    tx.modulation,
                    tx.bandwidth_hz,
                    tx.channel_label,
                    tx.band,
                    tx.mode,
                    tx.tuner_id,
                    tx.rssi_db,
                    tx.snr_db,
                    tx.lat,
                    tx.lon,
                    tx.alt_m,
                    tx.heading_deg,
                    tx.speed_mps,
                    tx.gps_accuracy_m,
                    tx.transcript,
                    tx.transcript_source,
                    tx.transcript_confidence,
                    tx.language,
                    analysis.urgency,
                    json.dumps(analysis.entities),
                    json.dumps(analysis.keywords),
                    1 if tx.starred else 0,
                    tx.notes,
                    now_utc,
                    now_utc,
                ),
            )
            accepted += 1
            if tx.has_raw_audio or tx.has_denoised_audio:
                missing_audio_uuids.append(tx.client_uuid)

        for tp in payload.telemetry_points:
            tp_trip_id = tp.trip_id or (payload.trip.id if payload.trip else None)
            _ensure_trip_exists(tp_trip_id, tp.observed_utc)
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO telemetry_points (
                    client_uuid, device_id, trip_id, source, target_id, callsign_or_name,
                    observed_utc, lat, lon, alt_m, heading_deg, speed_mps, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tp.client_uuid,
                    payload.device.id,
                    tp_trip_id,
                    tp.source.upper(),
                    tp.target_id,
                    tp.callsign_or_name,
                    tp.observed_utc,
                    tp.lat,
                    tp.lon,
                    tp.alt_m,
                    tp.heading_deg,
                    tp.speed_mps,
                    json.dumps(tp.metadata),
                ),
            )
            if cur.rowcount > 0:
                tel_accepted += 1
            else:
                tel_duplicates += 1

        for pt in payload.track_points:
            pt_trip_id = pt.trip_id or (payload.trip.id if payload.trip else None)
            _ensure_trip_exists(pt_trip_id, pt.observed_utc)
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO track_points (
                    device_id, trip_id, observed_utc, lat, lon, alt_m, heading_deg, speed_mps
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.device.id,
                    pt_trip_id,
                    pt.observed_utc,
                    pt.lat,
                    pt.lon,
                    pt.alt_m,
                    pt.heading_deg,
                    pt.speed_mps,
                ),
            )
            if cur.rowcount > 0:
                track_accepted += 1

        for mask in payload.rfi_masks:
            existing_mask = conn.execute(
                """
                SELECT 1 FROM rfi_masks
                WHERE device_id = ? AND vehicle_name = ? AND calibrated_utc = ?
                LIMIT 1
                """,
                (payload.device.id, mask.vehicle_name, mask.calibrated_utc),
            ).fetchone()
            if existing_mask:
                continue
            conn.execute(
                """
                INSERT INTO rfi_masks (device_id, vehicle_name, calibrated_utc, bins_json)
                VALUES (?, ?, ?, ?)
                """,
                (
                    payload.device.id,
                    mask.vehicle_name,
                    mask.calibrated_utc,
                    json.dumps(mask.bins),
                ),
            )
            rfi_accepted += 1

    if accepted or tel_accepted or track_accepted or rfi_accepted:
        broker.publish(
            "sync_batch",
            {
                "device_id": payload.device.id,
                "accepted": accepted,
                "telemetry_accepted": tel_accepted,
                "track_points_accepted": track_accepted,
                "rfi_masks_accepted": rfi_accepted,
                "server_time_utc": now_utc,
            },
        )

    return {
        "accepted": accepted,
        "duplicates": duplicates,
        "telemetry_accepted": tel_accepted,
        "telemetry_duplicates": tel_duplicates,
        "track_points_accepted": track_accepted,
        "rfi_masks_accepted": rfi_accepted,
        "missing_audio_uuids": sorted(set(missing_audio_uuids)),
        "server_time_utc": now_utc,
    }


@router.post("/audio/{client_uuid}")
async def upload_audio(
    client_uuid: str,
    file: UploadFile = File(...),
    variant: str = Query(default="denoised", pattern="^(raw|denoised)$"),
    x_content_sha256: str | None = Header(default=None),
    _: None = Depends(require_sync_auth),
) -> dict[str, Any]:
    if not _SAFE_UUID_RE.match(client_uuid):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid client_uuid format")

    content = await file.read(_MAX_AUDIO_BYTES + 1)
    if len(content) > _MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Audio file exceeds 25 MB limit",
        )
    digest = hashlib.sha256(content).hexdigest()
    if x_content_sha256 and x_content_sha256.strip().lower() != digest.lower():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="SHA-256 checksum mismatch",
        )

    suffix = Path(file.filename or "clip.wav").suffix.lower()
    if suffix not in _ALLOWED_EXTS:
        suffix = ".opus"

    audio_dir = get_audio_dir().resolve()
    filename = f"{client_uuid}_{variant}{suffix}"
    dest = (audio_dir / filename).resolve()
    if dest.parent != audio_dir:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsafe filename path")

    path_col = "raw_audio_path" if variant == "raw" else "denoised_audio_path"
    sha_col = "raw_audio_sha256" if variant == "raw" else "denoised_audio_sha256"
    with get_conn() as conn:
        tx = conn.execute(
            f"SELECT id, {path_col} FROM transmissions WHERE client_uuid = ?",
            (client_uuid,),
        ).fetchone()
        if not tx:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Transmission not found; sync metadata batch first",
            )
        tx_id = tx["id"]
        old_rel = tx[path_col]

    import os
    import uuid as _uuid

    tmp_path = audio_dir / f".{filename}.{_uuid.uuid4().hex}.tmp"
    try:
        tmp_path.write_bytes(content)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    with get_conn() as conn:
        cur = conn.execute(
            f"UPDATE transmissions SET {path_col} = ?, {sha_col} = ?, updated_utc = ? WHERE id = ?",
            (filename, digest, format_utc(), tx_id),
        )
        if cur.rowcount == 0:
            dest.unlink(missing_ok=True)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Transmission not found; sync metadata batch first",
            )

    if old_rel and old_rel != filename:
        old_path = (audio_dir / old_rel).resolve()
        if old_path.parent == audio_dir:
            old_path.unlink(missing_ok=True)

    broker.publish(
        "audio_uploaded",
        {"client_uuid": client_uuid, "variant": variant, "tx_id": tx_id},
    )

    return {
        "client_uuid": client_uuid,
        "variant": variant,
        "sha256": digest,
        "bytes": len(content),
        "audio_url": f"/api/v1/transmissions/{tx_id}/audio?variant={variant}",
    }
