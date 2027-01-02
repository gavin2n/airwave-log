from __future__ import annotations

import csv
import io
import json
import mimetypes
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from airwave_server.auth import require_sync_auth
from airwave_server.db import get_audio_dir, get_conn
from airwave_server.events import broker
from airwave_server.indexer import TranscriptionWorker, analyze_transmission, format_utc, parse_utc, sanitize_fts_query

router = APIRouter(prefix="/api/v1", tags=["transmissions"])
_worker = TranscriptionWorker()


def _csv_cell(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    cleaned = value.replace("\r", " ").replace("\n", " ")
    if cleaned and cleaned[0] in ("=", "+", "-", "@", "\t"):
        return "'" + cleaned
    return cleaned


class TransmissionPatch(BaseModel):
    starred: bool | None = None
    notes: str | None = None
    transcript: str | None = None


def _row_to_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["entities"] = json.loads(d.pop("entities_json", "{}") or "{}")
    d["keywords"] = json.loads(d.pop("keywords_json", "[]") or "[]")
    d["starred"] = bool(d.get("starred", 0))
    d["has_raw_audio"] = bool(d.get("raw_audio_path"))
    d["has_denoised_audio"] = bool(d.get("denoised_audio_path"))
    if d.get("denoised_audio_path"):
        d["audio_url"] = f"/api/v1/transmissions/{d['id']}/audio?variant=denoised"
    elif d.get("raw_audio_path"):
        d["audio_url"] = f"/api/v1/transmissions/{d['id']}/audio?variant=raw"
    else:
        d["audio_url"] = None
    return d


def _build_filter_sql(
    q: str | None = None,
    min_lat: float | None = None,
    max_lat: float | None = None,
    min_lon: float | None = None,
    max_lon: float | None = None,
    start_utc: str | None = None,
    end_utc: str | None = None,
    min_freq_hz: int | None = None,
    max_freq_hz: int | None = None,
    band: str | None = None,
    mode: str | None = None,
    urgency: str | None = None,
    trip_id: str | None = None,
    starred: bool | None = None,
) -> tuple[str, list[Any], bool]:
    clauses: list[str] = []
    params: list[Any] = []
    use_fts = False

    if q and q.strip():
        fts_q = sanitize_fts_query(q)
        if fts_q:
            use_fts = True
            clauses.append("transmissions_fts MATCH ?")
            params.append(fts_q)

    if min_lat is not None:
        clauses.append("t.lat >= ?")
        params.append(min_lat)
    if max_lat is not None:
        clauses.append("t.lat <= ?")
        params.append(max_lat)
    if min_lon is not None:
        clauses.append("t.lon >= ?")
        params.append(min_lon)
    if max_lon is not None:
        clauses.append("t.lon <= ?")
        params.append(max_lon)
    if start_utc:
        clauses.append("t.started_utc >= ?")
        params.append(start_utc)
    if end_utc:
        clauses.append("t.started_utc <= ?")
        params.append(end_utc)
    if min_freq_hz is not None:
        clauses.append("t.freq_hz >= ?")
        params.append(min_freq_hz)
    if max_freq_hz is not None:
        clauses.append("t.freq_hz <= ?")
        params.append(max_freq_hz)
    if band and band.upper() != "ALL":
        clauses.append("UPPER(t.band) = ?")
        params.append(band.upper())
    if mode and mode.upper() != "ALL":
        clauses.append("UPPER(t.mode) = ?")
        params.append(mode.upper())
    if urgency and urgency.upper() != "ALL":
        clauses.append("UPPER(t.urgency) = ?")
        params.append(urgency.upper())
    if trip_id and trip_id != "ALL":
        clauses.append("t.trip_id = ?")
        params.append(trip_id)
    if starred is True:
        clauses.append("t.starred = 1")

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return where_sql, params, use_fts


@router.get("/transmissions")
def list_transmissions(
    q: str | None = None,
    min_lat: float | None = None,
    max_lat: float | None = None,
    min_lon: float | None = None,
    max_lon: float | None = None,
    start_utc: str | None = None,
    end_utc: str | None = None,
    min_freq_hz: int | None = None,
    max_freq_hz: int | None = None,
    band: str | None = None,
    mode: str | None = None,
    urgency: str | None = None,
    trip_id: str | None = None,
    starred: bool | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    where_sql, params, use_fts = _build_filter_sql(
        q, min_lat, max_lat, min_lon, max_lon, start_utc, end_utc,
        min_freq_hz, max_freq_hz, band, mode, urgency, trip_id, starred,
    )
    from_sql = (
        "FROM transmissions t JOIN transmissions_fts ON transmissions_fts.rowid = t.id"
        if use_fts
        else "FROM transmissions t"
    )

    with get_conn() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS c {from_sql}{where_sql}", params).fetchone()["c"]
        rows = conn.execute(
            f"SELECT t.* {from_sql}{where_sql} ORDER BY t.started_utc DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [_row_to_dict(r) for r in rows],
    }


@router.get("/transmissions/timeline")
def transmission_timeline(
    q: str | None = None,
    min_lat: float | None = None,
    max_lat: float | None = None,
    min_lon: float | None = None,
    max_lon: float | None = None,
    band: str | None = None,
    mode: str | None = None,
    urgency: str | None = None,
    trip_id: str | None = None,
    buckets: int = Query(default=32, ge=6, le=120),
) -> dict[str, Any]:
    where_sql, params, use_fts = _build_filter_sql(
        q=q, min_lat=min_lat, max_lat=max_lat, min_lon=min_lon, max_lon=max_lon,
        band=band, mode=mode, urgency=urgency, trip_id=trip_id,
    )
    from_sql = (
        "FROM transmissions t JOIN transmissions_fts ON transmissions_fts.rowid = t.id"
        if use_fts
        else "FROM transmissions t"
    )
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT t.started_utc, t.urgency {from_sql}{where_sql} ORDER BY t.started_utc ASC",
            params,
        ).fetchall()

    if not rows:
        return {"min_utc": None, "max_utc": None, "buckets": []}

    parsed = [(parse_utc(r["started_utc"]), r["urgency"]) for r in rows]
    min_dt = parsed[0][0]
    max_dt = parsed[-1][0]
    span_s = max(60.0, (max_dt - min_dt).total_seconds())
    step_s = span_s / buckets

    out = []
    for i in range(buckets):
        b_start = min_dt + timedelta(seconds=i * step_s)
        b_end = min_dt + timedelta(seconds=(i + 1) * step_s)
        out.append({
            "index": i,
            "start_utc": format_utc(b_start),
            "end_utc": format_utc(b_end),
            "count": 0,
            "emergency": 0,
            "watch": 0,
        })

    for dt, urg in parsed:
        idx = min(buckets - 1, int((dt - min_dt).total_seconds() / step_s))
        out[idx]["count"] += 1
        if urg == "EMERGENCY":
            out[idx]["emergency"] += 1
        elif urg == "WATCH":
            out[idx]["watch"] += 1

    return {
        "min_utc": format_utc(min_dt),
        "max_utc": format_utc(max_dt),
        "buckets": out,
    }


@router.get("/transmissions/{tx_id}")
def get_transmission(tx_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM transmissions WHERE id = ?", (tx_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transmission not found")
        item = _row_to_dict(row)

        # Correlate nearby telemetry within +/- 5 minutes.
        dt = parse_utc(item["started_utc"])
        t_min = format_utc(dt - timedelta(minutes=5))
        t_max = format_utc(dt + timedelta(minutes=5))
        tel_rows = conn.execute(
            """
            SELECT * FROM telemetry_points
            WHERE observed_utc BETWEEN ? AND ?
            ORDER BY observed_utc ASC
            LIMIT 25
            """,
            (t_min, t_max),
        ).fetchall()
        correlated = []
        for tr in tel_rows:
            td = dict(tr)
            td["metadata"] = json.loads(td.pop("metadata_json", "{}") or "{}")
            correlated.append(td)
        item["correlated_telemetry"] = correlated

        thread_rows = conn.execute(
            "SELECT * FROM transmissions WHERE thread_id = ? ORDER BY started_utc ASC",
            (item["thread_id"],),
        ).fetchall()
        item["thread"] = [_row_to_dict(r) for r in thread_rows]
    return item


@router.patch("/transmissions/{tx_id}")
def patch_transmission(
    tx_id: int,
    body: TransmissionPatch,
    _: None = Depends(require_sync_auth),
) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM transmissions WHERE id = ?", (tx_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transmission not found")

        starred = int(body.starred) if body.starred is not None else row["starred"]
        notes = body.notes if body.notes is not None else row["notes"]
        transcript = body.transcript if body.transcript is not None else row["transcript"]
        transcript_source = "manual" if body.transcript is not None else row["transcript_source"]
        analysis = analyze_transmission(transcript, band=row["band"], freq_hz=row["freq_hz"])

        conn.execute(
            """
            UPDATE transmissions
            SET starred = ?, notes = ?, transcript = ?, transcript_source = ?,
                urgency = ?, entities_json = ?, keywords_json = ?, updated_utc = ?
            WHERE id = ?
            """,
            (
                starred, notes, transcript, transcript_source,
                analysis.urgency, json.dumps(analysis.entities), json.dumps(analysis.keywords),
                format_utc(), tx_id,
            ),
        )
        updated = conn.execute("SELECT * FROM transmissions WHERE id = ?", (tx_id,)).fetchone()
    return _row_to_dict(updated)


