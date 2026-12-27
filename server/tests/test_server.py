from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
import struct
from pathlib import Path


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_wav_bytes(duration_s: float = 0.25) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack("<" + "h" * int(16000 * duration_s), *([1200] * int(16000 * duration_s))))
    return buf.getvalue()


def _multipart_file(field: str, filename: str, content: bytes, content_type: str = "audio/wav") -> tuple[bytes, str]:
    boundary = f"----AirwaveTestBoundary{uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    return body, f"multipart/form-data; boundary={boundary}"


class AirwaveServerTest(unittest.TestCase):
    port: int
    base_url: str
    tmp_dir: str
    proc: subprocess.Popen[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = tempfile.mkdtemp(prefix="airwave_srv_test_")
        cls.port = _find_free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

        repo_root = Path(__file__).resolve().parents[2]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(repo_root / "server")
        env["AIRWAVE_DATA_DIR"] = cls.tmp_dir
        env["AIRWAVE_SEED_DEMO"] = "1"
        env["AIRWAVE_PRESETS_PATH"] = str(repo_root / "shared" / "presets" / "uk_eu_nafrica.json")

        cls.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "airwave_server.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(cls.port),
                "--log-level",
                "warning",
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        # Wait until /api/v1/health responds.
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{cls.base_url}/api/v1/health", timeout=1.0) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.15)
        raise RuntimeError("Server failed to start in time")

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.proc:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def _get_json(self, path: str) -> dict:
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def _request(self, method: str, path: str, data: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, bytes, str]:
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read(), resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers.get("Content-Type", "")

    def test_01_index_html_and_status(self) -> None:
        status, body, ctype = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(b"Airwave Log", body)

        sync = self._get_json("/api/v1/sync/status")
        self.assertEqual(sync["status"], "ok")
        self.assertTrue(sync["capabilities"]["fts5"])
        self.assertGreaterEqual(sync["counts"]["transmissions"], 15)

    def test_02_sync_batch_idempotency_and_audio_upload(self) -> None:
        tx_uuid = f"test-sync-{uuid.uuid4().hex[:12]}"
        payload = {
            "device": {"id": "unit-test-tab", "name": "Test Tablet", "model": "Tab", "app_version": "0.1.0"},
            "trip": {
                "id": "trip-unit-test",
                "name": "Gibraltar Strait Test",
                "mode": "DESERT",
                "region": "EU",
                "started_utc": "2026-12-26T16:00:00Z",
            },
            "transmissions": [
                {
                    "client_uuid": tx_uuid,
                    "trip_id": "trip-unit-test",
                    "started_utc": "2026-12-26T16:10:00Z",
                    "ended_utc": "2026-12-26T16:10:08Z",
                    "duration_ms": 8000,
                    "freq_hz": 156800000,
                    "modulation": "NFM",
                    "channel_label": "Marine Ch 16",
                    "band": "MARINE",
                    "mode": "DESERT",
                    "rssi_db": -51.0,
                    "snr_db": 24.0,
                    "lat": 36.1408,
                    "lon": -5.3536,
                    "transcript": "Mayday, Mayday, MV Atlas Star taking on water near Gibraltar Strait MMSI 242123456.",
                    "has_denoised_audio": True,
                }
            ],
            "telemetry_points": [
                {
                    "client_uuid": f"tel-{tx_uuid}",
                    "trip_id": "trip-unit-test",
                    "source": "AIS",
                    "target_id": "242123456",
                    "callsign_or_name": "MV ATLAS STAR",
                    "observed_utc": "2026-12-26T16:10:15Z",
                    "lat": 36.1200,
                    "lon": -5.3600,
                }
            ],
            "track_points": [
                {"trip_id": "trip-unit-test", "observed_utc": "2026-12-26T16:10:00Z", "lat": 36.1408, "lon": -5.3536}
            ],
        }
        raw = json.dumps(payload).encode("utf-8")
        st1, body1, _ = self._request("POST", "/api/v1/sync/batch", data=raw, headers={"Content-Type": "application/json"})
        self.assertEqual(st1, 200)
        res1 = json.loads(body1)
        self.assertEqual(res1["accepted"], 1)
        self.assertEqual(res1["duplicates"], 0)
        self.assertIn(tx_uuid, res1["missing_audio_uuids"])

        # Re-sending identical batch must be idempotent.
        st2, body2, _ = self._request("POST", "/api/v1/sync/batch", data=raw, headers={"Content-Type": "application/json"})
        self.assertEqual(st2, 200)
        res2 = json.loads(body2)
        self.assertEqual(res2["accepted"], 0)
        self.assertEqual(res2["duplicates"], 1)
        self.assertIn(tx_uuid, res2["missing_audio_uuids"])

        # Upload audio with mismatched SHA-256 -> 422.
        wav_bytes = _make_wav_bytes()
        mp_body, mp_ct = _multipart_file("file", "clip.wav", wav_bytes)
        bad_st, _, _ = self._request(
            "POST",
            f"/api/v1/sync/audio/{tx_uuid}?variant=denoised",
            data=mp_body,
            headers={"Content-Type": mp_ct, "X-Content-SHA256": "deadbeef"},
        )
        self.assertEqual(bad_st, 422)

        # Upload audio with correct SHA-256 -> 200.
        good_sha = hashlib.sha256(wav_bytes).hexdigest()
        ok_st, ok_body, _ = self._request(
            "POST",
            f"/api/v1/sync/audio/{tx_uuid}?variant=denoised",
            data=mp_body,
            headers={"Content-Type": mp_ct, "X-Content-SHA256": good_sha},
        )
        self.assertEqual(ok_st, 200)
        ok_res = json.loads(ok_body)
        self.assertEqual(ok_res["sha256"], good_sha)

        # Stream audio back.
        audio_st, audio_data, _ = self._request("GET", ok_res["audio_url"])
        self.assertEqual(audio_st, 200)
        self.assertEqual(audio_data, wav_bytes)

        # Third batch sync should no longer list tx_uuid as missing audio.
        st3, body3, _ = self._request("POST", "/api/v1/sync/batch", data=raw, headers={"Content-Type": "application/json"})
        self.assertEqual(st3, 200)
        self.assertNotIn(tx_uuid, json.loads(body3)["missing_audio_uuids"])

    def test_03_fts5_spatiotemporal_and_correlation(self) -> None:
        # FTS5 search
        res = self._get_json("/api/v1/transmissions?q=Gibraltar")
        self.assertGreaterEqual(res["total"], 1)
        tx = res["items"][0]
        self.assertEqual(tx["urgency"], "EMERGENCY")
        self.assertIn("MAYDAY", tx["keywords"])
        self.assertIn("242123456", tx["entities"].get("mmsi", []))

        # Bounding box around Morocco should return Morocco logs, not UK Dover logs.
        ma = self._get_json("/api/v1/transmissions?min_lat=29&max_lat=33&min_lon=-9&max_lon=-2")
        self.assertGreaterEqual(ma["total"], 6)
        for item in ma["items"]:
            self.assertGreaterEqual(item["lat"], 29.0)
            self.assertLessEqual(item["lat"], 33.0)

        # Timeline histogram
        tl = self._get_json("/api/v1/transmissions/timeline?buckets=12")
        self.assertEqual(len(tl["buckets"]), 12)
        self.assertIsNotNone(tl["min_utc"])

        # Correlated telemetry +/-5m
        detail = self._get_json(f"/api/v1/transmissions/{tx['id']}")
        self.assertGreaterEqual(len(detail["correlated_telemetry"]), 1)
        self.assertEqual(detail["correlated_telemetry"][0]["source"], "AIS")

        # PATCH star & notes
        patch_body = json.dumps({"starred": True, "notes": "Verified Coastguard alert"}).encode("utf-8")
        ps, pb, _ = self._request("PATCH", f"/api/v1/transmissions/{tx['id']}", data=patch_body, headers={"Content-Type": "application/json"})
        self.assertEqual(ps, 200)
        patched = json.loads(pb)
        self.assertTrue(patched["starred"])
        self.assertEqual(patched["notes"], "Verified Coastguard alert")

    def test_04_exports_digest_and_presets(self) -> None:
        gs, gb, gct = self._request("GET", "/api/v1/export/geojson?band=MARINE")
        self.assertEqual(gs, 200)
        self.assertIn("geo+json", gct)
        gj = json.loads(gb)
        self.assertEqual(gj["type"], "FeatureCollection")
        self.assertGreaterEqual(len(gj["features"]), 3)

        xs, xb, _ = self._request("GET", "/api/v1/export/gpx?trip_id=trip-morocco-atlas-2026")
        self.assertEqual(xs, 200)
        self.assertIn(b"<gpx", xb)
        self.assertIn(b"<wpt", xb)

        cs, cb, _ = self._request("GET", "/api/v1/export/csv")
        self.assertEqual(cs, 200)
        self.assertIn(b"freq_hz", cb)

        digest = self._get_json("/api/v1/trips/trip-morocco-atlas-2026/digest")
        self.assertGreaterEqual(digest["total_transmissions"], 6)
        self.assertIn("highlights", digest)

        presets = self._get_json("/api/v1/presets?region=NAFRICA")
        self.assertGreaterEqual(presets["total"], 20)
        chirp_st, chirp_body, _ = self._request("GET", "/api/v1/presets/chirp.csv")
        self.assertEqual(chirp_st, 200)
        self.assertIn(b"Frequency", chirp_body)

    def test_05_devices_rfi_retranscribe_and_simulator(self) -> None:
        devs = self._get_json("/api/v1/devices")
        self.assertGreaterEqual(len(devs["items"]), 1)

        masks = self._get_json("/api/v1/rfi-masks")
        self.assertGreaterEqual(len(masks["items"]), 1)
        self.assertGreaterEqual(len(masks["items"][0]["bins"]), 1)

        # Re-transcription returns 503 cleanly when AIRWAVE_WHISPER_URL is unset
        tx_list = self._get_json("/api/v1/transmissions?limit=1")
        tx_id = tx_list["items"][0]["id"]
        rst, rbody, _ = self._request("POST", f"/api/v1/transmissions/{tx_id}/retranscribe")
        self.assertEqual(rst, 503)
        self.assertIn(b"AIRWAVE_WHISPER_URL", rbody)

        # Run tools/sdr_simulator.py --once end-to-end against this server
        repo_root = Path(__file__).resolve().parents[2]
        before_total = self._get_json("/api/v1/sync/status")["counts"]["transmissions"]
        sim = subprocess.run(
            [
                sys.executable,
                str(repo_root / "tools" / "sdr_simulator.py"),
                "--server",
                self.base_url,
                "--route",
                "morocco",
                "--once",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(sim.returncode, 0, f"Simulator failed: {sim.stderr}")
        after_total = self._get_json("/api/v1/sync/status")["counts"]["transmissions"]
        self.assertEqual(after_total, before_total + 1)

        sim_txs = self._get_json("/api/v1/transmissions?q=Rissani")
        self.assertGreaterEqual(sim_txs["total"], 1)
        self.assertTrue(sim_txs["items"][0]["has_denoised_audio"])

    def test_06_stats_rssi_trend_and_delete(self) -> None:
        stats = self._get_json("/api/v1/stats/bands")
        self.assertGreaterEqual(len(stats["by_band"]), 3)
        self.assertGreaterEqual(len(stats["top_frequencies"]), 3)

        # Marine Ch 16 (156.800 MHz) has multiple hits in demo data -> RSSI trend has >= 2 pts.
        marine = self._get_json("/api/v1/transmissions?band=MARINE&q=Channel")
        self.assertGreaterEqual(marine["total"], 1)
        m_id = marine["items"][0]["id"]
        trend = self._get_json(f"/api/v1/transmissions/{m_id}/rssi-trend")
        self.assertGreaterEqual(len(trend["points"]), 2)

        # Delete the simulated transmission created in test_05 and confirm audio removed.
        sim_tx = self._get_json("/api/v1/transmissions?q=Rissani")["items"][0]
        del_st, del_body, _ = self._request("DELETE", f"/api/v1/transmissions/{sim_tx['id']}")
        self.assertEqual(del_st, 200)
        del_res = json.loads(del_body)
        self.assertEqual(del_res["deleted_id"], sim_tx["id"])
        self.assertGreaterEqual(len(del_res["removed_audio_files"]), 1)

        # Confirm it is gone from FTS5 search too.
        after = self._get_json("/api/v1/transmissions?q=Rissani")
        self.assertEqual(after["total"], 0)

    def test_07_cot_export_csv_safety_and_user_version(self) -> None:
        import sqlite3
        import xml.etree.ElementTree as ET

        db_path = Path(self.tmp_dir) / "airwave_log.db"
        with sqlite3.connect(str(db_path)) as conn:
            ver = conn.execute("PRAGMA user_version;").fetchone()[0]
        self.assertEqual(ver, 1)

        # Insert transmission with CSV formula prefix and XML control char
        batch = {
            "device": {"id": "py-test-sec", "name": "Test"},
            "transmissions": [
                {
                    "client_uuid": "py-csv-xml-001",
                    "trip_id": "trip-morocco-atlas-2026",
                    "started_utc": "2026-12-27T12:30:00Z",
                    "ended_utc": "2026-12-27T12:30:05Z",
                    "duration_ms": 5000,
                    "freq_hz": 446093750,
                    "channel_label": "=HYPERLINK(\"http://bad\")",
                    "band": "PMR446",
                    "mode": "DESERT",
                    "lat": 31.1234,
                    "lon": -4.0123,
                    "starred": True,
                    "transcript": "Ctrl\x07Check\x0bOK",
                }
            ],
        }
        st, _, _ = self._request(
            "POST",
            "/api/v1/sync/batch",
            data=json.dumps(batch).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(st, 200)

        cs, cb, _ = self._request("GET", "/api/v1/export/csv?starred=true")
        self.assertEqual(cs, 200)
        csv_text = cb.decode("utf-8")
        self.assertIn("'=HYPERLINK", csv_text)
        self.assertNotIn("Rissani", csv_text)

        cot_st, cot_body, cot_ct = self._request("GET", "/api/v1/export/cot?trip_id=trip-morocco-atlas-2026")
        self.assertEqual(cot_st, 200)
        self.assertIn("xml", cot_ct)
        root = ET.fromstring(cot_body)
        self.assertEqual(root.tag, "events")
        self.assertGreaterEqual(len(list(root.findall("event"))), 1)
        cot_text = cot_body.decode("utf-8")
        self.assertNotIn("\x07", cot_text)
        self.assertNotIn("\x0b", cot_text)
        self.assertIn("CtrlCheckOK", cot_text)


class AirwaveAuthTest(unittest.TestCase):
    port: int
    base_url: str
    tmp_dir: str
    proc: subprocess.Popen[str]
    token = "secret-overland-token-42"

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = tempfile.mkdtemp(prefix="airwave_auth_test_")
        cls.port = _find_free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"

        repo_root = Path(__file__).resolve().parents[2]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(repo_root / "server")
        env["AIRWAVE_DATA_DIR"] = cls.tmp_dir
        env["AIRWAVE_API_TOKEN"] = cls.token
        env["AIRWAVE_SEED_DEMO"] = "0"

        cls.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "airwave_server.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(cls.port),
                "--log-level",
                "warning",
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{cls.base_url}/api/v1/health", timeout=1.0) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.15)
        raise RuntimeError("Auth test server failed to start")

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.proc:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def _status_code(
        self,
        path: str = "/api/v1/sync/status",
        method: str = "GET",
        headers: dict[str, str] | None = None,
        data: bytes | None = None,
    ) -> int:
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_bearer_token_enforcement(self) -> None:
        self.assertEqual(self._status_code(), 401)
        self.assertEqual(self._status_code(headers={"Authorization": "Bearer wrong-token"}), 403)
        self.assertEqual(self._status_code(headers={"Authorization": f"Bearer {self.token}"}), 200)
        self.assertEqual(
            self._status_code(
                "/api/v1/transmissions/1",
                method="PATCH",
                headers={"Content-Type": "application/json"},
                data=b'{"starred":true}',
            ),
            401,
        )
        self.assertEqual(self._status_code("/api/v1/transmissions/1", method="DELETE"), 401)
        self.assertEqual(self._status_code("/api/v1/transmissions/1/retranscribe", method="POST"), 401)


if __name__ == "__main__":
    unittest.main()
