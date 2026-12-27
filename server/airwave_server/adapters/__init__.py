"""Modular adapter layer decoupling Airwave Log from optional mature RF/STT libraries."""
from __future__ import annotations

from typing import Any

from airwave_server.adapters.acars import JsonAcarsAdapter, get_acars_decoder
from airwave_server.adapters.ais import BuiltinAisFallbackAdapter, PyAisAdapter, get_ais_decoder
from airwave_server.adapters.base import (
    AcarsDecoderPort,
    AisDecoderPort,
    DecodedAcarsMessage,
    DecodedAisMessage,
    DecodedSensorEvent,
    SensorDecoderPort,
    TranscriberPort,
    TranscriptionResult,
)
from airwave_server.adapters.rtl433 import Rtl433JsonAdapter, get_sensor_decoder
from airwave_server.adapters.transcription import (
    FasterWhisperAdapter,
    HttpWhisperAdapter,
    NullTranscriberAdapter,
    get_transcriber,
)


def adapter_capabilities() -> dict[str, Any]:
    """Report which backend adapters are active or optionally available on this host."""
    stt = get_transcriber()
    ais = get_ais_decoder()
    acars = get_acars_decoder()
    sensor = get_sensor_decoder()
    return {
        "ais": {"active": ais.backend_name, "pyais_installed": PyAisAdapter.is_available()},
        "acars": {"active": acars.backend_name},
        "sensors": {"active": sensor.backend_name},
        "stt": {
            "active": stt.backend_name,
            "enabled": stt.enabled,
            "faster_whisper_installed": FasterWhisperAdapter.is_available(),
        },
    }


__all__ = [
    "AcarsDecoderPort",
    "AisDecoderPort",
    "BuiltinAisFallbackAdapter",
    "DecodedAcarsMessage",
    "DecodedAisMessage",
    "DecodedSensorEvent",
    "FasterWhisperAdapter",
    "HttpWhisperAdapter",
    "JsonAcarsAdapter",
    "NullTranscriberAdapter",
    "PyAisAdapter",
    "Rtl433JsonAdapter",
    "SensorDecoderPort",
    "TranscriberPort",
    "TranscriptionResult",
    "adapter_capabilities",
    "get_acars_decoder",
    "get_ais_decoder",
    "get_sensor_decoder",
    "get_transcriber",
]
