"""Domain models and abstract port protocols for pluggable RF metadata & STT backends."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class DecodedAisMessage:
    mmsi: str
    msg_type: int
    lat: float | None = None
    lon: float | None = None
    sog_knots: float | None = None
    cog_deg: float | None = None
    heading_deg: float | None = None
    nav_status: int | None = None
    vessel_name: str = ""
    callsign: str = ""
    destination: str = ""
    backend: str = "unknown"
    raw_metadata: dict[str, Any] = field(default_factory=dict)

    def to_telemetry_dict(self, observed_utc: str, client_uuid: str, trip_id: str | None = None) -> dict[str, Any]:
        return {
            "client_uuid": client_uuid,
            "trip_id": trip_id,
            "source": "AIS",
            "target_id": self.mmsi,
            "callsign_or_name": self.vessel_name or self.callsign or self.mmsi,
            "observed_utc": observed_utc,
            "lat": self.lat,
            "lon": self.lon,
            "alt_m": 0.0,
            "heading_deg": self.heading_deg if self.heading_deg is not None else self.cog_deg,
            "speed_mps": round(self.sog_knots * 0.514444, 2) if self.sog_knots is not None else None,
            "metadata": {
                "backend": self.backend,
                "msg_type": self.msg_type,
                "nav_status": self.nav_status,
                "callsign": self.callsign,
                "destination": self.destination,
                **self.raw_metadata,
            },
        }


@dataclass(frozen=True)
class DecodedAcarsMessage:
    tail: str = ""
    flight: str = ""
    icao: str = ""
    label: str = ""
    text: str = ""
    freq_hz: int | None = None
    ground_station: str = ""
    source_protocol: str = "ACARS"
    backend: str = "unknown"
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DecodedSensorEvent:
    model: str
    sensor_id: str
    category: str  # TPMS | WEATHER | METER | ISM
    observed_utc: str
    freq_hz: int | None = None
    rssi_db: float | None = None
    pressure_kpa: float | None = None
    temperature_c: float | None = None
    battery_ok: bool | None = None
    backend: str = "rtl_433"
    raw_metadata: dict[str, Any] = field(default_factory=dict)

    def to_telemetry_dict(self, client_uuid: str, trip_id: str | None = None) -> dict[str, Any]:
        return {
            "client_uuid": client_uuid,
            "trip_id": trip_id,
            "source": self.category,
            "target_id": f"{self.model}:{self.sensor_id}",
            "callsign_or_name": f"{self.model} #{self.sensor_id}",
            "observed_utc": self.observed_utc,
            "lat": None,
            "lon": None,
            "alt_m": None,
            "heading_deg": None,
            "speed_mps": None,
            "metadata": {
                "backend": self.backend,
                "model": self.model,
                "freq_hz": self.freq_hz,
                "rssi_db": self.rssi_db,
                "pressure_kpa": self.pressure_kpa,
                "temperature_c": self.temperature_c,
                "battery_ok": self.battery_ok,
                **self.raw_metadata,
            },
        }


@dataclass(frozen=True)
class TranscriptionResult:
    text: str
    language: str = "en"
    backend: str = "unknown"


class AisDecoderPort(Protocol):
    backend_name: str

    def decode_nmea(self, *sentences: str) -> DecodedAisMessage | None: ...


class AcarsDecoderPort(Protocol):
    backend_name: str

    def parse_json_event(self, payload: dict[str, Any]) -> DecodedAcarsMessage | None: ...


class SensorDecoderPort(Protocol):
    backend_name: str

    def parse_json_event(self, payload: dict[str, Any]) -> DecodedSensorEvent | None: ...


class TranscriberPort(Protocol):
    backend_name: str

    @property
    def enabled(self) -> bool: ...

    def retranscribe(self, audio_path: Path, language: str = "en") -> TranscriptionResult | None: ...
