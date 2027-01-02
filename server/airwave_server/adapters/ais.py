"""Marine AIS decoder adapters: optional `pyais` (MIT) shim + built-in NMEA fallback."""
from __future__ import annotations

import importlib.util
from typing import Any

from airwave_server.adapters.base import AisDecoderPort, DecodedAisMessage


def _sixbit_to_int(ch: str) -> int:
    code = ord(ch) - 48
    if code > 40:
        code -= 8
    return code & 0x3F


def _bits_from_payload(payload: str, fill_bits: int = 0) -> list[int]:
    bits: list[int] = []
    for ch in payload:
        val = _sixbit_to_int(ch)
        for shift in (5, 4, 3, 2, 1, 0):
            bits.append((val >> shift) & 1)
    if fill_bits > 0 and fill_bits < len(bits):
        bits = bits[:-fill_bits]
    return bits


def _u(bits: list[int], start: int, length: int) -> int:
    val = 0
    for b in bits[start : start + length]:
        val = (val << 1) | b
    return val


def _s(bits: list[int], start: int, length: int) -> int:
    val = _u(bits, start, length)
    sign_bit = 1 << (length - 1)
    return val - (1 << length) if (val & sign_bit) else val


class BuiltinAisFallbackAdapter:
    """Zero-dependency fallback decoder for !AIVDM Class A (1/2/3) & Class B (18) positions."""

    backend_name = "builtin"

    def decode_nmea(self, *sentences: str) -> DecodedAisMessage | None:
        if not sentences:
            return None
        payload_parts: list[str] = []
        fill_bits = 0
        for raw in sentences:
            line = raw.strip().split("*", 1)[0]
            parts = line.split(",")
            if len(parts) < 7 or not parts[0].endswith(("AIVDM", "AIVDO")):
                continue
            payload_parts.append(parts[5])
            try:
                fill_bits = int(parts[6] or 0)
            except ValueError:
                fill_bits = 0
        if not payload_parts:
            return None

        bits = _bits_from_payload("".join(payload_parts), fill_bits)
        if len(bits) < 168:
            return None
        msg_type = _u(bits, 0, 6)
        mmsi = f"{_u(bits, 8, 30):09d}"

        if msg_type in (1, 2, 3):
            nav_status = _u(bits, 38, 4)
            sog = _u(bits, 50, 10) / 10.0
            lon_raw = _s(bits, 61, 28)
            lat_raw = _s(bits, 89, 27)
            cog = _u(bits, 116, 12) / 10.0
            hdg_raw = _u(bits, 128, 9)
            lat = None if lat_raw == 0x3412140 else lat_raw / 600000.0
            lon = None if lon_raw == 0x6791AC0 else lon_raw / 600000.0
            hdg = None if hdg_raw == 511 else float(hdg_raw)
            return DecodedAisMessage(
                mmsi=mmsi,
                msg_type=msg_type,
                lat=round(lat, 6) if lat is not None else None,
                lon=round(lon, 6) if lon is not None else None,
                sog_knots=None if sog >= 102.3 else sog,
                cog_deg=None if cog >= 360.0 else cog,
                heading_deg=hdg,
                nav_status=nav_status,
                backend=self.backend_name,
            )

        if msg_type == 18:
            sog = _u(bits, 46, 10) / 10.0
            lon_raw = _s(bits, 57, 28)
            lat_raw = _s(bits, 85, 27)
            cog = _u(bits, 112, 12) / 10.0
            hdg_raw = _u(bits, 124, 9)
            lat = None if lat_raw == 0x3412140 else lat_raw / 600000.0
            lon = None if lon_raw == 0x6791AC0 else lon_raw / 600000.0
            hdg = None if hdg_raw == 511 else float(hdg_raw)
            return DecodedAisMessage(
                mmsi=mmsi,
                msg_type=msg_type,
                lat=round(lat, 6) if lat is not None else None,
                lon=round(lon, 6) if lon is not None else None,
                sog_knots=None if sog >= 102.3 else sog,
                cog_deg=None if cog >= 360.0 else cog,
                heading_deg=hdg,
                backend=self.backend_name,
            )

        return None


class PyAisAdapter:
    """Shim wrapper around `pyais` (MIT) decoding full AIS types 1-27."""

    backend_name = "pyais"

    def __init__(self, decode_fn: Any | None = None) -> None:
        if decode_fn is None:
            import pyais  # type: ignore[import-not-found]
            decode_fn = pyais.decode
        self._decode_fn = decode_fn

    @classmethod
    def is_available(cls) -> bool:
        return importlib.util.find_spec("pyais") is not None

    def decode_nmea(self, *sentences: str) -> DecodedAisMessage | None:
        if not sentences:
            return None
        msg = self._decode_fn(*sentences)
        if msg is None:
            return None
        data = msg.asdict() if hasattr(msg, "asdict") else dict(msg)
        mmsi_val = data.get("mmsi")
        if mmsi_val is None:
            return None
        nav_status = data.get("status")
        if hasattr(nav_status, "value"):
            nav_status = nav_status.value
        heading = data.get("heading")
        if heading == 511:
            heading = None
        return DecodedAisMessage(
            mmsi=f"{int(mmsi_val):09d}",
            msg_type=int(data.get("msg_type", 0)),
            lat=float(data["lat"]) if data.get("lat") is not None else None,
            lon=float(data["lon"]) if data.get("lon") is not None else None,
            sog_knots=float(data["speed"]) if data.get("speed") is not None else None,
            cog_deg=float(data["course"]) if data.get("course") is not None else None,
            heading_deg=float(heading) if heading is not None else None,
            nav_status=int(nav_status) if isinstance(nav_status, int) else None,
            vessel_name=str(data.get("shipname") or data.get("name") or "").strip(),
            callsign=str(data.get("callsign") or "").strip(),
            destination=str(data.get("destination") or "").strip(),
            backend=self.backend_name,
            raw_metadata={
                k: v
                for k, v in data.items()
                if k in {"ship_type", "imo", "draught", "eta_month", "eta_day"} and v is not None
            },
        )


def get_ais_decoder(preferred: str = "auto") -> AisDecoderPort:
    if preferred in ("auto", "pyais") and PyAisAdapter.is_available():
        return PyAisAdapter()
    return BuiltinAisFallbackAdapter()
