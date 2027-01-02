#!/usr/bin/env python3
"""Layer 1 Full-Stack End-to-End Test for Airwave Log.

Exercises the complete emulated pipeline in one isolated run:
  1. Virtual Dual RTL2832U (rtl_tcp) servers:
       - Stick #1 (Voice): 156.8 MHz NFM Marine Ch 16 + 121.5 MHz AM Airband
       - Stick #2 (Baseline cal): vehicle RFI spurs only (no Close Call)
       - Stick #2 (Live hunter): vehicle RFI spurs + Close Call pop-up + 1090 MHz ADS-B
  2. Compiled C++20 probe (dsp-core/build/airwave_rtltcp_probe):
       - Real NFM demodulation -> PCM16 WAV clip (--wav-out)
       - Airband 121.5 MHz FFT peak detection
       - RFI spur mask calibration (446.048 MHz) + Close Call detection (446.15625 MHz)
       - 1090 MHz Mode-S DF17 ADS-B decode (4840D6 KLM1023)
  3. Isolated FastAPI + SQLite FTS5 + SSE self-hosted server:
       - Background SSE listener verifying sync_batch, audio_uploaded, transmission_deleted
       - GPX route parsing from docs/gpx-routes/morocco_overland.gpx
       - Batch sync + idempotency retry + SHA-256 WAV audio upload + byte-exact stream
       - FTS5 search, bbox filter, +/-5m telemetry correlation, stats/bands, devices,
         rfi-masks, rssi-trend, GPX/GeoJSON/CSV exports, trip digest, retranscribe 503
  4. Real headless Playwright Chromium UI verification:
       - Zero console.error / pageerror
       - Synced Marine Ch 16 feed card + sync pill count
       - Rigs modal (device + 446.048 MHz RFI spur) & Digest modal (Activity by Band)
       - Inspector audio bar, waveform bars, correlated KLM1023 telemetry
       - Delete button triggers DELETE + SSE transmission_deleted + count drops to 0 +
         WAV clip deleted from disk
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
PROBE_BIN = REPO_ROOT / "dsp-core" / "build" / "airwave_rtltcp_probe"
GPX_PATH = REPO_ROOT / "docs" / "gpx-routes" / "morocco_overland.gpx"
SERVER_DIR = REPO_ROOT / "server"

sys.path.insert(0, str(REPO_ROOT / "tools"))
from virtual_rtltcp import VirtualRtlDongleServer  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_request(
    url: str,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()


def _http_json(url: str, method: str = "GET", payload: Any = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    hdrs = dict(headers or {})
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    status, _, raw = _http_request(url, method=method, data=body, headers=hdrs)
    return status, json.loads(raw.decode("utf-8")) if raw else None


def _encode_multipart_file(field_name: str, filename: str, content: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = f"----AirwaveE2E{uuid.uuid4().hex}"
    parts = [
        f"--{boundary}\r\n".encode("utf-8"),
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("utf-8"),
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"),
        content,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _parse_gpx_trackpoints(path: Path) -> list[dict[str, Any]]:
    tree = ET.parse(path)
    root = tree.getroot()
    ns = {"gpx": "http://www.topografix.com/GPX/1/1"}
    points: list[dict[str, Any]] = []
    for pt in root.findall(".//gpx:trkpt", ns):
        ele_el = pt.find("gpx:ele", ns)
        time_el = pt.find("gpx:time", ns)
        points.append({
            "trip_id": "trip-e2e-morocco",
            "observed_utc": (time_el.text or "").strip() if time_el is not None else "2026-12-26T08:15:00Z",
            "lat": float(pt.attrib["lat"]),
            "lon": float(pt.attrib["lon"]),
            "alt_m": float(ele_el.text) if ele_el is not None and ele_el.text else None,
            "heading_deg": 135.0,
            "speed_mps": 18.0,
        })
    return points


class SseCollector:
    """Background reader for GET /api/v1/events."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.events: list[tuple[str, dict[str, Any]]] = []
        self._lock = threading.Lock()
        self._connected = threading.Event()
        self._stop = threading.Event()
        self._resp = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        if not self._connected.wait(timeout=10.0):
            raise RuntimeError("SSE listener failed to receive initial 'connected' event")

    def _run(self) -> None:
        req = urllib.request.Request(self.url, headers={"Accept": "text/event-stream"})
        try:
            with urllib.request.urlopen(req, timeout=30.0) as resp:
                self._resp = resp
                event_name = "message"
                data_lines: list[str] = []
                for raw_line in resp:
                    if self._stop.is_set():
                        break
                    line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not line:
                        if data_lines:
                            raw_data = "\n".join(data_lines)
                            try:
                                parsed = json.loads(raw_data)
                            except json.JSONDecodeError:
                                parsed = {"raw": raw_data}
                            with self._lock:
                                self.events.append((event_name, parsed))
                            if event_name == "connected":
                                self._connected.set()
                        event_name = "message"
                        data_lines = []
                    elif line.startswith("event:"):
                        event_name = line.split(":", 1)[1].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line.split(":", 1)[1].strip())
        except Exception:
            if not self._stop.is_set():
                pass

    def wait_for(self, event_name: str, timeout: float = 8.0, predicate: Any = None) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                for name, payload in self.events:
                    if name == event_name and (predicate is None or predicate(payload)):
                        return payload
            time.sleep(0.05)
        with self._lock:
            seen = [(n, p) for n, p in self.events]
        raise AssertionError(f"Timed out waiting for SSE event '{event_name}'. Seen: {seen}")

    def stop(self) -> None:
        self._stop.set()
        if self._resp is not None:
            try:
                self._resp.close()
            except Exception:
                pass
        self._thread.join(timeout=2.0)


