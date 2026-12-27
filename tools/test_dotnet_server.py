#!/usr/bin/env python3
"""Contract, parity, and security test suite for the .NET 10 Native AOT Airwave Log server."""

from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _resolve_dotnet_cmd() -> list[str]:
    env_bin = os.environ.get("AIRWAVE_DOTNET_BIN", "").strip()
    if env_bin:
        return [env_bin]
    dll = REPO_ROOT / "server-dotnet" / "bin" / "Release" / "net10.0" / "airwave-server-dotnet.dll"
    if not dll.is_file():
        subprocess.run(
            ["dotnet", "build", str(REPO_ROOT / "server-dotnet" / "AirwaveLog.Server.csproj"), "-c", "Release", "--nologo"],
            check=True,
        )
    return ["dotnet", str(dll)]


def _multipart_form(fields: dict[str, str], files: list[tuple[str, str, str, bytes]]) -> tuple[bytes, str]:
    boundary = "----AirwaveDotNetTestBoundary7MA4YWxkTrZu0gW"
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    for field_name, filename, content_type, data in files:
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
            + data
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _start_server(data_dir: str, seed_demo: bool = True, api_token: str = "") -> tuple[subprocess.Popen[bytes], str, Path]:
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    log_path = Path(data_dir) / "server.log"
    env = os.environ.copy()
    env["ASPNETCORE_URLS"] = base_url
    env["AIRWAVE_DATA_DIR"] = data_dir
    env["AIRWAVE_SEED_DEMO"] = "1" if seed_demo else "0"
    env["AIRWAVE_API_TOKEN"] = api_token
    env["AIRWAVE_WEB_DIR"] = str(REPO_ROOT / "server" / "web")
    env["AIRWAVE_PRESETS_PATH"] = str(REPO_ROOT / "shared" / "presets" / "uk_eu_nafrica.json")
    env.pop("AIRWAVE_WHISPER_URL", None)
    log_fp = open(log_path, "wb")
    proc = subprocess.Popen(_resolve_dotnet_cmd(), env=env, stdout=log_fp, stderr=subprocess.STDOUT)
    log_fp.close()

    deadline = time.time() + 15.0
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/api/v1/health", timeout=1.0) as resp:
                if resp.status == 200:
                    return proc, base_url, log_path
        except Exception:
            if proc.poll() is not None:
                break
            time.sleep(0.15)
    tail = log_path.read_text(encoding="utf-8", errors="replace")[-1500:] if log_path.is_file() else ""
    proc.kill()
    raise RuntimeError(f".NET server failed to start on {base_url}. Log:\n{tail}")


