#!/usr/bin/env python3
"""Forward stdout lines from GPL/external SDR sidecars into Airwave Log's HTTP ingest API.

Supported modes:
  - rtl433: pipes `rtl_433 -F json` -> POST /api/v1/ingest/rtl433
  - ais:    pipes `!AIVDM` NMEA lines (e.g. from AIS-catcher) -> POST /api/v1/ingest/ais
  - acars:  pipes `acarsdec -j` / `dumpvdl2 --output decoded:json` -> POST /api/v1/ingest/acars

Example:
  rtl_433 -f 433.92M -F json | python3 tools/sidecar_bridge.py --mode rtl433 --server http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"--server must be an absolute http:// or https:// URL: {url!r}")
    return url.strip().rstrip("/")


def post_json(url: str, payload: object, token: str = "") -> None:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()


def main() -> int:
    parser = argparse.ArgumentParser(description="Airwave Log Sidecar JSON/NMEA Ingest Bridge")
    parser.add_argument("--mode", choices=("rtl433", "ais", "acars"), required=True)
    parser.add_argument("--server", default="http://127.0.0.1:8765")
    parser.add_argument("--token", default=os.environ.get("AIRWAVE_API_TOKEN", ""))
    parser.add_argument("--trip-id", default="")
    args = parser.parse_args()

    base = _validate_http_url(args.server)
    qs = f"?{urllib.parse.urlencode({'trip_id': args.trip_id})}" if args.trip_id else ""
    forwarded = 0

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            if args.mode == "rtl433":
                obj = json.loads(line)
                if not isinstance(obj, (dict, list)):
                    raise ValueError("Expected JSON object or array")
                post_json(f"{base}/api/v1/ingest/rtl433{qs}", obj, args.token)
            elif args.mode == "acars":
                obj = json.loads(line)
                if not isinstance(obj, (dict, list)):
                    raise ValueError("Expected JSON object or array")
                post_json(f"{base}/api/v1/ingest/acars{qs}", obj, args.token)
            elif args.mode == "ais":
                if not line.startswith("!"):
                    continue
                payload = {"sentences": [line]}
                if args.trip_id:
                    payload["trip_id"] = args.trip_id
                post_json(f"{base}/api/v1/ingest/ais", payload, args.token)
            forwarded += 1
        except Exception as exc:
            print(f"[bridge] skipped line: {exc}", file=sys.stderr)

    print(f"[bridge] forwarded {forwarded} {args.mode} event(s)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