def _run_probe(args: list[str], verbose: bool = False) -> str:
    cmd = [str(PROBE_BIN), *args]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=20.0)
    if verbose:
        print(f"  [probe] {' '.join(args)} -> rc={res.returncode} {res.stdout.strip()}")
    if res.returncode != 0:
        raise AssertionError(
            f"airwave_rtltcp_probe failed (rc={res.returncode}):\n"
            f"cmd: {' '.join(cmd)}\nstdout: {res.stdout}\nstderr: {res.stderr}"
        )
    return res.stdout


def _wait_server_ready(base_url: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            code, body = _http_json(f"{base_url}/api/v1/health")
            if code == 200 and body and body.get("status") == "ok":
                return
        except Exception:
            pass
        time.sleep(0.1)
    raise RuntimeError(f"Server at {base_url} did not become ready within {timeout}s")


def _verify_playwright_ui(
    base_url: str,
    expected_callsign: str,
    expected_rfi_mhz: str,
    audio_dir: Path,
    verbose: bool = False,
) -> None:
    from playwright.sync_api import sync_playwright

    console_errors: list[str] = []
    page_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()

        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        page.goto(base_url, wait_until="networkidle")
        page.wait_for_selector(".tx-card", timeout=10_000)

        sync_text = page.locator("#sync-label").inner_text()
        assert sync_text.startswith("1 logs"), f"Unexpected sync pill text: {sync_text!r}"
        result_count = page.locator("#result-count").inner_text().strip()
        assert result_count == "1", f"Expected result-count=1, got {result_count!r}"
        card_text = page.locator(".tx-card").first.inner_text()
        assert "156.800 MHz" in card_text and "Marine Ch 16" in card_text, f"Unexpected card: {card_text!r}"
        if verbose:
            print(f"  [ui] Feed card rendered: {sync_text!r}")

        # Rigs modal shows synced device + calibrated RFI spur from C++20 probe
        page.click("#rigs-btn")
        page.wait_for_selector("#rigs-modal:not(.hidden)", timeout=5_000)
        page.wait_for_function(
            f"() => document.getElementById('rigs-body').innerText.includes({expected_rfi_mhz!r})",
            timeout=5_000,
        )
        rigs_text = page.locator("#rigs-body").inner_text()
        assert "e2e-dual-rtl-client" in rigs_text or "E2E Dual RTL2832U" in rigs_text, f"Missing device in Rigs: {rigs_text!r}"
        page.click("#rigs-close")
        page.wait_for_selector("#rigs-modal", state="hidden", timeout=5_000)
        if verbose:
            print(f"  [ui] Rigs modal verified (device + {expected_rfi_mhz} MHz RFI spur)")

        # Select the Atlas E2E trip and verify Digest modal shows Activity by Band
        page.select_option("#trip-select", "trip-e2e-morocco")
        page.click("#digest-btn")
        page.wait_for_selector("#digest-modal:not(.hidden)", timeout=5_000)
        page.wait_for_function(
            "() => document.getElementById('digest-body').innerText.includes('Activity by Band')",
            timeout=5_000,
        )
        digest_text = page.locator("#digest-body").inner_text()
        assert "MARINE" in digest_text, f"Expected MARINE band in Digest: {digest_text!r}"
        page.click("#digest-close")
        page.wait_for_selector("#digest-modal", state="hidden", timeout=5_000)
        if verbose:
            print("  [ui] Digest modal verified (Activity by Band)")

        # Inspector checks: audio bar, waveform, correlated ADS-B callsign
        page.locator(".tx-card").first.click()
        page.wait_for_selector("#inspector:not(.hidden)", timeout=5_000)
        page.wait_for_function(
            f"() => document.getElementById('insp-telemetry').innerText.includes({expected_callsign!r})",
            timeout=5_000,
        )
        assert page.locator("#audio-bar").is_visible(), "Expected audio bar to be visible"
        waveform_bars = page.locator("#waveform span").count()
        assert waveform_bars == 36, f"Expected 36 waveform bars, got {waveform_bars}"
        if verbose:
            print(f"  [ui] Inspector verified (audio bar, {waveform_bars} waveform bars, {expected_callsign})")

        assert not console_errors, f"Browser console errors detected: {console_errors}"
        assert not page_errors, f"Browser page errors detected: {page_errors}"

        # Delete via UI button and confirm count drops to 0 and WAV file is removed from disk
        wavs_before = list(audio_dir.glob("*.wav"))
        assert len(wavs_before) == 1, f"Expected 1 WAV on disk before delete, found {wavs_before}"

        page.click("#insp-delete-btn")
        page.wait_for_function(
            "() => document.getElementById('result-count').innerText.trim() === '0'",
            timeout=5_000,
        )
        page.wait_for_selector("#inspector", state="hidden", timeout=5_000)
        wavs_after = list(audio_dir.glob("*.wav"))
        assert len(wavs_after) == 0, f"Expected WAV file removed on delete, still found {wavs_after}"
        if verbose:
            print("  [ui] Delete verified (count=0, inspector hidden, WAV removed on disk)")

        browser.close()


def run_e2e(
    skip_browser: bool = False,
    require_browser: bool = False,
    verbose: bool = False,
    server_backend: str = "python",
    server_bin: str | None = None,
) -> int:
    if not PROBE_BIN.is_file():
        raise FileNotFoundError(
            f"Missing compiled probe binary: {PROBE_BIN}\n"
            "Build it first: cmake -S dsp-core -B dsp-core/build -DBUILD_TESTING=ON && cmake --build dsp-core/build"
        )
    if not GPX_PATH.is_file():
        raise FileNotFoundError(f"Missing GPX route file: {GPX_PATH}")

    with tempfile.TemporaryDirectory(prefix="airwave_e2e_") as tmp_str:
        tmp_dir = Path(tmp_str)
        data_dir = tmp_dir / "server_data"
        audio_dir = data_dir / "audio"
        wav_path = tmp_dir / "marine16.wav"

        server_log_path = tmp_dir / "server.log"
        s_voice: VirtualRtlDongleServer | None = None
        s_cal: VirtualRtlDongleServer | None = None
        s_live: VirtualRtlDongleServer | None = None
        server_proc: subprocess.Popen[str] | None = None
        server_log_fh = None
        sse: SseCollector | None = None

        try:
            # 1. Start Virtual Dual RTL2832U servers (fast mode on ephemeral ports)
            s_voice = VirtualRtlDongleServer("e2e-voice", "127.0.0.1", 0, is_hunter_stick=False, fast=True)
            s_cal = VirtualRtlDongleServer("e2e-cal", "127.0.0.1", 0, is_hunter_stick=True, close_call_period=999.0, fast=True)
            s_live = VirtualRtlDongleServer("e2e-live", "127.0.0.1", 0, is_hunter_stick=True, close_call_always=True, fast=True)
            s_voice.start_background()
            s_cal.start_background()
            s_live.start_background()

            # 2. Start isolated backend server (Python FastAPI or .NET 10 / Native AOT)
            server_port = _free_port()
            base_url = f"http://127.0.0.1:{server_port}"
            env = os.environ.copy()
            env["PYTHONPATH"] = str(SERVER_DIR)
            env["AIRWAVE_DATA_DIR"] = str(data_dir)
            env["AIRWAVE_WEB_DIR"] = str(SERVER_DIR / "web")
            env["AIRWAVE_SEED_DEMO"] = "0"
            env["ASPNETCORE_URLS"] = f"http://127.0.0.1:{server_port}"
            cot_port = _free_port() if server_backend == "dotnet" else 0
            if cot_port:
                env["AIRWAVE_COT_TCP_PORT"] = str(cot_port)
            env.pop("AIRWAVE_API_TOKEN", None)
            env.pop("AIRWAVE_WHISPER_URL", None)
            env.pop("AIRWAVE_STT_BACKEND", None)
            env.pop("AIRWAVE_WHISPER_MODEL", None)
            env.pop("AIRWAVE_PRESETS_PATH", None)

            if server_backend == "dotnet":
                if server_bin:
                    server_cmd = [server_bin]
                else:
                    dll = REPO_ROOT / "server-dotnet" / "bin" / "Release" / "net10.0" / "airwave-server-dotnet.dll"
                    if not dll.is_file():
                        raise FileNotFoundError(f"Missing .NET server DLL: {dll}. Run: dotnet build server-dotnet/AirwaveLog.Server.csproj -c Release")
                    server_cmd = ["dotnet", str(dll)]
            else:
                server_cmd = [
                    sys.executable, "-m", "uvicorn", "airwave_server.main:app",
                    "--host", "127.0.0.1", "--port", str(server_port), "--log-level", "warning",
                ]

            server_log_fh = server_log_path.open("w", encoding="utf-8")
            server_proc = subprocess.Popen(
                server_cmd,
                env=env,
                stdout=server_log_fh,
                stderr=subprocess.STDOUT,
                text=True,
            )
            sse = SseCollector(f"{base_url}/api/v1/events")
            _wait_server_ready(base_url)
            sse.start()
            if verbose:
                print(f"[1/4] Isolated server up on {base_url} + SSE connected + virtual RTL2832U on :{s_voice.bound_port}/:{s_cal.bound_port}/:{s_live.bound_port}")

            # 3. Run C++20 probe against virtual dual RTL2832U sticks
            nfm_out = _run_probe(
                ["--port", str(s_voice.bound_port), "--freq", "156800000", "--target", "156800000", "--mode", "nfm", "--wav-out", str(wav_path)],
                verbose=verbose,
            )
            assert wav_path.is_file(), "NFM probe did not produce WAV file"
            wav_bytes = wav_path.read_bytes()
            assert len(wav_bytes) > 1000 and wav_bytes[:4] == b"RIFF" and wav_bytes[8:12] == b"WAVE", (
                f"Invalid WAV output: size={len(wav_bytes)}, header={wav_bytes[:12]!r}"
            )
            assert "NFM samples=" in nfm_out

            air_out = _run_probe(
                ["--port", str(s_voice.bound_port), "--freq", "121500000", "--mode", "spectrum"],
                verbose=verbose,
            )
            m_peak = re.search(r"freq_hz=(\d+)", air_out)
            assert m_peak, f"Could not parse Airband peak: {air_out!r}"
            air_peak_hz = int(m_peak.group(1))
            assert abs(air_peak_hz - 121_500_000) <= 5_000, f"Airband peak drift too large: {air_peak_hz} Hz"

            cc_out = _run_probe(
                ["--port", str(s_live.bound_port), "--cal-port", str(s_cal.bound_port), "--freq", "446100000", "--mode", "closecall"],
                verbose=verbose,
            )
            masked_line = next((l for l in cc_out.splitlines() if l.startswith("MASKED ")), "")
            hits_line = next((l for l in cc_out.splitlines() if l.startswith("HITS ")), "")
            masked_freqs = [int(x) for x in masked_line.split()[2:]]
            hit_freqs = [int(x) for x in hits_line.split()[2:]]
            assert any(abs(f - 446_048_000) <= 5_000 for f in masked_freqs), f"446.048 MHz spur not masked: {masked_freqs}"
            assert any(abs(f - 446_156_250) <= 5_000 for f in hit_freqs), f"446.15625 MHz Close Call not detected: {hit_freqs}"
            assert not any(abs(f - 446_048_000) <= 5_000 for f in hit_freqs), f"Masked spur leaked into Close Call hits: {hit_freqs}"

            adsb_out = _run_probe(
                ["--port", str(s_live.bound_port), "--freq", "1090000000", "--rate", "2000000", "--mode", "adsb"],
                verbose=verbose,
            )
            assert "icao=4840D6" in adsb_out and "callsign=KLM1023" in adsb_out, f"ADS-B KLM1023 not decoded: {adsb_out!r}"
            decoded_callsign = "KLM1023"
            decoded_icao = "4840D6"
            if verbose:
                print(f"[2/4] C++20 DSP verified: WAV={len(wav_bytes)} B, Airband peak={air_peak_hz} Hz, RFI masked={len(masked_freqs)}, CloseCall={len(hit_freqs)}, ADS-B={decoded_icao}/{decoded_callsign}")

            # 4. Sync real C++20 outputs + GPX trackpoints into server
            track_points = _parse_gpx_trackpoints(GPX_PATH)
            assert len(track_points) >= 5, f"Expected Morocco GPX trackpoints, got {len(track_points)}"
            tx_uuid = "e2e-marine-ch16-0001"
            tx_started = "2026-12-26T08:15:00Z"
            tel_observed = "2026-12-26T08:16:30Z"  # Within +/-5 min correlation window

            batch_payload = {
                "device": {
                    "id": "e2e-dual-rtl-client",
                    "name": "E2E Dual RTL2832U",
                    "model": "Virtual-AVD",
                    "app_version": "0.2.0-e2e",
                },
                "trip": {
                    "id": "trip-e2e-morocco",
                    "name": "E2E Atlas Overland",
                    "mode": "DESERT",
                    "region": "MA",
                    "started_utc": track_points[0]["observed_utc"],
                    "ended_utc": track_points[-1]["observed_utc"],
                    "notes": "Automated E2E stack verification run",
                },
                "transmissions": [
                    {
                        "client_uuid": tx_uuid,
                        "trip_id": "trip-e2e-morocco",
                        "started_utc": tx_started,
                        "ended_utc": "2026-12-26T08:15:04Z",
                        "duration_ms": 4000,
                        "freq_hz": 156_800_000,
                        "modulation": "NFM",
                        "bandwidth_hz": 12500,
                        "channel_label": "Marine Ch 16 Distress/Hailing",
                        "band": "MARINE",
                        "mode": "DESERT",
                        "tuner_id": "SDR_VOICE",
                        "rssi_db": -51.2,
                        "snr_db": 22.8,
                        "lat": 31.3450,
                        "lon": -7.4200,
                        "alt_m": 1780.0,
                        "transcript": "Pan-Pan relay near Tizi n'Tichka coastal link, KLM1023 overhead confirmed on ADS-B.",
                        "transcript_source": "e2e_probe",
                        "language": "en",
                        "starred": True,
                        "has_denoised_audio": True,
                    }
                ],
                "telemetry_points": [
                    {
                        "client_uuid": "e2e-adsb-klm1023-0001",
                        "trip_id": "trip-e2e-morocco",
                        "source": "ADSB",
                        "target_id": decoded_icao,
                        "callsign_or_name": decoded_callsign,
                        "observed_utc": tel_observed,
                        "lat": 31.3600,
                        "lon": -7.4000,
                        "alt_m": 11582.0,
                        "metadata": {"decoder": "airwave_rtltcp_probe"},
                    }
                ],
                "track_points": track_points,
                "rfi_masks": [
                    {
                        "vehicle_name": "E2E Overland Rig",
                        "calibrated_utc": "2026-12-26T08:10:00Z",
                        "bins": [{"freq_hz": masked_freqs[0], "power_db": -52.0}],
                    }
                ],
            }

            code, sync_res = _http_json(f"{base_url}/api/v1/sync/batch", method="POST", payload=batch_payload)
            assert code == 200 and sync_res["accepted"] == 1, f"sync/batch failed: {code} {sync_res}"
            assert sync_res["telemetry_accepted"] == 1
            assert sync_res["track_points_accepted"] == len(track_points)
            assert sync_res["rfi_masks_accepted"] == 1
            assert tx_uuid in sync_res["missing_audio_uuids"]

            ev_sync = sse.wait_for("sync_batch")
            assert ev_sync["accepted"] == 1, f"Unexpected sync_batch SSE payload: {ev_sync}"

            # Upload real C++20 demodulated WAV with SHA-256 verification
            wav_sha = hashlib.sha256(wav_bytes).hexdigest()
            mp_body, mp_ct = _encode_multipart_file("file", "marine16.wav", wav_bytes, "audio/wav")
            up_code, _, up_raw = _http_request(
                f"{base_url}/api/v1/sync/audio/{tx_uuid}?variant=denoised",
                method="POST",
                data=mp_body,
                headers={"Content-Type": mp_ct, "X-Content-SHA256": wav_sha},
            )
            up_json = json.loads(up_raw.decode("utf-8"))
            assert up_code == 200 and up_json["sha256"] == wav_sha, f"Audio upload failed: {up_code} {up_json}"

            ev_aud = sse.wait_for("audio_uploaded")
            assert ev_aud["client_uuid"] == tx_uuid, f"Unexpected audio_uploaded SSE payload: {ev_aud}"

            # Idempotent retry -> duplicates=1, rfi_masks_accepted=0, missing_audio_uuids empty
            code2, retry_res = _http_json(f"{base_url}/api/v1/sync/batch", method="POST", payload=batch_payload)
            assert code2 == 200 and retry_res["accepted"] == 0 and retry_res["duplicates"] == 1
            assert retry_res["rfi_masks_accepted"] == 0, f"Expected idempotent rfi_masks_accepted=0, got {retry_res}"
            assert retry_res["missing_audio_uuids"] == [], f"Expected empty missing_audio_uuids, got {retry_res}"

            # Regression check: sync batch referencing an unseen trip_id without a trip object must auto-create it (no FK 500)
            orphan_code, orphan_res = _http_json(
                f"{base_url}/api/v1/sync/batch",
                method="POST",
                payload={
                    "device": batch_payload["device"],
                    "transmissions": [
                        {
                            "client_uuid": "e2e-orphan-trip-0001",
                            "trip_id": "trip-unseen-placeholder",
                            "started_utc": "2026-12-26T08:17:00Z",
                            "freq_hz": 446_093_750,
                            "band": "PMR446",
                            "transcript": "Orphan trip regression check",
                        }
                    ],
                },
            )
            assert orphan_code == 200 and orphan_res["accepted"] == 1, f"Orphan trip_id failed: {orphan_code} {orphan_res}"
            orphan_list_code, orphan_list = _http_json(f"{base_url}/api/v1/transmissions?q=Orphan")
            assert orphan_list_code == 200 and orphan_list["total"] == 1
            orphan_id = orphan_list["items"][0]["id"]
            _http_json(f"{base_url}/api/v1/transmissions/{orphan_id}", method="DELETE")

            # FTS5 search + bbox filter
            code_q, search_res = _http_json(f"{base_url}/api/v1/transmissions?q=Tichka&min_lat=30&max_lat=32&min_lon=-8&max_lon=-7")
            assert code_q == 200 and search_res["total"] == 1
            tx_id = search_res["items"][0]["id"]

            # Detail + +/-5m correlation
            code_d, detail = _http_json(f"{base_url}/api/v1/transmissions/{tx_id}")
            assert code_d == 200
            corr_callsigns = [c["callsign_or_name"] for c in detail["correlated_telemetry"]]
            assert decoded_callsign in corr_callsigns, f"Missing correlated {decoded_callsign}: {corr_callsigns}"

            # Byte-exact audio stream verification
            st_code, _, streamed = _http_request(f"{base_url}/api/v1/transmissions/{tx_id}/audio?variant=denoised")
            assert st_code == 200 and streamed == wav_bytes, "Streamed WAV bytes differ from uploaded C++20 WAV!"

            # Stats, devices, rfi-masks, rssi-trend, exports, digest, retranscribe 503
            _, stats = _http_json(f"{base_url}/api/v1/stats/bands")
            assert stats["by_band"][0]["band"] == "MARINE"
            _, devs = _http_json(f"{base_url}/api/v1/devices")
            assert any(d["id"] == "e2e-dual-rtl-client" for d in devs["items"])
            _, masks = _http_json(f"{base_url}/api/v1/rfi-masks")
            assert len(masks["items"]) == 1
            _, trend = _http_json(f"{base_url}/api/v1/transmissions/{tx_id}/rssi-trend")
            assert len(trend["points"]) == 1
            _, digest = _http_json(f"{base_url}/api/v1/trips/trip-e2e-morocco/digest")
            assert digest["total_transmissions"] == 1 and digest["by_band"]["MARINE"] == 1

            for fmt, needle in [("geojson", "FeatureCollection"), ("gpx", "<wpt "), ("csv", "Marine Ch 16")]:
                ec, _, eb = _http_request(f"{base_url}/api/v1/export/{fmt}")
                assert ec == 200 and needle in eb.decode("utf-8"), f"Export {fmt} failed check"

            rc_code, _ = _http_json(f"{base_url}/api/v1/transmissions/{tx_id}/retranscribe", method="POST")
            assert rc_code == 503, f"Expected 503 when AIRWAVE_WHISPER_URL unset, got {rc_code}"

            if server_backend == "dotnet":
                p_code, presets_res = _http_json(f"{base_url}/api/v1/presets")
                assert p_code == 200 and presets_res["total"] == 48, f"Presets check failed: {p_code} {presets_res}"
                ch_code, _, ch_raw = _http_request(f"{base_url}/api/v1/presets/chirp.csv")
                assert ch_code == 200 and "Marine Ch 16" in ch_raw.decode("utf-8")

                r4_code, r4_res = _http_json(
                    f"{base_url}/api/v1/ingest/rtl433",
                    method="POST",
                    payload={"time": "2026-12-27 10:00:00", "model": "Toyota", "type": "TPMS", "id": "abc123", "pressure_PSI": 35.0},
                )
                assert r4_code == 200 and r4_res["accepted"] == 1, f"rtl433 ingest failed: {r4_code} {r4_res}"

                ai_code, ai_res = _http_json(
                    f"{base_url}/api/v1/ingest/ais",
                    method="POST",
                    payload={"sentences": ["!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C"]},
                )
                assert ai_code == 200 and ai_res["accepted"] == 1, f"AIS ingest failed: {ai_code} {ai_res}"

                ac_code, ac_res = _http_json(
                    f"{base_url}/api/v1/ingest/acars",
                    method="POST",
                    payload={"freq": 131.725, "tail": "G-EUYA", "flight": "BA308", "label": "SA", "text": "EGLL"},
                )
                assert ac_code == 200 and ac_res["accepted"] == 1, f"ACARS ingest failed: {ac_code} {ac_res}"

                # Seed 3 distinct GPS points for follower alert check + delete temp rows afterwards
                f_batch = {
                    "device": batch_payload["device"],
                    "telemetry_points": [
                        {"client_uuid": "fol-1", "source": "TPMS", "target_id": "FOL-99", "callsign_or_name": "TailCar", "observed_utc": "2026-12-27T09:00:00Z", "lat": 31.10, "lon": -4.00},
                        {"client_uuid": "fol-2", "source": "TPMS", "target_id": "FOL-99", "callsign_or_name": "TailCar", "observed_utc": "2026-12-27T09:20:00Z", "lat": 31.12, "lon": -4.02},
                        {"client_uuid": "fol-3", "source": "TPMS", "target_id": "FOL-99", "callsign_or_name": "TailCar", "observed_utc": "2026-12-27T09:40:00Z", "lat": 31.14, "lon": -4.04},
                    ],
                }
                _http_json(f"{base_url}/api/v1/sync/batch", method="POST", payload=f_batch)
                fc, fol_res = _http_json(f"{base_url}/api/v1/analytics/followers?hours=2&min_locations=3")
                assert fc == 200 and any(a["target_id"] == "FOL-99" for a in fol_res["alerts"]), f"Follower alert missing: {fol_res}"

                dc, diff_res = _http_json(
                    f"{base_url}/api/v1/analytics/camp-diff",
                    method="POST",
                    payload={"baseline_ids": ["A", "B"], "current_ids": ["B", "C"]},
                )
                assert dc == 200 and diff_res["new_targets"] == ["C"] and diff_res["gone_targets"] == ["A"]

                # Rdio Scanner compatible /api/call-upload
                rc_body, rc_ct = _encode_multipart_file("audio", "rdio.wav", wav_bytes, "audio/wav")
                ru_code, _, ru_raw = _http_request(
                    f"{base_url}/api/call-upload",
                    method="POST",
                    data=rc_body,
                    headers={"Content-Type": rc_ct},
                )
                assert ru_code == 200 and json.loads(ru_raw)["status"] == "ok", f"call-upload failed: {ru_code} {ru_raw!r}"

                # Virtual ATAK CoT snapshot & live TCP stream verification
                import xml.etree.ElementTree as ET
                from http.server import BaseHTTPRequestHandler, HTTPServer

                cot_code, _, cot_raw = _http_request(f"{base_url}/api/v1/export/cot")
                assert cot_code == 200, f"GET /api/v1/export/cot failed: {cot_code}"
                cot_root = ET.fromstring(cot_raw.decode("utf-8"))
                assert cot_root.tag == "events" and len(cot_root.findall("event")) >= 2

                with socket.create_connection(("127.0.0.1", cot_port), timeout=3) as cot_sock:
                    cot_sock.settimeout(3.0)
                    snap_buf = b""
                    snap_deadline = time.time() + 3.0
                    while time.time() < snap_deadline and (
                        decoded_callsign.encode("utf-8") not in snap_buf or b"FOL-99" not in snap_buf
                    ):
                        try:
                            chunk = cot_sock.recv(16384)
                            if not chunk:
                                break
                            snap_buf += chunk
                        except socket.timeout:
                            break
                    snap_xml = snap_buf.decode("utf-8", errors="replace")
                    assert "a-n-A-C-F" in snap_xml and decoded_callsign in snap_xml, f"CoT snapshot missing ADS-B: {snap_xml}"
                    assert "b-m-p-s-m" in snap_xml and "FOL-99" in snap_xml, f"CoT snapshot missing TPMS follower: {snap_xml}"

                    # Push an EMERGENCY tx + a Heltec V4 869.525 MHz self-TX spike
                    _http_json(
                        f"{base_url}/api/v1/sync/batch",
                        method="POST",
                        payload={
                            "device": batch_payload["device"],
                            "transmissions": [
                                {
                                    "client_uuid": "e2e-cot-mayday",
                                    "trip_id": "trip-e2e-morocco",
                                    "started_utc": "2026-12-27T10:15:00Z",
                                    "freq_hz": 156_800_000,
                                    "modulation": "NFM",
                                    "channel_label": "Marine Ch 16",
                                    "band": "MARINE",
                                    "mode": "HOME",
                                    "lat": 35.89,
                                    "lon": -5.50,
                                    "transcript": "MAYDAY engine failure in Gibraltar Strait",
                                },
                                {
                                    "client_uuid": "e2e-heltec-self-tx",
                                    "trip_id": "trip-e2e-morocco",
                                    "started_utc": "2026-12-27T10:15:05Z",
                                    "freq_hz": 869_525_000,
                                    "modulation": "NFM",
                                    "channel_label": "Close Call",
                                    "band": "OTHER",
                                    "mode": "DESERT",
                                    "lat": 35.89,
                                    "lon": -5.50,
                                    "transcript": "EMERGENCY simulated Heltec V4 LoRa self-burst",
                                },
                            ],
                        },
                    )
                    live_cot = b""
                    cot_deadline = time.time() + 3.0
                    while time.time() < cot_deadline and b"e2e-cot-mayday" not in live_cot:
                        try:
                            chunk = cot_sock.recv(8192)
                            if not chunk:
                                break
                            live_cot += chunk
                        except socket.timeout:
                            break
                    live_cot_str = live_cot.decode("utf-8")
                    assert "airwave-tx-e2e-cot-mayday" in live_cot_str and "b-a-o-tbl" in live_cot_str, (
                        f"CoT TCP stream missing live EMERGENCY event: {live_cot_str}"
                    )

                # Virtual Meshtastic HTTP webhook bridge verification (must suppress 869.525 MHz!)
                mesh_received: list[dict] = []

                class _MeshHandler(BaseHTTPRequestHandler):
                    def do_POST(self) -> None:  # noqa: N802
                        length = int(self.headers.get("Content-Length", "0"))
                        mesh_received.append(json.loads(self.rfile.read(length).decode("utf-8")))
                        self.send_response(200)
                        self.end_headers()

                    def log_message(self, _fmt: str, *_args: object) -> None:
                        return

                mesh_srv = HTTPServer(("127.0.0.1", 0), _MeshHandler)
                mesh_port = mesh_srv.server_address[1]
                mesh_thread = threading.Thread(target=mesh_srv.serve_forever, daemon=True)
                mesh_thread.start()
                try:
                    subprocess.run(
                        [
                            sys.executable,
                            str(REPO_ROOT / "tools" / "meshtastic_bridge.py"),
                            "--server",
                            base_url,
                            "--transport",
                            "http",
                            "--webhook-url",
                            f"http://127.0.0.1:{mesh_port}/mesh",
                            "--min-urgency",
                            "EMERGENCY",
                            "--once",
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                finally:
                    mesh_srv.shutdown()
                    mesh_srv.server_close()
                    mesh_thread.join(timeout=2)

                mesh_texts = [m["text"] for m in mesh_received]
                assert any("MAYDAY engine failure in Gibraltar Strait" in t for t in mesh_texts), (
                    f"Meshtastic bridge missed MAYDAY alert: {mesh_texts}"
                )
                assert not any("869.525" in t or "Heltec V4" in t for t in mesh_texts), (
                    f"Meshtastic bridge failed to suppress Heltec V4 868/869 MHz self-TX: {mesh_texts}"
                )
                assert all(len(t.encode("utf-8")) <= 200 for t in mesh_texts), f"LoRa payload >200B: {mesh_texts}"
                if verbose:
                    print(f"  [atak+mesh] CoT HTTP+TCP live stream & Meshtastic bridge OK ({len(mesh_texts)} alerts, 868 MHz suppressed)")

                # Remove temporary uploads/txs so Playwright UI still expects exactly 1 feed card
                _, tlist = _http_json(f"{base_url}/api/v1/transmissions")
                for item in tlist["items"]:
                    if item["id"] != tx_id:
                        _http_json(f"{base_url}/api/v1/transmissions/{item['id']}", method="DELETE")

            if verbose:
                print("[3/4] Server sync, SSE, idempotency, FTS5/bbox, correlation, WAV stream, exports & digest verified")

            # 5. Playwright Chromium UI verification (including Delete -> SSE + disk cleanup)
            ran_browser = False
            if not skip_browser:
                try:
                    import playwright  # noqa: F401
                except ImportError:
                    if require_browser:
                        raise
                    print("[4/4] SKIPPED Playwright UI checks (playwright not installed)")
                else:
                    expected_rfi_mhz = f"{masked_freqs[0] / 1_000_000.0:.3f}"
                    _verify_playwright_ui(base_url, decoded_callsign, expected_rfi_mhz, audio_dir, verbose=verbose)
                    ev_del = sse.wait_for("transmission_deleted", predicate=lambda p: p.get("tx_id") == tx_id)
                    assert ev_del["tx_id"] == tx_id, f"Unexpected transmission_deleted SSE: {ev_del}"
                    ran_browser = True
                    if verbose:
                        print("[4/4] Playwright Chromium UI + SSE transmission_deleted verified")

            if not ran_browser:
                del_code, del_res = _http_json(f"{base_url}/api/v1/transmissions/{tx_id}", method="DELETE")
                assert del_code == 200 and del_res["deleted_id"] == tx_id
                ev_del = sse.wait_for("transmission_deleted", predicate=lambda p: p.get("tx_id") == tx_id)
                assert ev_del["tx_id"] == tx_id
                assert len(list(audio_dir.glob("*.wav"))) == 0

            print("PASS: Airwave Log full-stack E2E test succeeded" + (" (with Playwright Chromium UI)" if ran_browser else " (API + DSP only)"))
            return 0
        except Exception:
            if server_log_fh is not None:
                try:
                    server_log_fh.flush()
                except Exception:
                    pass
            if server_log_path.is_file():
                tail = server_log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
                if tail:
                    print("[e2e] server.log tail:\n" + "\n".join(tail), file=sys.stderr)
            raise
        finally:
            if sse is not None:
                sse.stop()
            if server_proc is not None:
                server_proc.terminate()
                try:
                    server_proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    server_proc.kill()
            if server_log_fh is not None:
                server_log_fh.close()
            for srv in (s_voice, s_cal, s_live):
                if srv is not None:
                    srv.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Airwave Log Full-Stack E2E Test")
    parser.add_argument("--no-browser", action="store_true", help="Skip headless Playwright Chromium UI checks")
    parser.add_argument("--require-browser", action="store_true", help="Fail if Playwright is not installed")
    parser.add_argument("--server-backend", choices=("python", "dotnet"), default="python", help="Server implementation to test")
    parser.add_argument("--server-bin", default=None, help="Optional path to Native AOT .NET binary")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print step-by-step progress")
    args = parser.parse_args()
    return run_e2e(
        skip_browser=args.no_browser,
        require_browser=args.require_browser,
        verbose=args.verbose,
        server_backend=args.server_backend,
        server_bin=args.server_bin,
    )


if __name__ == "__main__":
    raise SystemExit(main())
