from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


EMERGENCY_KEYWORDS = (
    "MAYDAY",
    "PAN-PAN",
    "PAN PAN",
    "MEDEVAC",
    "MAN OVERBOARD",
    "FLASH FLOOD",
    "ROLLOVER",
    "EMERGENCY",
    "FIRE",
    "SINKING",
    "DISTRESS",
)

WATCH_KEYWORDS = (
    "SECURITE",
    "GALE WARNING",
    "SMALL CRAFT WARNING",
    "ROAD CLOSED",
    "CONVOY",
    "BOGGED",
    "RECOVERY",
    "ACCIDENT",
    "BREAKDOWN",
    "WIND SHEAR",
    "SOFT SAND",
    "CLOSE CALL",
    "UNKNOWN SIGNAL",
)

CALLSIGN_RE = re.compile(
    r"\b(?:BAW\d{1,4}|RYR\d{1,4}|EZY\d{1,4}|RAM\d{1,4}|AFR\d{1,4}|KLM\d{1,4}|DLH\d{1,4}|IBE\d{1,4}|VIR\d{1,4}|SHT\d{1,4}|G-[A-Z]{4}|F-[A-Z]{4}|EC-[A-Z]{3}|CN-[A-Z]{3}|CN8[A-Z0-9-]{1,4}|M0[A-Z0-9]{2,4}|G0[A-Z0-9]{2,4}|EA7[A-Z0-9]{2,4})\b"
)
VESSEL_RE = re.compile(r"\b(?:MV|SV|FV|MS)\s+[A-Z][A-Za-z0-9]+(?:\s+[A-Z][A-Za-z0-9]+)?")
MMSI_RE = re.compile(r"\bMMSI\s*(\d{9})\b", re.IGNORECASE)
FREQ_RE = re.compile(r"\b(\d{2,4}\.\d{1,4})\s*(?:MHz|kHz)?\b", re.IGNORECASE)
ROAD_RE = re.compile(r"\b(?:M\d{1,2}|A\d{1,3}|N\d{1,2}|R\d{3})\b")
COORD_RE = re.compile(r"\b(-?\d{1,2}\.\d{2,6})[,\s]+(-?\d{1,3}\.\d{2,6})\b")


@dataclass
class AnalysisResult:
    urgency: str
    keywords: list[str]
    entities: dict[str, list[str]]


def analyze_transmission(transcript: str, band: str = "", freq_hz: int = 0) -> AnalysisResult:
    text = transcript or ""
    upper = text.upper()

    matched_emerg = [kw for kw in EMERGENCY_KEYWORDS if kw in upper]
    matched_watch = [kw for kw in WATCH_KEYWORDS if kw in upper]
    keywords = sorted(set(matched_emerg + matched_watch))

    if matched_emerg:
        urgency = "EMERGENCY"
    elif matched_watch:
        urgency = "WATCH"
    else:
        urgency = "NORMAL"

    callsigns = sorted({m.group(0).strip() for m in CALLSIGN_RE.finditer(upper) if m.group(0) != "N"})
    vessels = sorted({m.group(0).strip() for m in VESSEL_RE.finditer(text)})
    mmsis = sorted({m.group(1) for m in MMSI_RE.finditer(text)})
    roads = sorted({m.group(0).strip() for m in ROAD_RE.finditer(upper) if m.group(0) not in {"A10", "N10"} or band in {"CB27", "PMR446", "CITY", "OTHER"} or len(m.group(0)) >= 2})
    # Keep roads focused and exclude plain "M1" false matches unless realistic
    roads = [r for r in roads if not re.fullmatch(r"N\d", r) or r in {"N9", "N10", "N12"}]
    coords = sorted({f"{m.group(1)},{m.group(2)}" for m in COORD_RE.finditer(text)})
    freqs = sorted({m.group(1) for m in FREQ_RE.finditer(text)})

    entities: dict[str, list[str]] = {}
    if callsigns:
        entities["callsigns"] = callsigns
    if vessels:
        entities["vessels"] = vessels
    if mmsis:
        entities["mmsi"] = mmsis
    if roads:
        entities["roads"] = roads
    if coords:
        entities["coordinates"] = coords
    if freqs:
        entities["frequencies"] = freqs

    return AnalysisResult(urgency=urgency, keywords=keywords, entities=entities)


def parse_utc(iso_str: str) -> datetime:
    cleaned = iso_str.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_utc(dt: datetime | None = None) -> str:
    if dt is None:
        dt = datetime.now(timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def assign_thread_id(
    conn: sqlite3.Connection,
    freq_hz: int,
    started_utc: str,
    window_seconds: int = 90,
    freq_tolerance_hz: int = 5000,
) -> str:
    """Group back-and-forth calls on the same frequency (+/-5 kHz) within 90 seconds."""
    target_dt = parse_utc(started_utc)
    rows = conn.execute(
        """
        SELECT thread_id, started_utc, ended_utc
        FROM transmissions
        WHERE freq_hz BETWEEN ? AND ?
        ORDER BY started_utc DESC
        LIMIT 25
        """,
        (freq_hz - freq_tolerance_hz, freq_hz + freq_tolerance_hz),
    ).fetchall()

    for row in rows:
        try:
            other_dt = parse_utc(row["ended_utc"] or row["started_utc"])
        except ValueError:
            continue
        if abs((target_dt - other_dt).total_seconds()) <= window_seconds:
            return str(row["thread_id"])

    digest = hashlib.sha1(f"{freq_hz}:{started_utc}".encode("utf-8")).hexdigest()[:12]
    return f"thr-{digest}"


def sanitize_fts_query(raw_query: str) -> str:
    """Safely convert user text into an SQLite FTS5 query."""
    tokens = re.findall(r"[A-Za-z0-9_-]+", raw_query.strip())
    if not tokens:
        return ""
    return " ".join(f'"{tok}"*' for tok in tokens)


class TranscriptionWorker:
    """Pluggable heavy server-side re-transcription interface.

    By default returns None (keeps device_whisper transcript). When
    AIRWAVE_WHISPER_URL is set, deployments can hook up a local faster-whisper
    sidecar or CLI tool.
    """

    def __init__(self) -> None:
        self.whisper_url = os.environ.get("AIRWAVE_WHISPER_URL", "").strip()

    @property
    def enabled(self) -> bool:
        return bool(self.whisper_url)

    def retranscribe(self, audio_path: Path, language: str = "en") -> dict[str, Any] | None:
        """POST audio to an OpenAI / faster-whisper-server compatible endpoint."""
        if not self.whisper_url or not audio_path.is_file():
            return None

        import json
        import urllib.request
        import uuid

        boundary = f"----AirwaveWhisper{uuid.uuid4().hex}"
        audio_bytes = audio_path.read_bytes()
        parts: list[bytes] = []

        def add_field(name: str, value: str) -> None:
            parts.append(
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n".encode("utf-8")
            )

        add_field("language", language or "en")
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{audio_path.name}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n".encode("utf-8")
            + audio_bytes
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)

        req = urllib.request.Request(
            self.whisper_url,
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        text = str(payload.get("text") or "").strip()
        if not text:
            return None
        return {"text": text, "language": str(payload.get("language") or language or "en")}
