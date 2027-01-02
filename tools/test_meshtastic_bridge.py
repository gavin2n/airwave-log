#!/usr/bin/env python3
"""Unit tests for tools/meshtastic_bridge.py."""
from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import meshtastic_bridge as mb  # noqa: E402


class TestMeshtasticBridge(unittest.TestCase):
    def test_truncate_utf8_respects_byte_budget(self) -> None:
        long_text = "A" * 180 + " éééééééééééééééé"
        out = mb.truncate_utf8(long_text, max_bytes=200)
        self.assertLessEqual(len(out.encode("utf-8")), 200)
        self.assertTrue(out.endswith("..."))

    def test_collect_alerts_filters_urgency_and_heltec_868(self) -> None:
        def fake_fetch(url: str, _token: str) -> dict:
            if "/transmissions" in url:
                return {
                    "items": [
                        {
                            "client_uuid": "tx-normal",
                            "freq_hz": 156800000,
                            "channel_label": "Ch 16",
                            "urgency": "NORMAL",
                            "transcript": "Routine radio check.",
                        },
                        {
                            "client_uuid": "tx-lora-self",
                            "freq_hz": 869525000,
                            "channel_label": "Close Call",
                            "urgency": "EMERGENCY",
                            "transcript": "Own Heltec V4 burst",
                        },
                        {
                            "client_uuid": "tx-mayday",
                            "freq_hz": 156800000,
                            "channel_label": "Marine Ch 16",
                            "urgency": "EMERGENCY",
                            "lat": 51.1234,
                            "lon": 1.3210,
                            "transcript": "Mayday relay south of Dover",
                        },
                    ]
                }
            return {
                "alerts": [
                    {
                        "source": "TPMS",
                        "target_id": "0xA1B2C3",
                        "distinct_locations": 3,
                        "observations": 5,
                        "last_seen_utc": "2026-12-27T12:00:00Z",
                    }
                ]
            }

        seen_tx: set[str] = set()
        seen_fol: set[str] = set()
        msgs = mb.collect_alerts(
            server_base="http://mock",
            token="",
            min_urgency="WATCH",
            exclude_eu_868=True,
            eu_range=mb.load_eu_868_range(),
            seen_tx=seen_tx,
            seen_followers=seen_fol,
            fetcher=fake_fetch,
        )
        self.assertEqual(len(msgs), 2)
        self.assertIn("[EMERGENCY] 156.800MHz Marine Ch 16", msgs[0])
        self.assertIn("[FOLLOWER] TPMS 0xA1B2C3", msgs[1])
        # Second poll deduplicates both alerts
        msgs2 = mb.collect_alerts(
            server_base="http://mock",
            token="",
            min_urgency="WATCH",
            exclude_eu_868=True,
            eu_range=mb.load_eu_868_range(),
            seen_tx=seen_tx,
            seen_followers=seen_fol,
            fetcher=fake_fetch,
        )
        self.assertEqual(msgs2, [])

    def test_http_webhook_transport(self) -> None:
        received: list[dict] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                received.append(json.loads(self.rfile.read(length).decode("utf-8")))
                self.send_response(200)
                self.end_headers()

            def log_message(self, _fmt: str, *_args: object) -> None:
                return

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.handle_request, daemon=True)
        t.start()
        try:
            mb.http_post_json(f"http://127.0.0.1:{port}/hook", {"text": "test alert", "channel_index": 1})
            t.join(timeout=3)
            self.assertEqual(len(received), 1)
            self.assertEqual(received[0]["text"], "test alert")
            self.assertEqual(received[0]["channel_index"], 1)
        finally:
            srv.server_close()

    def test_dispatch_retries_after_send_failure(self) -> None:
        from collections import OrderedDict

        def fake_fetch(url: str, _token: str) -> dict:
            if "/transmissions" in url:
                return {
                    "items": [
                        {
                            "client_uuid": "tx-retry-1",
                            "freq_hz": 156800000,
                            "channel_label": "Ch 16",
                            "urgency": "EMERGENCY",
                            "transcript": "Vessel taking on water",
                        }
                    ]
                }
            return {"alerts": []}

        seen_tx: OrderedDict[str, bool] = OrderedDict()
        seen_fol: OrderedDict[str, bool] = OrderedDict()
        attempts = 0
        delivered: list[str] = []

        def flaky_send(msg: str) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("serial timeout")
            delivered.append(msg)

        pending1 = mb.collect_pending_alerts("http://mock", "", "WATCH", True, mb.DEFAULT_EU_868_RANGE, seen_tx, seen_fol, fake_fetch)
        self.assertEqual(len(pending1), 1)
        mb.dispatch_alerts(pending1, flaky_send, seen_tx, seen_fol, min_interval=0.0, last_send=0.0, rate_limit=False)
        self.assertEqual(delivered, [])
        self.assertNotIn("tx-retry-1", seen_tx)

        pending2 = mb.collect_pending_alerts("http://mock", "", "WATCH", True, mb.DEFAULT_EU_868_RANGE, seen_tx, seen_fol, fake_fetch)
        self.assertEqual(len(pending2), 1)
        mb.dispatch_alerts(pending2, flaky_send, seen_tx, seen_fol, min_interval=0.0, last_send=0.0, rate_limit=False)
        self.assertEqual(len(delivered), 1)
        self.assertIn("tx-retry-1", seen_tx)

        pending3 = mb.collect_pending_alerts("http://mock", "", "WATCH", True, mb.DEFAULT_EU_868_RANGE, seen_tx, seen_fol, fake_fetch)
        self.assertEqual(pending3, [])

    def test_validate_http_url_rejects_bad_scheme(self) -> None:
        self.assertEqual(mb._validate_http_url("http://127.0.0.1:8765/", "--server"), "http://127.0.0.1:8765")
        with self.assertRaises(ValueError):
            mb._validate_http_url("file:///etc/passwd", "--server")
        with self.assertRaises(ValueError):
            mb._validate_http_url("ftp://example.com", "--webhook-url")


if __name__ == "__main__":
    unittest.main()