def _req(
    base_url: str,
    method: str,
    path: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read(), {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as e:
        return e.code, e.read(), {k.lower(): v for k, v in e.headers.items()}


class DotNetServerContractTest(unittest.TestCase):
    tmp_dir: str
    base_url: str
    proc: subprocess.Popen[bytes]
    log_path: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = tempfile.mkdtemp(prefix="airwave_dotnet_test_")
        cls.proc, cls.base_url, cls.log_path = _start_server(cls.tmp_dir, seed_demo=True, api_token="")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def test_01_user_version_and_security_headers(self) -> None:
        db_path = Path(self.tmp_dir) / "airwave_log.db"
        with sqlite3.connect(str(db_path)) as conn:
            ver = conn.execute("PRAGMA user_version;").fetchone()[0]
        self.assertEqual(ver, 1)

        st, _, hdrs = _req(self.base_url, "GET", "/api/v1/health")
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")
        self.assertEqual(hdrs.get("referrer-policy"), "same-origin")

    def test_02_freq_range_and_telemetry_bbox_filters(self) -> None:
        st, body, _ = _req(self.base_url, "GET", "/api/v1/transmissions?min_freq_hz=156000000&max_freq_hz=157000000")
        self.assertEqual(st, 200)
        items = json.loads(body)["items"]
        self.assertGreaterEqual(len(items), 1)
        for tx in items:
            self.assertGreaterEqual(tx["freq_hz"], 156_000_000)
            self.assertLessEqual(tx["freq_hz"], 157_000_000)

        # Ingest two geographically separated telemetry points via rtl_433
        tel_batch = {
            "device": {"id": "bbox-dev", "name": "BBox Test"},
            "telemetry_points": [
                {
                    "client_uuid": "bbox-uk-1",
                    "source": "AIS",
                    "target_id": "235000001",
                    "observed_utc": "2026-12-27T11:00:00Z",
                    "lat": 51.1,
                    "lon": 1.3,
                },
                {
                    "client_uuid": "bbox-ma-1",
                    "source": "APRS",
                    "target_id": "CN8TEST-9",
                    "observed_utc": "2026-12-27T11:05:00Z",
                    "lat": 31.1,
                    "lon": -4.0,
                },
            ],
        }
        bst, _, _ = _req(
            self.base_url,
            "POST",
            "/api/v1/sync/batch",
            data=json.dumps(tel_batch).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(bst, 200)

        tst, tbody, _ = _req(
            self.base_url,
            "GET",
            "/api/v1/telemetry?min_lat=30.0&max_lat=33.0&min_lon=-6.0&max_lon=-2.0",
        )
        self.assertEqual(tst, 200)
        t_items = json.loads(tbody)["items"]
        self.assertTrue(any(p["client_uuid"] == "bbox-ma-1" for p in t_items))
        self.assertFalse(any(p["client_uuid"] == "bbox-uk-1" for p in t_items))

    def test_03_presets_filter_and_chirp_import(self) -> None:
        st, body, _ = _req(self.base_url, "GET", "/api/v1/presets?region=NAFRICA&mode=DESERT")
        self.assertEqual(st, 200)
        data = json.loads(body)
        self.assertGreaterEqual(data["total"], 10)

        chirp_csv = (
            "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Comment\n"
            '1,"PMR Ch 8",446.093750,,0.000000,,88.5,88.5,023,NN,NFM,6.25,,"Overland, convoy"\n'
            '2,"Air Guard",121.500000,,0.000000,,88.5,88.5,023,NN,AM,25.0,,Emergency\n'
        ).encode("utf-8")
        payload, ct = _multipart_form({}, [("file", "test.csv", "text/csv", chirp_csv)])
        ist, ibody, _ = _req(self.base_url, "POST", "/api/v1/presets/chirp", data=payload, headers={"Content-Type": ct})
        self.assertEqual(ist, 200)
        parsed = json.loads(ibody)
        self.assertEqual(parsed["parsed"], 2)
        self.assertEqual(parsed["items"][0]["freq_hz"], 446_093_750)
        self.assertEqual(parsed["items"][0]["comment"], "Overland, convoy")
        self.assertEqual(parsed["items"][1]["modulation"], "AM")
        self.assertEqual(parsed["items"][1]["bandwidth_hz"], 25000)

    def test_04_sidecars_call_upload_and_analytics(self) -> None:
        r_st, r_body, _ = _req(
            self.base_url,
            "POST",
            "/api/v1/ingest/rtl433",
            data=json.dumps({"model": "Schrader-TPMS", "id": "AA11BB", "pressure_kPa": 230}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(r_st, 200)
        self.assertEqual(json.loads(r_body)["accepted"], 1)

        # Valid !AIVDM sentence with verified NMEA checksum
        ais_body = {"sentences": ["!AIVDM,1,1,,B,177KQJ5000G?tO`K>RA1wUbN0TKH,0*5C"]}
        a_st, a_res, _ = _req(
            self.base_url,
            "POST",
            "/api/v1/ingest/ais",
            data=json.dumps(ais_body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(a_st, 200)
        self.assertEqual(json.loads(a_res)["accepted"], 1)

        ac_st, ac_res, _ = _req(
            self.base_url,
            "POST",
            "/api/v1/ingest/acars",
            data=json.dumps({"tail": "G-TEST", "flight": "BAW123", "label": "H1", "text": "POS OK"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(ac_st, 200)
        self.assertEqual(json.loads(ac_res)["accepted"], 1)

        # /api/call-upload with both Unix seconds and Unix milliseconds
        for dt_val in ("1766836800", "1766836800000"):
            form, ct = _multipart_form(
                {"frequency": "156800000", "systemLabel": "VHF", "talkgroupLabel": "Ch16", "dateTime": dt_val},
                [("audio", "call.wav", "audio/wav", b"RIFF0000WAVEfmt ")],
            )
            c_st, c_body, _ = _req(self.base_url, "POST", "/api/call-upload", data=form, headers={"Content-Type": ct})
            self.assertEqual(c_st, 200)
            self.assertTrue(json.loads(c_body)["client_uuid"].startswith("rdio-"))

        f_st, f_body, _ = _req(self.base_url, "GET", "/api/v1/analytics/followers?hours=24&min_locations=2")
        self.assertEqual(f_st, 200)
        self.assertIn("alerts", json.loads(f_body))

        d_st, d_body, _ = _req(
            self.base_url,
            "POST",
            "/api/v1/analytics/camp-diff",
            data=json.dumps({"baseline_ids": ["A", "B"], "current_ids": ["B", "C"]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(d_st, 200)
        diff = json.loads(d_body)
        self.assertEqual(diff["new_targets"], ["C"])
        self.assertEqual(diff["gone_targets"], ["A"])
        self.assertEqual(diff["recurring_targets"], ["B"])

    def test_05_csv_neutralization_xml_ctrl_strip_and_bad_inputs(self) -> None:
        batch = {
            "device": {"id": "dotnet-sec-dev", "name": "Sec"},
            "transmissions": [
                {
                    "client_uuid": "dotnet-csv-xml-001",
                    "trip_id": "trip-sec",
                    "started_utc": "2026-12-27T12:40:00Z",
                    "ended_utc": "2026-12-27T12:40:03Z",
                    "duration_ms": 3000,
                    "freq_hz": 446093750,
                    "channel_label": "=SUM(1,2)",
                    "band": "PMR446",
                    "mode": "DESERT",
                    "lat": 31.2,
                    "lon": -4.1,
                    "starred": True,
                    "transcript": "Safe\x07Text\x0bEnd",
                }
            ],
        }
        st, _, _ = _req(
            self.base_url,
            "POST",
            "/api/v1/sync/batch",
            data=json.dumps(batch).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(st, 200)

        cs, cb, _ = _req(self.base_url, "GET", "/api/v1/export/csv?trip_id=trip-sec")
        self.assertEqual(cs, 200)
        self.assertIn("'=SUM(1,2)", cb.decode("utf-8"))

        for exp_path, root_tag in (("/api/v1/export/gpx?trip_id=trip-sec", "gpx"), ("/api/v1/export/cot?trip_id=trip-sec", "events")):
            es, eb, _ = _req(self.base_url, "GET", exp_path)
            self.assertEqual(es, 200)
            txt = eb.decode("utf-8")
            self.assertNotIn("\x07", txt)
            self.assertNotIn("\x0b", txt)
            self.assertIn("SafeTextEnd", txt)
            root = ET.fromstring(eb)
            self.assertTrue(root.tag.endswith(root_tag))

        # Malformed JSON -> 400
        m_st, _, _ = _req(
            self.base_url,
            "POST",
            "/api/v1/sync/batch",
            data=b"{bad json",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(m_st, 400)

        # Bad client_uuid -> 400
        bad_form, bad_ct = _multipart_form({}, [("file", "x.wav", "audio/wav", b"RIFF")])
        u_st, _, _ = _req(
            self.base_url,
            "POST",
            "/api/v1/sync/audio/bad..uuid!?",
            data=bad_form,
            headers={"Content-Type": bad_ct},
        )
        self.assertEqual(u_st, 400)


class DotNetServerAuthTest(unittest.TestCase):
    tmp_dir: str
    base_url: str
    proc: subprocess.Popen[bytes]
    token = "secret-dotnet-token-99"

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = tempfile.mkdtemp(prefix="airwave_dotnet_auth_")
        cls.proc, cls.base_url, _ = _start_server(cls.tmp_dir, seed_demo=False, api_token=cls.token)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)

    def test_constant_time_bearer_auth(self) -> None:
        st_health, _, _ = _req(self.base_url, "GET", "/api/v1/health")
        self.assertEqual(st_health, 200)

        st_missing, _, _ = _req(self.base_url, "GET", "/api/v1/sync/status")
        self.assertEqual(st_missing, 401)
        st_wrong, _, _ = _req(self.base_url, "GET", "/api/v1/sync/status", headers={"Authorization": "Bearer wrong"})
        self.assertEqual(st_wrong, 401)
        st_ok, _, _ = _req(self.base_url, "GET", "/api/v1/sync/status", headers={"Authorization": f"Bearer {self.token}"})
        self.assertEqual(st_ok, 200)

        for method, path, data, hdrs in (
            ("PATCH", "/api/v1/transmissions/1", b'{"starred":true}', {"Content-Type": "application/json"}),
            ("DELETE", "/api/v1/transmissions/1", None, {}),
            ("POST", "/api/v1/transmissions/1/retranscribe", None, {}),
            ("POST", "/api/v1/analytics/camp-diff", b'{"baseline_ids":[],"current_ids":[]}', {"Content-Type": "application/json"}),
            ("POST", "/api/v1/presets/chirp", b"", {}),
        ):
            code, _, _ = _req(self.base_url, method, path, data=data, headers=hdrs)
            self.assertEqual(code, 401, f"Expected 401 for unauthenticated {method} {path}, got {code}")


if __name__ == "__main__":
    unittest.main()
