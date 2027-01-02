from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Query

from airwave_server.db import get_conn

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"])


@router.get("")
def list_telemetry(
    start_utc: str | None = None,
    end_utc: str | None = None,
    min_lat: float | None = None,
    max_lat: float | None = None,
    min_lon: float | None = None,
    max_lon: float | None = None,
    source: str | None = None,
    trip_id: str | None = None,
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []

    if start_utc:
        clauses.append("observed_utc >= ?")
        params.append(start_utc)
    if end_utc:
        clauses.append("observed_utc <= ?")
        params.append(end_utc)
    if min_lat is not None:
        clauses.append("lat >= ?")
        params.append(min_lat)
    if max_lat is not None:
        clauses.append("lat <= ?")
        params.append(max_lat)
    if min_lon is not None:
        clauses.append("lon >= ?")
        params.append(min_lon)
    if max_lon is not None:
        clauses.append("lon <= ?")
        params.append(max_lon)
    if source and source.upper() != "ALL":
        clauses.append("UPPER(source) = ?")
        params.append(source.upper())
    if trip_id and trip_id != "ALL":
        clauses.append("trip_id = ?")
        params.append(trip_id)

    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM telemetry_points{where_sql} ORDER BY observed_utc DESC LIMIT ?",
            [*params, limit],
        ).fetchall()

    items = []
    for r in rows:
        d = dict(r)
        d["metadata"] = json.loads(d.pop("metadata_json", "{}") or "{}")
        items.append(d)

    return {"total": len(items), "items": items}
