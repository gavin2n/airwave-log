from __future__ import annotations

import csv
import io
import json
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse

from airwave_server.auth import require_sync_auth
from airwave_server.db import get_presets_path

router = APIRouter(prefix="/api/v1/presets", tags=["presets"])


def _load_presets() -> list[dict[str, Any]]:
    path = get_presets_path()
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


@router.get("")
def list_presets(
    region: str | None = Query(default=None),
    mode: str | None = Query(default=None),
    band: str | None = Query(default=None),
) -> dict[str, Any]:
    presets = _load_presets()
    if region and region.upper() != "ALL":
        presets = [p for p in presets if region.upper() in [r.upper() for r in p.get("regions", [])]]
    if mode and mode.upper() != "ALL":
        presets = [p for p in presets if mode.upper() in [m.upper() for m in p.get("modes", [])]]
    if band and band.upper() != "ALL":
        presets = [p for p in presets if p.get("band", "").upper() == band.upper()]
    return {"total": len(presets), "items": presets}


@router.get("/chirp.csv")
def export_chirp_csv() -> StreamingResponse:
    presets = [p for p in _load_presets() if p.get("modulation") != "TELEMETRY"]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Location", "Name", "Frequency", "Duplex", "Offset", "Tone", "rToneFreq", "cToneFreq", "DtcsCode", "DtcsPolarity", "Mode", "TStep", "Skip", "Comment"])
    for idx, p in enumerate(presets, start=1):
        mode = "AM" if p["modulation"] == "AM" else "NFM"
        tone = "Tone" if p.get("ctcss_hz") else ""
        rtone = p["ctcss_hz"] if p.get("ctcss_hz") else 88.5
        writer.writerow([
            idx, p["label"], f"{p['freq_hz'] / 1_000_000.0:.6f}", "", "0.000000",
            tone, rtone, rtone, "023", "NN", mode, "12.50", "",
            f"{p['band']} | {','.join(p.get('regions', []))}",
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="airwave_uk_eu_nafrica_chirp.csv"'},
    )


MAX_CHIRP_BYTES = 2 * 1024 * 1024


@router.post("/chirp")
async def parse_chirp_csv(
    file: UploadFile = File(...),
    _: None = Depends(require_sync_auth),
) -> dict[str, Any]:
    data = await file.read(MAX_CHIRP_BYTES + 1)
    if len(data) > MAX_CHIRP_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="CHIRP CSV exceeds 2 MB limit",
        )
    raw = data.decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(raw))
    imported = []
    for row in reader:
        freq_str = (row.get("Frequency") or "").strip()
        if not freq_str:
            continue
        try:
            freq_hz = int(round(float(freq_str) * 1_000_000))
        except ValueError:
            continue
        mode = (row.get("Mode") or "NFM").strip().upper()
        if mode not in {"AM", "NFM", "WFM"}:
            mode = "NFM"
        imported.append({
            "label": (row.get("Name") or f"{freq_hz / 1_000_000.0:.3f} MHz").strip(),
            "freq_hz": freq_hz,
            "modulation": mode,
            "bandwidth_hz": 25000 if mode == "AM" else 12500,
            "comment": (row.get("Comment") or "").strip(),
        })
    return {"parsed": len(imported), "items": imported}
