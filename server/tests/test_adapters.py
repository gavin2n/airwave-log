from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from airwave_server.adapters import (
    BuiltinAisFallbackAdapter,
    FasterWhisperAdapter,
    JsonAcarsAdapter,
    NullTranscriberAdapter,
    PyAisAdapter,
    Rtl433JsonAdapter,
    adapter_capabilities,
    get_ais_decoder,
    get_transcriber,
)
from airwave_server.indexer import TranscriptionWorker


class AirwaveAdaptersTest(unittest.TestCase):
    def test_builtin_ais_fallback_decodes_class_a(self) -> None:
        # Standard well-known Class A position report (!AIVDM, msg 1, MMSI 366053209)
        sentence = "!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C"
        adapter = BuiltinAisFallbackAdapter()
        msg = adapter.decode_nmea(sentence)
        self.assertIsNotNone(msg)
        assert msg is not None
        self.assertEqual(msg.backend, "builtin")
        self.assertEqual(msg.msg_type, 1)
        self.assertEqual(msg.mmsi, "366053209")
        self.assertIsNotNone(msg.lat)
        self.assertIsNotNone(msg.lon)

        tel = msg.to_telemetry_dict("2026-12-27T10:00:00Z", "ais-test-1", trip_id="trip-1")
        self.assertEqual(tel["source"], "AIS")
        self.assertEqual(tel["target_id"], "366053209")
        self.assertEqual(tel["metadata"]["backend"], "builtin")

    def test_pyais_adapter_shim_maps_fields(self) -> None:
        def fake_decode(*sentences: str):
            self.assertEqual(len(sentences), 2)
            return SimpleNamespace(
                asdict=lambda: {
                    "msg_type": 5,
                    "mmsi": 235009123,
                    "shipname": "PRIDE OF DOVER",
                    "callsign": "MXYZ9",
                    "destination": "CALAIS",
                    "imo": 9123456,
                    "heading": 511,
                }
            )

        adapter = PyAisAdapter(decode_fn=fake_decode)
        msg = adapter.decode_nmea("!AIVDM,2,1,...", "!AIVDM,2,2,...")
        self.assertIsNotNone(msg)
        assert msg is not None
        self.assertEqual(msg.backend, "pyais")
        self.assertEqual(msg.mmsi, "235009123")
        self.assertEqual(msg.vessel_name, "PRIDE OF DOVER")
        self.assertEqual(msg.callsign, "MXYZ9")
        self.assertEqual(msg.destination, "CALAIS")
        self.assertIsNone(msg.heading_deg)
        self.assertEqual(msg.raw_metadata["imo"], 9123456)

    def test_ais_factory_falls_back_cleanly(self) -> None:
        with patch.object(PyAisAdapter, "is_available", return_value=False):
            dec = get_ais_decoder("pyais")
            self.assertEqual(dec.backend_name, "builtin")

    def test_acars_and_vdl2_json_adapter(self) -> None:
        adapter = JsonAcarsAdapter()
        vdl2_msg = adapter.parse_json_event(
            {
                "vdl2": {
                    "freq": 136975000,
                    "sig_level": -14.2,
                    "avlc": {
                        "src": {"addr": "4840D6"},
                        "dst": {"addr": "10903A"},
                        "acars": {
                            "reg": ".PH-BXA",
                            "flight": "KL1023",
                            "label": "H1",
                            "msg_text": "POSN 5107N00118E FL380",
                        },
                    },
                }
            }
        )
        self.assertIsNotNone(vdl2_msg)
        assert vdl2_msg is not None
        self.assertEqual(vdl2_msg.source_protocol, "VDL2")
        self.assertEqual(vdl2_msg.icao, "4840D6")
        self.assertEqual(vdl2_msg.tail, "PH-BXA")
        self.assertEqual(vdl2_msg.flight, "KL1023")
        self.assertEqual(vdl2_msg.freq_hz, 136975000)

        acars_msg = adapter.parse_json_event(
            {
                "freq": 131.725,
                "tail": "G-EUYA",
                "flight": "BA308",
                "label": "SA",
                "text": "0EV140500LHR",
                "station_id": "EGLL",
            }
        )
        self.assertIsNotNone(acars_msg)
        assert acars_msg is not None
        self.assertEqual(acars_msg.source_protocol, "ACARS")
        self.assertEqual(acars_msg.freq_hz, 131725000)
        self.assertEqual(acars_msg.tail, "G-EUYA")

    def test_rtl433_tpms_and_weather_adapter(self) -> None:
        adapter = Rtl433JsonAdapter()
        tpms = adapter.parse_json_event(
            {
                "time": "2026-12-27 10:05:12",
                "model": "Toyota",
                "type": "TPMS",
                "id": "0a1b2c3d",
                "pressure_PSI": 36.0,
                "temperature_C": 28.5,
                "freq": 433.92,
                "rssi": -11.4,
            }
        )
        self.assertIsNotNone(tpms)
        assert tpms is not None
        self.assertEqual(tpms.category, "TPMS")
        self.assertEqual(tpms.freq_hz, 433920000)
        self.assertAlmostEqual(tpms.pressure_kpa or 0.0, 248.21, places=1)
        self.assertEqual(tpms.observed_utc, "2026-12-27T10:05:12Z")
        tel = tpms.to_telemetry_dict("tpms-1", trip_id="trip-ma")
        self.assertEqual(tel["source"], "TPMS")
        self.assertEqual(tel["target_id"], "Toyota:0a1b2c3d")

        wx = adapter.parse_json_event(
            {
                "model": "Bresser-5in1",
                "id": 99,
                "temperature_F": 68.0,
                "humidity": 55,
            }
        )
        self.assertIsNotNone(wx)
        assert wx is not None
        self.assertEqual(wx.category, "WEATHER")
        self.assertAlmostEqual(wx.temperature_c or 0.0, 20.0, places=1)

    def test_faster_whisper_adapter_shim_and_null_fallback(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
            tmp_path = Path(tmp.name)
            tmp_path.write_bytes(b"RIFFdummy")

            class FakeModel:
                def __init__(self, size: str, device: str, compute_type: str) -> None:
                    self.init_args = (size, device, compute_type)

                def transcribe(self, path: str, language: str | None = None, vad_filter: bool = False):
                    assert Path(path).is_file()
                    assert vad_filter is True
                    return [SimpleNamespace(text="Mayday relay"), SimpleNamespace(text="channel 16")], SimpleNamespace(language="en")

            adapter = FasterWhisperAdapter(model_size="small", model_factory=FakeModel)
            self.assertTrue(adapter.enabled)
            res = adapter.retranscribe(tmp_path, language="en")
            self.assertIsNotNone(res)
            assert res is not None
            self.assertEqual(res.backend, "faster_whisper")
            self.assertEqual(res.text, "Mayday relay channel 16")

        with patch.dict(os.environ, {"AIRWAVE_STT_BACKEND": "none"}, clear=False):
            t = get_transcriber()
            self.assertIsInstance(t, NullTranscriberAdapter)
            self.assertFalse(t.enabled)
            worker = TranscriptionWorker()
            self.assertEqual(worker.backend_name, "none")
            self.assertFalse(worker.enabled)

    def test_adapter_capabilities_shape(self) -> None:
        caps = adapter_capabilities()
        self.assertIn("ais", caps)
        self.assertIn("acars", caps)
        self.assertIn("sensors", caps)
        self.assertIn("stt", caps)


if __name__ == "__main__":
    unittest.main()
