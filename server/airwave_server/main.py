from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from airwave_server.db import init_db
from airwave_server.routes import presets, sync, telemetry, transmissions, trips
from airwave_server.seed import seed_demo_data

WEB_DIR = Path(__file__).resolve().parents[1] / "web"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    if os.environ.get("AIRWAVE_SEED_DEMO", "0").strip() in {"1", "true", "TRUE", "yes"}:
        seed_demo_data()
    yield


app = FastAPI(
    title="Airwave Log Hub",
    description="Self-hosted spatiotemporal RF archive & sync API for dual RTL-SDR Android hardware clients.",
    version="0.1.0",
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


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    from fastapi import Response
    return Response(status_code=204)


if WEB_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(str(WEB_DIR / "index.html"))
