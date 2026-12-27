#!/usr/bin/env python3
"""Integration tests verifying C++20 airwave_dsp_core against tools/virtual_rtltcp.py."""
from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PROBE = REPO_ROOT / "dsp-core" / "build" / "airwave_rtltcp_probe"

sys.path.insert(0, str(REPO_ROOT / "tools"))
from virtual_rtltcp import VirtualRtlDongleServer  # noqa: E402


class VirtualRtlTcpIntegrationTest(unittest.TestCase):
    stick1: VirtualRtlDongleServer
    stick2_cal: VirtualRtlDongleServer
    stick2_live: VirtualRtlDongleServer

    @classmethod
    def setUpClass(cls) -> None:
        if not PROBE.is_file():
            raise RuntimeError(f"Build {PROBE} first via cmake --build dsp-core/build")

        cls.stick1 = VirtualRtlDongleServer(
            name="test-stick1", host="127.0.0.1", port=0, is_hunter_stick=False, fast=True
        )
        cls.stick1.start_background()

        # Baseline Stick #2 (RFI spurs only, Close Call OFF) for mask calibration
        cls.stick2_cal = VirtualRtlDongleServer(
            name="test-stick2-cal",
            host="127.0.0.1",
            port=0,
            is_hunter_stick=True,
            fast=True,
            close_call_period=999.0,
            close_call_always=False,
        )
        cls.stick2_cal.start_background()

        # Live Stick #2 (RFI spurs + Close Call pop-up ON)
        cls.stick2_live = VirtualRtlDongleServer(
            name="test-stick2-live",
            host="127.0.0.1",
            port=0,
            is_hunter_stick=True,
            fast=True,
            close_call_always=True,
        )
        cls.stick2_live.start_background()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.stick1.stop()
        cls.stick2_cal.stop()
        cls.stick2_live.stop()

    def _run_probe(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(PROBE), *args], capture_output=True, text=True, timeout=15, check=False
        )

    def test_01_marine_ch16_spectrum_and_nfm_demod(self) -> None:
        spec = self._run_probe(
            "--port", str(self.stick1.bound_port),
            "--freq", "156800000", "--rate", "2048000", "--mode", "spectrum",
        )
        self.assertEqual(spec.returncode, 0, spec.stderr)
        m = re.search(r"freq_hz=(\d+)", spec.stdout)
        self.assertIsNotNone(m, spec.stdout)
        self.assertLessEqual(abs(int(m.group(1)) - 156_800_000), 5000)

        nfm = self._run_probe(
            "--port", str(self.stick1.bound_port),
            "--freq", "156800000", "--target", "156800000", "--rate", "2048000", "--mode", "nfm",
        )
        self.assertEqual(nfm.returncode, 0, f"{nfm.stdout} {nfm.stderr}")

    def test_02_airband_guard_spectrum_peak(self) -> None:
        spec = self._run_probe(
            "--port", str(self.stick1.bound_port),
            "--freq", "121500000", "--rate", "2048000", "--mode", "spectrum",
        )
        self.assertEqual(spec.returncode, 0, spec.stderr)
        m = re.search(r"freq_hz=(\d+)", spec.stdout)
        self.assertIsNotNone(m, spec.stdout)
        self.assertLessEqual(abs(int(m.group(1)) - 121_500_000), 5000)

    def test_03_rfi_mask_and_close_call_detection(self) -> None:
        res = self._run_probe(
            "--port", str(self.stick2_live.bound_port),
            "--cal-port", str(self.stick2_cal.bound_port),
            "--freq", "446100000", "--rate", "2048000", "--mode", "closecall",
        )
        self.assertEqual(res.returncode, 0, f"{res.stdout} {res.stderr}")
        lines = {ln.split()[0]: ln for ln in res.stdout.strip().splitlines()}
        masked_freqs = [int(x) for x in lines["MASKED"].split()[2:]]
        hit_freqs = [int(x) for x in lines["HITS"].split()[2:]]

        # Vehicle LED spur at 446.048 MHz must be masked out.
        self.assertTrue(
            any(abs(f - 446_048_000) <= 10_000 for f in masked_freqs),
            f"Expected 446.048 MHz spur in masked list: {masked_freqs}",
        )
        self.assertFalse(
            any(abs(f - 446_048_000) <= 15_000 for f in hit_freqs),
            f"Masked spur should not trigger Close Call: {hit_freqs}",
        )
        # Close Call pop-up at 446.15625 MHz must be detected.
        self.assertTrue(
            any(abs(f - 446_156_250) <= 15_000 for f in hit_freqs),
            f"Expected 446.15625 MHz Close Call hit: {hit_freqs}",
        )

    def test_04_adsb_1090mhz_df17_klm1023_decode(self) -> None:
        res = self._run_probe(
            "--port", str(self.stick2_live.bound_port),
            "--freq", "1090000000", "--rate", "2000000", "--mode", "adsb",
        )
        self.assertEqual(res.returncode, 0, f"{res.stdout} {res.stderr}")
        self.assertIn("icao=4840D6", res.stdout)
        self.assertIn("callsign=KLM1023", res.stdout)


if __name__ == "__main__":
    unittest.main()
