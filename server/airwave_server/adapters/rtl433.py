"""ISM 433/868 MHz sidecar shim normalizing `rtl_433 -F json` events (TPMS, weather, meters)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from airwave_server.adapters.base import DecodedSensorEvent, SensorDecoderPort


def _classify_rtl433_category(payload: dict[str, Any]) -> str:
    typ = str(payload.get("type") or "").upper()
    model = str(payload.get("model") or "").upper()
    if typ == "TPMS" or "TPMS" in model or "pressure_kPa" in payload or "pressure_PSI" in payload:
        return "TPMS"
    if "meter" in model.lower() or "wmbus" in model.lower() or "consumption" in payload:
        return "METER"
    if any(k in payload for k in ("temperature_C", "temperature_F", "humidity", "wind_avg_km_h", "rain_mm")):
        return "WEATHER"
    return "ISM"


def _normalize_iso_utc(raw: Any) -> str:
    if isinstance(raw, str) and raw.strip():
        cleaned = raw.strip().replace(" ", "T")
        if not cleaned.endswith("Z") and "+" not in cleaned[10:]:
            cleaned += "Z"
        return cleaned
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Rtl433JsonAdapter:
    """Adapter converting `rtl_433 -F json` lines into normalized sensor telemetry events."""

    backend_name = "rtl_433"

    def parse_json_event(self, payload: dict[str, Any]) -> DecodedSensorEvent | None:
        if not isinstance(payload, dict) or not payload.get("model"):
            return None
        model = str(payload["model"]).strip()
        sensor_id = str(payload.get("id") or payload.get("sensor_id") or payload.get("code") or "unknown").strip()
        category = _classify_rtl433_category(payload)

        freq_hz: int | None = None
        if isinstance(payload.get("freq"), (int, float)):
            f = float(payload["freq"])
            freq_hz = int(round(f * 1_000_000)) if f < 2_000 else int(round(f))

        pressure_kpa: float | None = None
        if payload.get("pressure_kPa") is not None:
            pressure_kpa = round(float(payload["pressure_kPa"]), 2)
        elif payload.get("pressure_PSI") is not None:
            pressure_kpa = round(float(payload["pressure_PSI"]) * 6.89476, 2)

        temp_c: float | None = None
        if payload.get("temperature_C") is not None:
            temp_c = round(float(payload["temperature_C"]), 2)
        elif payload.get("temperature_F") is not None:
            temp_c = round((float(payload["temperature_F"]) - 32.0) * 5.0 / 9.0, 2)

        battery_ok: bool | None = None
        if payload.get("battery_ok") is not None:
            battery_ok = bool(payload["battery_ok"])

        return DecodedSensorEvent(
            model=model,
            sensor_id=sensor_id,
            category=category,
            observed_utc=_normalize_iso_utc(payload.get("time")),
            freq_hz=freq_hz,
            rssi_db=float(payload["rssi"]) if payload.get("rssi") is not None else None,
            pressure_kpa=pressure_kpa,
            temperature_c=temp_c,
            battery_ok=battery_ok,
            backend=self.backend_name,
            raw_metadata={
                k: v
                for k, v in payload.items()
                if k in {"channel", "humidity", "status", "flags", "snr", "noise"} and v is not None
            },
        )


def get_sensor_decoder(preferred: str = "auto") -> SensorDecoderPort:
    _ = preferred
    return Rtl433JsonAdapter()
