from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from airwave_server.db import get_conn, init_db
from airwave_server.events import broker
from airwave_server.routes import presets, sync, telemetry, transmissions, trips
from airwave_server.seed import seed_demo_data

WEB_DIR = Path(__file__).resolve().parents[1] / "web"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    broker.bind_loop(asyncio.get_running_loop())
    init_db()
    if os.environ.get("AIRWAVE_SEED_DEMO", "0").strip() in {"1", "true", "TRUE", "yes"}:
        seed_demo_data()
    yield


app = FastAPI(
    title="Airwave Log Hub",
    description="Self-hosted spatiotemporal RF archive & sync API for dual RTL-SDR Android hardware clients.",
    version="0.2.0",
    lifespan=lifespan,
)

app.include_router(sync.router)
app.include_router(transmissions.router)
app.include_router(telemetry.router)
app.include_router(trips.router)
app.include_router(presets.router)


@app.get("/api/v1/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "airwave-log"}


@app.get("/api/v1/devices")
def list_devices() -> dict:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT d.*,
                   (SELECT COUNT(*) FROM transmissions tx WHERE tx.device_id = d.id) AS transmission_count
            FROM devices d
            ORDER BY COALESCE(d.last_sync_utc, d.created_utc) DESC
            """
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.get("/api/v1/rfi-masks")
def list_rfi_masks() -> dict:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM rfi_masks ORDER BY calibrated_utc DESC LIMIT 50"
        ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["bins"] = json.loads(d.pop("bins_json", "[]") or "[]")
        items.append(d)
    return {"items": items}


@app.get("/api/v1/stats/bands")
def stats_bands() -> dict:
    with get_conn() as conn:
        by_band = conn.execute(
            """
            SELECT band,
                   COUNT(*) AS count,
                   SUM(CASE WHEN urgency = 'EMERGENCY' THEN 1 ELSE 0 END) AS emergency,
                   SUM(CASE WHEN urgency = 'WATCH' THEN 1 ELSE 0 END) AS watch,
                   ROUND(AVG(rssi_db), 1) AS avg_rssi_db
            FROM transmissions
            GROUP BY band
            ORDER BY count DESC
            """
        ).fetchall()
        top_freqs = conn.execute(
            """
            SELECT freq_hz, channel_label, band, COUNT(*) AS count
            FROM transmissions
            GROUP BY freq_hz
            ORDER BY count DESC, freq_hz ASC
            LIMIT 10
            """
        ).fetchall()
    return {
        "by_band": [dict(r) for r in by_band],
        "top_frequencies": [dict(r) for r in top_freqs],
    }


@app.get("/api/v1/events")
async def sse_events(request: Request) -> StreamingResponse:
    q = broker.subscribe()

    async def stream() -> AsyncIterator[str]:
        try:
            yield 'event: connected\ndata: {"status":"ok"}\n\n'
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield msg
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            broker.unsubscribe(q)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    from fastapi import Response
    return Response(status_code=204)


if WEB_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(str(WEB_DIR / "index.html"))