@router.get("/transmissions/{tx_id}/audio")
def stream_audio(tx_id: int, variant: str = Query(default="denoised", pattern="^(raw|denoised)$")) -> FileResponse:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT raw_audio_path, denoised_audio_path FROM transmissions WHERE id = ?",
            (tx_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transmission not found")

    rel = row["raw_audio_path"] if variant == "raw" else row["denoised_audio_path"]
    if not rel:
        # Fallback to whichever variant exists
        rel = row["denoised_audio_path"] or row["raw_audio_path"]
    if not rel:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No audio clip stored")

    audio_dir = get_audio_dir().resolve()
    full_path = (audio_dir / rel).resolve()
    if full_path.parent != audio_dir or not full_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audio file missing on disk")

    mime, _ = mimetypes.guess_type(str(full_path))
    if full_path.suffix.lower() == ".opus":
        mime = "audio/ogg"
    return FileResponse(path=str(full_path), media_type=mime or "application/octet-stream", filename=rel)


@router.post("/transmissions/{tx_id}/retranscribe")
def retranscribe_transmission(
    tx_id: int,
    _: None = Depends(require_sync_auth),
) -> dict[str, Any]:
    if not _worker.enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Server re-transcription disabled. Set AIRWAVE_WHISPER_URL to a faster-whisper endpoint.",
        )

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM transmissions WHERE id = ?", (tx_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transmission not found")
        rel = row["denoised_audio_path"] or row["raw_audio_path"]
        language = row["language"] or "en"
        band = row["band"]
        freq_hz = row["freq_hz"]

    if not rel:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No audio clip stored for this transmission")

    audio_dir = get_audio_dir().resolve()
    full_path = (audio_dir / rel).resolve()
    if full_path.parent != audio_dir or not full_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audio file missing on disk")

    try:
        result = _worker.retranscribe(full_path, language=language)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Whisper endpoint error: {exc}") from exc

    if not result:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Whisper endpoint returned empty transcript")

    analysis = analyze_transmission(result["text"], band=band, freq_hz=freq_hz)
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE transmissions
            SET transcript = ?, transcript_source = 'server_whisper', language = ?,
                urgency = ?, entities_json = ?, keywords_json = ?, updated_utc = ?
            WHERE id = ?
            """,
            (
                result["text"], result["language"],
                analysis.urgency, json.dumps(analysis.entities), json.dumps(analysis.keywords),
                format_utc(), tx_id,
            ),
        )
        updated = conn.execute("SELECT * FROM transmissions WHERE id = ?", (tx_id,)).fetchone()
        if not updated:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transmission not found")

    broker.publish("transmission_updated", {"tx_id": tx_id})
    return _row_to_dict(updated)


@router.get("/transmissions/{tx_id}/rssi-trend")
def rssi_trend(tx_id: int, freq_tolerance_hz: int = Query(default=5000, ge=100, le=100000)) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT freq_hz, channel_label FROM transmissions WHERE id = ?", (tx_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transmission not found")
        freq_hz = int(row["freq_hz"])
        pts = conn.execute(
            """
            SELECT id, started_utc, rssi_db, snr_db, lat, lon
            FROM transmissions
            WHERE freq_hz BETWEEN ? AND ? AND rssi_db IS NOT NULL
            ORDER BY started_utc ASC
            LIMIT 40
            """,
            (freq_hz - freq_tolerance_hz, freq_hz + freq_tolerance_hz),
        ).fetchall()
    return {
        "freq_hz": freq_hz,
        "channel_label": row["channel_label"],
        "points": [dict(p) for p in pts],
    }


@router.delete("/transmissions/{tx_id}")
def delete_transmission(
    tx_id: int,
    _: None = Depends(require_sync_auth),
) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT raw_audio_path, denoised_audio_path FROM transmissions WHERE id = ?",
            (tx_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transmission not found")
        raw_rel = row["raw_audio_path"]
        den_rel = row["denoised_audio_path"]
        conn.execute("DELETE FROM transmissions WHERE id = ?", (tx_id,))

    audio_dir = get_audio_dir().resolve()
    removed_files: list[str] = []
    for rel in (raw_rel, den_rel):
        if not rel:
            continue
        target = (audio_dir / rel).resolve()
        if target.parent == audio_dir and target.is_file():
            target.unlink()
            removed_files.append(rel)

    broker.publish("transmission_deleted", {"tx_id": tx_id})
    return {"deleted_id": tx_id, "removed_audio_files": removed_files}


def _fetch_export_rows(
    q: str | None,
    min_lat: float | None,
    max_lat: float | None,
    min_lon: float | None,
    max_lon: float | None,
    start_utc: str | None,
    end_utc: str | None,
    band: str | None,
    mode: str | None,
    urgency: str | None,
    trip_id: str | None,
    starred: bool | None = None,
) -> list[dict[str, Any]]:
    where_sql, params, use_fts = _build_filter_sql(
        q=q, min_lat=min_lat, max_lat=max_lat, min_lon=min_lon, max_lon=max_lon,
        start_utc=start_utc, end_utc=end_utc, band=band, mode=mode, urgency=urgency, trip_id=trip_id, starred=starred,
    )
    from_sql = (
        "FROM transmissions t JOIN transmissions_fts ON transmissions_fts.rowid = t.id"
        if use_fts
        else "FROM transmissions t"
    )
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT t.* {from_sql}{where_sql} ORDER BY t.started_utc ASC LIMIT 5000",
            params,
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _escape_xml(value: str) -> str:
    return escape(_XML_CTRL_RE.sub("", value or ""))


@router.get("/export/geojson")
def export_geojson(
    q: str | None = None,
    min_lat: float | None = None,
    max_lat: float | None = None,
    min_lon: float | None = None,
    max_lon: float | None = None,
    start_utc: str | None = None,
    end_utc: str | None = None,
    band: str | None = None,
    mode: str | None = None,
    urgency: str | None = None,
    trip_id: str | None = None,
    starred: bool | None = None,
) -> Response:
    items = _fetch_export_rows(q, min_lat, max_lat, min_lon, max_lon, start_utc, end_utc, band, mode, urgency, trip_id, starred)
    features = []
    for it in items:
        if it["lat"] is None or it["lon"] is None:
            continue
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [it["lon"], it["lat"], it["alt_m"] or 0.0]},
            "properties": {
                "id": it["id"],
                "client_uuid": it["client_uuid"],
                "started_utc": it["started_utc"],
                "freq_mhz": round(it["freq_hz"] / 1_000_000.0, 5),
                "modulation": it["modulation"],
                "channel_label": it["channel_label"],
                "band": it["band"],
                "mode": it["mode"],
                "rssi_db": it["rssi_db"],
                "snr_db": it["snr_db"],
                "urgency": it["urgency"],
                "transcript": it["transcript"],
                "keywords": it["keywords"],
                "entities": it["entities"],
            },
        })
    payload = json.dumps({"type": "FeatureCollection", "features": features}, indent=2)
    return Response(
        content=payload,
        media_type="application/geo+json",
        headers={"Content-Disposition": 'attachment; filename="airwave_log.geojson"'},
    )


@router.get("/export/gpx")
def export_gpx(
    q: str | None = None,
    min_lat: float | None = None,
    max_lat: float | None = None,
    min_lon: float | None = None,
    max_lon: float | None = None,
    start_utc: str | None = None,
    end_utc: str | None = None,
    band: str | None = None,
    mode: str | None = None,
    urgency: str | None = None,
    trip_id: str | None = None,
    starred: bool | None = None,
) -> Response:
    items = _fetch_export_rows(q, min_lat, max_lat, min_lon, max_lon, start_utc, end_utc, band, mode, urgency, trip_id, starred)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="Airwave Log" xmlns="http://www.topografix.com/GPX/1/1">',
    ]
    for it in items:
        if it["lat"] is None or it["lon"] is None:
            continue
        freq_mhz = it["freq_hz"] / 1_000_000.0
        name = _escape_xml(f"{freq_mhz:.3f} MHz {it['channel_label']}")
        desc = _escape_xml(f"[{it['urgency']}] {it['transcript']}")
        ele = f"<ele>{it['alt_m']:.1f}</ele>" if it["alt_m"] is not None else ""
        lines.append(
            f'  <wpt lat="{it["lat"]:.6f}" lon="{it["lon"]:.6f}">{ele}'
            f"<time>{_escape_xml(it['started_utc'])}</time><name>{name}</name><desc>{desc}</desc></wpt>"
        )
    lines.append("</gpx>")
    return Response(
        content="\n".join(lines),
        media_type="application/gpx+xml",
        headers={"Content-Disposition": 'attachment; filename="airwave_log.gpx"'},
    )


@router.get("/export/csv")
def export_csv(
    q: str | None = None,
    min_lat: float | None = None,
    max_lat: float | None = None,
    min_lon: float | None = None,
    max_lon: float | None = None,
    start_utc: str | None = None,
    end_utc: str | None = None,
    band: str | None = None,
    mode: str | None = None,
    urgency: str | None = None,
    trip_id: str | None = None,
    starred: bool | None = None,
) -> StreamingResponse:
    items = _fetch_export_rows(q, min_lat, max_lat, min_lon, max_lon, start_utc, end_utc, band, mode, urgency, trip_id, starred)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "id", "started_utc", "freq_hz", "modulation", "channel_label", "band", "mode",
        "rssi_db", "snr_db", "lat", "lon", "alt_m", "urgency", "keywords", "transcript",
    ])
    for it in items:
        writer.writerow([
            it["id"], _csv_cell(it["started_utc"]), it["freq_hz"], _csv_cell(it["modulation"]),
            _csv_cell(it["channel_label"]), _csv_cell(it["band"]), _csv_cell(it["mode"]),
            it["rssi_db"], it["snr_db"], it["lat"], it["lon"], it["alt_m"],
            _csv_cell(it["urgency"]), _csv_cell(";".join(it["keywords"])), _csv_cell(it["transcript"]),
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="airwave_log.csv"'},
    )


def _map_cot_type(label_or_source: str, urgency: str = "NORMAL") -> str:
    if urgency.upper() == "EMERGENCY":
        return "b-a-o-tbl"
    key = (label_or_source or "").upper()
    if key in ("ADSB", "ADS-B", "ACARS", "VDL2"):
        return "a-n-A-C-F"
    if key == "AIS":
        return "a-n-S"
    if key == "APRS":
        return "a-n-G-U-C"
    if key == "TPMS":
        return "b-m-p-s-m"
    if key in ("CLOSE_CALL", "CLOSECALL"):
        return "b-m-p-s-p-loc"
    return "b-m-p-s-p-loc"


def _build_cot_event(
    uid: str,
    cot_type: str,
    observed_utc: str,
    stale_seconds: int,
    lat: float,
    lon: float,
    alt_m: float | None,
    heading_deg: float | None,
    speed_mps: float | None,
    callsign: str,
    remarks: str,
) -> str:
    start = parse_utc(observed_utc)
    clamped_stale = max(30, min(86400, stale_seconds))
    stale = start + timedelta(seconds=clamped_stale)
    time_str = format_utc(start)
    stale_str = format_utc(stale)
    hae = alt_m if alt_m is not None else 0.0
    track = ""
    if heading_deg is not None or speed_mps is not None:
        course = heading_deg if heading_deg is not None else 0.0
        speed = speed_mps if speed_mps is not None else 0.0
        track = f'<track course="{course:.1f}" speed="{speed:.1f}"/>'
    short_remarks = (remarks or "").strip()
    if len(short_remarks) > 200:
        short_remarks = short_remarks[:197] + "..."
    return (
        f'<event version="2.0" uid="{_escape_xml(uid)}" type="{_escape_xml(cot_type)}" '
        f'time="{time_str}" start="{time_str}" stale="{stale_str}" how="m-g">'
        f'<point lat="{lat:.6f}" lon="{lon:.6f}" hae="{hae:.1f}" ce="9999999.0" le="9999999.0"/>'
        f'<detail><contact callsign="{_escape_xml(callsign)}"/>{track}'
        f"<remarks>{_escape_xml(short_remarks)}</remarks></detail></event>"
    )


@router.get("/export/cot")
def export_cot(
    trip_id: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    stale_seconds: int = Query(default=300, ge=30, le=86400),
) -> Response:
    events: list[str] = []
    with get_conn() as conn:
        if trip_id and trip_id != "ALL":
            tx_rows = conn.execute(
                "SELECT * FROM transmissions WHERE trip_id = ? ORDER BY started_utc DESC LIMIT ?",
                (trip_id, limit),
            ).fetchall()
            tel_rows = conn.execute(
                "SELECT * FROM telemetry_points WHERE trip_id = ? ORDER BY observed_utc DESC LIMIT ?",
                (trip_id, limit),
            ).fetchall()
        else:
            tx_rows = conn.execute(
                "SELECT * FROM transmissions ORDER BY started_utc DESC LIMIT ?",
                (limit,),
            ).fetchall()
            tel_rows = conn.execute(
                "SELECT * FROM telemetry_points ORDER BY observed_utc DESC LIMIT ?",
                (limit,),
            ).fetchall()

    for r in tx_rows:
        if r["lat"] is None or r["lon"] is None:
            continue
        freq_mhz = r["freq_hz"] / 1_000_000.0
        callsign = f"{freq_mhz:.3f} {r['band']}"
        remarks = f"[Airwave {r['urgency']}] {freq_mhz:.3f} MHz {r['modulation']}"
        if r["transcript"]:
            remarks += f" | {r['transcript']}"
        events.append(
            _build_cot_event(
                uid=f"airwave-tx-{r['client_uuid']}",
                cot_type=_map_cot_type(r["mode"], r["urgency"]),
                observed_utc=r["started_utc"],
                stale_seconds=stale_seconds,
                lat=float(r["lat"]),
                lon=float(r["lon"]),
                alt_m=float(r["alt_m"]) if r["alt_m"] is not None else 0.0,
                heading_deg=float(r["heading_deg"]) if r["heading_deg"] is not None else None,
                speed_mps=float(r["speed_mps"]) if r["speed_mps"] is not None else None,
                callsign=callsign,
                remarks=remarks,
            )
        )

    tel_stale = min(stale_seconds, 180)
    for tr in tel_rows:
        if tr["lat"] is None or tr["lon"] is None:
            continue
        source = tr["source"] or "OTHER"
        callsign = tr["callsign_or_name"] or tr["target_id"]
        remarks = f"[Airwave {source}] {tr['target_id']}"
        events.append(
            _build_cot_event(
                uid=f"airwave-tel-{tr['client_uuid']}",
                cot_type=_map_cot_type(source),
                observed_utc=tr["observed_utc"],
                stale_seconds=tel_stale,
                lat=float(tr["lat"]),
                lon=float(tr["lon"]),
                alt_m=float(tr["alt_m"]) if tr["alt_m"] is not None else 0.0,
                heading_deg=float(tr["heading_deg"]) if tr["heading_deg"] is not None else None,
                speed_mps=float(tr["speed_mps"]) if tr["speed_mps"] is not None else None,
                callsign=callsign,
                remarks=remarks,
            )
        )

    xml_lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<events>"]
    xml_lines.extend(f"  {ev}" for ev in events)
    xml_lines.append("</events>")
    return Response(content="\n".join(xml_lines), media_type="application/xml")

