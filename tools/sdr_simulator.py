#!/usr/bin/env python3
"""Airwave Log Hardware Sync Simulator.

Simulates an overland dual RTL2832U Android tablet driving a route in Morocco
or monitoring the English Channel, synthesizing playable radio WAV clips and
pushing batches via the exact v1 sync contract (POST /api/v1/sync/batch +
POST /api/v1/sync/audio/{client_uuid} with X-Content-SHA256).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import struct
import sys
import time
import urllib.error
import urllib.request
import uuid
import wave
from datetime import datetime, timezone


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _synth_wav_bytes(base_freq: float = 480.0, duration_s: float = 1.6, seed: int = 0) -> bytes:
    sr = 16000
    n = int(sr * duration_s)
    frames = bytearray()
    for i in range(n):
        t = i / sr
        env = 0.45 + 0.45 * math.sin(2.0 * math.pi * (3.5 + (seed % 3) * 0.6) * t)
        if t < 0.06 or t > duration_s - 0.12:
            val = 0.14 * math.sin(2.0 * math.pi * 980.0 * t)
        else:
            f = base_freq * (1.0 + 0.14 * math.sin(2.0 * math.pi * 2.1 * t + seed))
            val = 0.4 * env * (0.6 * math.sin(2.0 * math.pi * f * t) + 0.25 * math.sin(2.0 * math.pi * f * 1.48 * t))
        sample = max(-32767, min(32767, int(val * 32767)))
        frames.extend(struct.pack("<h", sample))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _multipart_upload(field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = f"----AirwaveSim{uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        "Content-Type: audio/wav\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    return body, f"multipart/form-data; boundary={boundary}"


MOROCCO_EVENTS = [
    (446093750, "NFM", "PMR446 Ch 8 (Calling)", "PMR446", "DESERT", "SDR_VOICE", -51.2, 26.4, 31.1850, -4.1120, 745.0,
     "Convoy check east of Rissani, piste clear and dust low. Switching to Ch 5 if dunes get soft."),
    (27185000, "NFM", "CEPT CB Ch 19 Road/Truckers", "CB27", "DESERT", "SDR_VOICE", -60.5, 17.8, 31.3100, -4.3800, 810.0,
     "Watch for oncoming road train on N13 bend near Erfoud checkpoint."),
    (118700000, "AM", "Marrakech Menara Tower", "AIRBAND", "DESERT", "SDR_VOICE", -70.4, 12.6, 31.2650, -4.8200, 1020.0,
     "RAM214, report passing overhead Ouarzazate VOR, flight level 190, QNH 1019."),
    (446056250, "NFM", "PMR446 Ch 5", "PMR446", "DESERT", "SDR_HUNTER", -48.6, 29.1, 31.0840, -3.9980, 712.0,
     "Close Call alert: unknown signal active near Merzouga camp, possible recovery group on ridge."),
    (145500000, "NFM", "2m FM Calling", "HAM", "DESERT", "SDR_VOICE", -55.0, 22.3, 31.0520, -3.9700, 708.0,
     "CN8ZZ portable calling CQ overland 145.500, monitoring APRS 144.800 tonight."),
    (121500000, "AM", "Aviation Guard Emergency", "AIRBAND", "DESERT", "SDR_VOICE", -68.9, 14.2, 31.0210, -3.9450, 700.0,
     "Guard check on 121.500, no emergency traffic heard over Erg Chebbi sector."),
]

UK_EVENTS = [
    (156800000, "NFM", "Marine Ch 16 Distress/Hailing", "MARINE", "HOME", "SDR_VOICE", -54.0, 23.0, 51.1240, 1.3210, 40.0,
     "Dover Coastguard, MV North Horizon MMSI 235004411 clearing eastern lane southbound."),
    (124600000, "AM", "London Information (S)", "AIRBAND", "HOME", "SDR_VOICE", -62.3, 18.1, 51.1580, 0.9900, 45.0,
     "G-WXYZ requesting traffic service overhead Ashford, altitude 3000 feet, QNH 1015."),
    (156375000, "NFM", "Marine Ch 67 UK Coastguard", "MARINE", "HOME", "SDR_VOICE", -52.8, 24.5, 51.1279, 1.3134, 42.0,
     "Securite, Dover Coastguard broadcasting updated tidal warning for Goodwin Sands."),
    (118500000, "AM", "Heathrow Tower", "AIRBAND", "HOME", "SDR_VOICE", -67.1, 14.9, 51.4700, -0.4543, 25.0,
     "BAW402, cleared to land runway 27 right, wind two five zero at one two knots."),
]


def _post_json(url: str, payload: dict, token: str) -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _upload_audio(url: str, wav_bytes: bytes, token: str) -> dict:
    sha = hashlib.sha256(wav_bytes).hexdigest()
    body, ct = _multipart_upload("file", "sim_denoised.wav", wav_bytes)
    headers = {"Content-Type": ct, "X-Content-SHA256": sha}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Airwave Log hardware sync simulator")
    parser.add_argument("--server", default="http://127.0.0.1:8765", help="Base URL of Airwave Log Hub")
    parser.add_argument("--token", default="", help="Optional Bearer API token")
    parser.add_argument("--route", choices=["morocco", "uk"], default="morocco")
    parser.add_argument("--interval", type=float, default=2.0, help="Seconds between simulated transmissions")
    parser.add_argument("--count", type=int, default=4, help="Number of transmissions to push")
    parser.add_argument("--once", action="store_true", help="Push a single transmission and exit")
    args = parser.parse_args()

    base = args.server.rstrip("/")
    events = MOROCCO_EVENTS if args.route == "morocco" else UK_EVENTS
    trip_id = "trip-morocco-atlas-2026" if args.route == "morocco" else "trip-uk-channel-home"
    trip_name = "Atlas & Merzouga Desert Overland" if args.route == "morocco" else "English Channel Home Base"
    mode = "DESERT" if args.route == "morocco" else "HOME"
    region = "NAFRICA" if args.route == "morocco" else "UK"
    count = 1 if args.once else max(1, args.count)

    for i in range(count):
        ev = events[i % len(events)]
        freq_hz, mod, label, band, ev_mode, tuner, rssi, snr, lat, lon, alt, transcript = ev
        tx_uuid = f"sim-{args.route}-{uuid.uuid4().hex[:10]}"
        now_u = _utc_now()

        tel_source = "APRS" if args.route == "morocco" else "AIS"
        tel_id = "CN8ZZ-9" if args.route == "morocco" else "235004411"
        payload = {
            "device": {
                "id": "sim-tablet-01",
                "name": "Airwave SDR Simulator",
                "model": "Bench-Sim-RTL2832U",
                "app_version": "0.2.0-sim",
            },
            "trip": {
                "id": trip_id,
                "name": trip_name,
                "mode": mode,
                "region": region,
                "started_utc": now_u,
            },
            "transmissions": [
                {
                    "client_uuid": tx_uuid,
                    "trip_id": trip_id,
                    "started_utc": now_u,
                    "ended_utc": now_u,
                    "duration_ms": 4800,
                    "freq_hz": freq_hz,
                    "modulation": mod,
                    "bandwidth_hz": 25000 if mod == "AM" else 12500,
                    "channel_label": f"{label} [SIM]",
                    "band": band,
                    "mode": ev_mode,
                    "tuner_id": tuner,
                    "rssi_db": rssi,
                    "snr_db": snr,
                    "lat": lat,
                    "lon": lon,
                    "alt_m": alt,
                    "heading_deg": 135.0,
                    "speed_mps": 14.0 if args.route == "morocco" else 0.0,
                    "gps_accuracy_m": 3.5,
                    "transcript": transcript,
                    "transcript_source": "device_whisper",
                    "transcript_confidence": 0.91,
                    "language": "en",
                    "has_denoised_audio": True,
                }
            ],
            "telemetry_points": [
                {
                    "client_uuid": f"tel-{tx_uuid}",
                    "trip_id": trip_id,
                    "source": tel_source,
                    "target_id": tel_id,
                    "callsign_or_name": tel_id,
                    "observed_utc": now_u,
                    "lat": lat + 0.018,
                    "lon": lon - 0.012,
                    "alt_m": alt,
                    "heading_deg": 140.0,
                    "speed_mps": 11.5,
                    "metadata": {"simulated": True},
                }
            ],
            "track_points": [
                {
                    "trip_id": trip_id,
                    "observed_utc": now_u,
                    "lat": lat,
                    "lon": lon,
                    "alt_m": alt,
                    "heading_deg": 135.0,
                    "speed_mps": 14.0 if args.route == "morocco" else 0.0,
                }
            ],
        }

        try:
            res = _post_json(f"{base}/api/v1/sync/batch", payload, args.token)
            print(f"[{i+1}/{count}] batch accepted={res['accepted']} missing_audio={len(res['missing_audio_uuids'])} uuid={tx_uuid}")
            if tx_uuid in res.get("missing_audio_uuids", []):
                wav_bytes = _synth_wav_bytes(440.0 if mod == "AM" else 560.0, 1.5, seed=i)
                ares = _upload_audio(f"{base}/api/v1/sync/audio/{tx_uuid}?variant=denoised", wav_bytes, args.token)
                print(f"    audio uploaded bytes={ares['bytes']} sha256={ares['sha256'][:12]}…")
        except urllib.error.HTTPError as e:
            print(f"HTTP error {e.code}: {e.read().decode('utf-8', errors='replace')}", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Simulator error: {e}", file=sys.stderr)
            return 1

        if i + 1 < count:
            time.sleep(max(0.1, args.interval))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
