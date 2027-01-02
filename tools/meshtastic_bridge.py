#!/usr/bin/env python3
"""Forward high-priority Airwave Log alerts to a Heltec V4 Meshtastic node.

Polls the Airwave Log Web Hub (.NET 10 Native AOT or FastAPI) for urgent
transmissions and follower alerts, filters out self-transmissions from a
co-located EU/UK 868/869 MHz Heltec V4 node, truncates payloads to <= 200 UTF-8
bytes so they fit in a single LoRa packet, and enforces a duty-cycle friendly
minimum interval between sends.

Examples:
  # Preview alerts without sending over LoRa:
  python3 tools/meshtastic_bridge.py --server http://127.0.0.1:8765 --transport dry-run --once

  # Send via USB-connected Heltec V4 (requires `pip install meshtastic`):
  python3 tools/meshtastic_bridge.py --server http://127.0.0.1:8765 --transport serial --port /dev/ttyUSB0

  # Send via Wi-Fi TCP Meshtastic interface on the Heltec V4:
  python3 tools/meshtastic_bridge.py --server http://127.0.0.1:8765 --transport tcp --host 192.168.4.1
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, MutableMapping

MAX_LORA_BYTES = 200
MAX_SEEN_CACHE = 2000
URGENCY_RANK = {"NORMAL": 0, "WATCH": 1, "EMERGENCY": 2}
DEFAULT_EU_868_RANGE = (867_800_000, 870_200_000)


def _validate_http_url(url: str, flag_name: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{flag_name} must be an absolute http:// or https:// URL: {url!r}")
    return url.strip().rstrip("/")


def _mark_seen(cache: Any, key: str, max_size: int = MAX_SEEN_CACHE) -> None:
    if isinstance(cache, OrderedDict):
        cache[key] = True
        cache.move_to_end(key)
        while len(cache) > max_size:
            cache.popitem(last=False)
    else:
        cache.add(key)


def truncate_utf8(text: str, max_bytes: int = MAX_LORA_BYTES) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    ellipsis = "..."
    budget = max(0, max_bytes - len(ellipsis))
    trimmed = raw[:budget].decode("utf-8", errors="ignore").rstrip()
    return trimmed + ellipsis


def is_excluded_freq(
    freq_hz: int,
    exclude_eu_868: bool = True,
    eu_range: tuple[int, int] = DEFAULT_EU_868_RANGE,
) -> bool:
    if exclude_eu_868 and eu_range[0] <= freq_hz <= eu_range[1]:
        return True
    return False


def format_tx_alert(tx: dict[str, Any]) -> str:
    urgency = str(tx.get("urgency") or "NORMAL").upper()
    freq_mhz = float(tx.get("freq_hz") or 0) / 1_000_000.0
    label = str(tx.get("channel_label") or tx.get("band") or "RF").strip()
    transcript = " ".join(str(tx.get("transcript") or "").split())
    prefix = f"[{urgency}] {freq_mhz:.3f}MHz {label}"
    loc = ""
    if tx.get("lat") is not None and tx.get("lon") is not None:
        loc = f" @{float(tx['lat']):.3f},{float(tx['lon']):.3f}"
    body = f" | {transcript}" if transcript else ""
    return truncate_utf8(prefix + loc + body)


def format_follower_alert(alert: dict[str, Any]) -> str:
    src = str(alert.get("source") or "TPMS")
    target = str(alert.get("target_id") or "unknown")
    locs = int(alert.get("distinct_locations") or 0)
    obs = int(alert.get("observations") or 0)
    return truncate_utf8(f"[FOLLOWER] {src} {target} seen {obs}x across {locs} waypoints")


def load_eu_868_range(preset_path: Path | None = None) -> tuple[int, int]:
    path = preset_path or (Path(__file__).resolve().parents[1] / "shared" / "presets" / "heltec_v4_exclusions.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        for band in data.get("exclusion_bands", []):
            if band.get("id") == "eu_uk_868_lora":
                return (int(band["min_hz"]), int(band["max_hz"]))
    except Exception:
        pass
    return DEFAULT_EU_868_RANGE


def http_get_json(url: str, token: str = "") -> dict[str, Any]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_post_json(url: str, payload: dict[str, Any], token: str = "") -> None:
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


def make_sender(args: argparse.Namespace) -> tuple[Callable[[str], None], Callable[[], None]]:
    if args.transport == "dry-run":
        def send_dry(msg: str) -> None:
            print(f"[meshtastic dry-run ch={args.channel_index} {len(msg.encode('utf-8'))}B] {msg}", flush=True)
        return send_dry, lambda: None

    if args.transport == "http":
        if not args.webhook_url:
            raise SystemExit("--webhook-url is required when --transport http")
        webhook_url = _validate_http_url(args.webhook_url, "--webhook-url")
        def send_http(msg: str) -> None:
            http_post_json(
                webhook_url,
                {"text": msg, "channel_index": args.channel_index},
                token=args.webhook_token,
            )
        return send_http, lambda: None

    # Lazy import optional meshtastic package only when hardware transport requested
    try:
        if args.transport == "serial":
            from meshtastic.serial_interface import SerialInterface  # type: ignore
            iface = SerialInterface(devPath=args.port)
        else:
            from meshtastic.tcp_interface import TCPInterface  # type: ignore
            iface = TCPInterface(hostname=args.host, portNumber=args.tcp_port)
    except ImportError as exc:
        raise SystemExit(
            f"Optional package 'meshtastic' is required for --transport {args.transport}. "
            "Install it with: pip install meshtastic"
        ) from exc

    def send_lora(msg: str) -> None:
        iface.sendText(msg, channelIndex=args.channel_index)

    def close_lora() -> None:
        try:
            iface.close()
        except Exception:
            pass

    return send_lora, close_lora


def collect_pending_alerts(
    server_base: str,
    token: str,
    min_urgency: str,
    exclude_eu_868: bool,
    eu_range: tuple[int, int],
    seen_tx: set[str] | MutableMapping[str, bool],
    seen_followers: set[str] | MutableMapping[str, bool],
    fetcher: Callable[[str, str], dict[str, Any]] = http_get_json,
) -> list[tuple[str, str, str]]:
    """Return (kind, key, message) tuples without marking deliverable alerts as seen."""
    pending: list[tuple[str, str, str]] = []
    threshold = URGENCY_RANK.get(min_urgency.upper(), 1)

    tx_resp = fetcher(f"{server_base}/api/v1/transmissions?limit=25", token)
    for tx in tx_resp.get("items", []):
        uid = str(tx.get("client_uuid") or tx.get("id") or "")
        if not uid or uid in seen_tx:
            continue
        freq_hz = int(tx.get("freq_hz") or 0)
        if is_excluded_freq(freq_hz, exclude_eu_868=exclude_eu_868, eu_range=eu_range):
            _mark_seen(seen_tx, uid)
            continue
        urgency = str(tx.get("urgency") or "NORMAL").upper()
        if URGENCY_RANK.get(urgency, 0) < threshold:
            _mark_seen(seen_tx, uid)
            continue
        pending.append(("tx", uid, format_tx_alert(tx)))

    try:
        fol_resp = fetcher(f"{server_base}/api/v1/analytics/followers", token)
        for alert in fol_resp.get("alerts", []):
            key = f"{alert.get('source')}:{alert.get('target_id')}:{alert.get('last_seen_utc')}"
            if key in seen_followers:
                continue
            pending.append(("follower", key, format_follower_alert(alert)))
    except Exception as exc:
        print(f"[meshtastic] follower poll skipped: {exc}", file=sys.stderr)

    return pending


def collect_alerts(
    server_base: str,
    token: str,
    min_urgency: str,
    exclude_eu_868: bool,
    eu_range: tuple[int, int],
    seen_tx: set[str] | MutableMapping[str, bool],
    seen_followers: set[str] | MutableMapping[str, bool],
    fetcher: Callable[[str, str], dict[str, Any]] = http_get_json,
) -> list[str]:
    pending = collect_pending_alerts(
        server_base=server_base,
        token=token,
        min_urgency=min_urgency,
        exclude_eu_868=exclude_eu_868,
        eu_range=eu_range,
        seen_tx=seen_tx,
        seen_followers=seen_followers,
        fetcher=fetcher,
    )
    messages: list[str] = []
    for kind, key, msg in pending:
        _mark_seen(seen_tx if kind == "tx" else seen_followers, key)
        messages.append(msg)
    return messages


def dispatch_alerts(
    pending: list[tuple[str, str, str]],
    send_fn: Callable[[str], None],
    seen_tx: set[str] | MutableMapping[str, bool],
    seen_followers: set[str] | MutableMapping[str, bool],
    min_interval: float,
    last_send: float,
    rate_limit: bool,
) -> float:
    for kind, key, msg in pending:
        if rate_limit and min_interval > 0:
            wait = min_interval - (time.monotonic() - last_send)
            if wait > 0:
                time.sleep(wait)
        try:
            send_fn(msg)
        except Exception as exc:
            print(f"[meshtastic] send error ({kind}:{key}): {exc}", file=sys.stderr)
            continue
        _mark_seen(seen_tx if kind == "tx" else seen_followers, key)
        last_send = time.monotonic()
    return last_send


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Airwave Log -> Heltec V4 Meshtastic Alert Bridge")
    parser.add_argument("--server", default="http://127.0.0.1:8765")
    parser.add_argument("--token", default=os.environ.get("AIRWAVE_API_TOKEN", ""))
    parser.add_argument("--transport", choices=("dry-run", "serial", "tcp", "http"), default="dry-run")
    parser.add_argument("--port", default="/dev/ttyUSB0", help="Serial device for Heltec V4")
    parser.add_argument("--host", default="192.168.4.1", help="TCP hostname/IP for Heltec V4")
    parser.add_argument("--tcp-port", type=int, default=4403)
    parser.add_argument("--webhook-url", default="")
    parser.add_argument("--webhook-token", default="")
    parser.add_argument("--channel-index", type=int, default=0)
    parser.add_argument("--min-urgency", choices=("NORMAL", "WATCH", "EMERGENCY"), default="WATCH")
    parser.add_argument("--no-exclude-eu-868", action="store_true", help="Do not suppress EU/UK 868/869 MHz hits")
    parser.add_argument("--min-interval", type=float, default=30.0, help="Min seconds between LoRa sends")
    parser.add_argument("--poll-seconds", type=float, default=10.0)
    parser.add_argument("--once", action="store_true", help="Run a single poll cycle and exit")
    args = parser.parse_args(argv)

    server_base = _validate_http_url(args.server, "--server")
    eu_range = load_eu_868_range()
    send_fn, close_fn = make_sender(args)
    seen_tx: OrderedDict[str, bool] = OrderedDict()
    seen_followers: OrderedDict[str, bool] = OrderedDict()
    last_send = 0.0

    try:
        while True:
            try:
                pending = collect_pending_alerts(
                    server_base=server_base,
                    token=args.token,
                    min_urgency=args.min_urgency,
                    exclude_eu_868=not args.no_exclude_eu_868,
                    eu_range=eu_range,
                    seen_tx=seen_tx,
                    seen_followers=seen_followers,
                )
                last_send = dispatch_alerts(
                    pending=pending,
                    send_fn=send_fn,
                    seen_tx=seen_tx,
                    seen_followers=seen_followers,
                    min_interval=args.min_interval,
                    last_send=last_send,
                    rate_limit=not args.once,
                )
            except Exception as exc:
                print(f"[meshtastic] poll error: {exc}", file=sys.stderr)

            if args.once:
                return 0
            time.sleep(max(1.0, args.poll_seconds))
    except KeyboardInterrupt:
        return 0
    finally:
        close_fn()


if __name__ == "__main__":
    raise SystemExit(main())
