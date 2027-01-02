from __future__ import annotations

import json
from collections import Counter
from typing import Any

from fastapi import APIRouter, HTTPException, status

from airwave_server.db import get_conn

router = APIRouter(prefix="/api/v1/trips", tags=["trips"])


@router.get("")
def list_trips() -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT tr.*,
                   (SELECT COUNT(*) FROM transmissions tx WHERE tx.trip_id = tr.id) AS transmission_count,
                   (SELECT COUNT(*) FROM transmissions tx WHERE tx.trip_id = tr.id AND tx.urgency = 'EMERGENCY') AS emergency_count,
                   (SELECT COUNT(*) FROM telemetry_points tp WHERE tp.trip_id = tr.id) AS telemetry_count
            FROM trips tr
            ORDER BY tr.started_utc DESC
            """
        ).fetchall()

        trips = []
        for r in rows:
            d = dict(r)
            pts = conn.execute(
                "SELECT observed_utc, lat, lon, alt_m, heading_deg, speed_mps FROM track_points WHERE trip_id = ? ORDER BY observed_utc ASC",
                (d["id"],),
            ).fetchall()
            d["track_points"] = [dict(p) for p in pts]
            trips.append(d)

    return {"items": trips}


@router.get("/{trip_id}/digest")
def trip_digest(trip_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        trip = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        if not trip:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trip not found")
        txs = conn.execute(
            "SELECT * FROM transmissions WHERE trip_id = ? ORDER BY started_utc ASC",
            (trip_id,),
        ).fetchall()
        tel_count = conn.execute(
            "SELECT source, COUNT(*) AS c FROM telemetry_points WHERE trip_id = ? GROUP BY source",
            (trip_id,),
        ).fetchall()
        rfi_count = conn.execute("SELECT COUNT(*) AS c FROM rfi_masks").fetchone()["c"]

    band_counts = Counter(r["band"] for r in txs)
    urgency_counts = Counter(r["urgency"] for r in txs)
    keyword_counts: Counter[str] = Counter()
    highlights = []
    for r in txs:
        kws = json.loads(r["keywords_json"] or "[]")
        for kw in kws:
            keyword_counts[kw] += 1
        if r["urgency"] in {"EMERGENCY", "WATCH"}:
            highlights.append({
                "id": r["id"],
                "started_utc": r["started_utc"],
                "freq_mhz": round(r["freq_hz"] / 1_000_000.0, 4),
                "channel_label": r["channel_label"],
                "urgency": r["urgency"],
                "transcript": r["transcript"],
            })

    summary_parts = [
        f"{len(txs)} logged voice transmissions across {len(band_counts)} bands."
    ]
    if urgency_counts["EMERGENCY"]:
        summary_parts.append(f"{urgency_counts['EMERGENCY']} emergency/distress alert(s) flagged.")
    if urgency_counts["WATCH"]:
        summary_parts.append(f"{urgency_counts['WATCH']} watch/advisory transmission(s) detected.")
    highlights.sort(key=lambda h: 0 if h["urgency"] == "EMERGENCY" else 1)
    if highlights:
        quote = highlights[0]["transcript"].strip()
        if len(quote) > 96:
            quote = quote[:96].rsplit(" ", 1)[0].rstrip(",.;:") + "…"
        summary_parts.append(f'Top event: "{quote}"')

    return {
        "trip": dict(trip),
        "total_transmissions": len(txs),
        "by_band": dict(band_counts),
        "by_urgency": dict(urgency_counts),
        "top_keywords": keyword_counts.most_common(10),
        "telemetry_by_source": {r["source"]: r["c"] for r in tel_count},
        "rfi_masks_stored": rfi_count,
        "summary": " ".join(summary_parts),
        "highlights": highlights,
    }
