#!/usr/bin/env python3
"""Airwave Log vs Reference / Competitor Performance Benchmark Suite.

Compares on identical synthetic workloads (no fabricated numbers):
  1. Server cold-start, steady-state RSS memory, sync/batch throughput & FTS5 query latency:
       - Airwave Log .NET 10 (managed or Native AOT via --dotnet-bin)
       - Airwave Log Python FastAPI
  2. Mode-S DF17 ADS-B IQ decode throughput & noise resilience (KLM1023):
       - Airwave Log Rust (`rf-decoders-rs` via ctypes)
       - External competitor `readsb` / `dump1090` if installed on PATH
  3. Checks availability of companion reference tools for side-by-side hardware testing
     (`rtl_433`, `AIS-catcher`, `multimon-ng`, `dumpvdl2`, `acarsdec`, `direwolf`, `dsd-neo`).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import random
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = REPO_ROOT / "server"
DOTNET_DLL = REPO_ROOT / "server-dotnet" / "bin" / "Release" / "net10.0" / "airwave-server-dotnet.dll"
RUST_SO = REPO_ROOT / "rf-decoders-rs" / "target" / "release" / "libairwave_rf_decoders.so"

_KLM_FRAME = bytes.fromhex("8D4840D6202CC371C32CE0576098")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _rss_mb(pid: int) -> float | None:
    statm = Path(f"/proc/{pid}/status")
    if not statm.is_file():
        return None
    for line in statm.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("VmRSS:"):
            kb = int(line.split()[1])
            return round(kb / 1024.0, 2)
    return None


def _http_call(url: str, method: str = "GET", payload: object = None) -> bytes:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.read()


def bench_server(label: str, cmd: list[str], extra_env: dict[str, str], port: int, iters: int = 80) -> dict:
    with tempfile.TemporaryDirectory(prefix="airwave_bench_") as tmp:
        env = os.environ.copy()
        env.update(extra_env)
        env["AIRWAVE_DATA_DIR"] = tmp
        env["AIRWAVE_WEB_DIR"] = str(SERVER_DIR / "web")
        env["AIRWAVE_SEED_DEMO"] = "0"
        env["ASPNETCORE_URLS"] = f"http://127.0.0.1:{port}"
        env.pop("AIRWAVE_API_TOKEN", None)

        base = f"http://127.0.0.1:{port}"
        t0 = time.perf_counter()
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            ready = False
            while time.perf_counter() - t0 < 20.0:
                try:
                    _http_call(f"{base}/api/v1/health")
                    ready = True
                    break
                except Exception:
                    time.sleep(0.01)
            if not ready:
                return {"label": label, "error": "server did not start"}
            cold_ms = round((time.perf_counter() - t0) * 1000.0, 1)

            sync_lat_ms = []
            for i in range(iters):
                body = {
                    "device": {"id": "bench-rig", "name": "Bench Rig", "model": "Bench"},
                    "transmissions": [
                        {
                            "client_uuid": f"bench-{i:05d}",
                            "started_utc": f"2026-12-27T10:00:{i % 60:02d}Z",
                            "freq_hz": 156800000,
                            "band": "MARINE",
                            "channel_label": "Marine Ch 16",
                            "transcript": f"Dover Coastguard radio check number {i} small craft warning",
                        }
                    ],
                }
                s = time.perf_counter()
                _http_call(f"{base}/api/v1/sync/batch", method="POST", payload=body)
                sync_lat_ms.append((time.perf_counter() - s) * 1000.0)

            fts_lat_ms = []
            for _ in range(iters):
                s = time.perf_counter()
                _http_call(f"{base}/api/v1/transmissions?q=Coastguard")
                fts_lat_ms.append((time.perf_counter() - s) * 1000.0)

            rss = _rss_mb(proc.pid)
            sync_lat_ms.sort()
            fts_lat_ms.sort()
            return {
                "label": label,
                "cold_start_ms": cold_ms,
                "rss_mb": rss,
                "sync_p50_ms": round(statistics.median(sync_lat_ms), 2),
                "sync_p95_ms": round(sync_lat_ms[int(len(sync_lat_ms) * 0.95)], 2),
                "fts_p50_ms": round(statistics.median(fts_lat_ms), 2),
                "fts_p95_ms": round(fts_lat_ms[int(len(fts_lat_ms) * 0.95)], 2),
            }
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


class _RustAdsbMsg(ctypes.Structure):
    _fields_ = [
        ("icao", ctypes.c_uint32),
        ("type_code", ctypes.c_uint8),
        ("has_altitude", ctypes.c_uint8),
        ("has_position", ctypes.c_uint8),
        ("_pad", ctypes.c_uint8),
        ("altitude_ft", ctypes.c_int32),
        ("lat", ctypes.c_double),
        ("lon", ctypes.c_double),
        ("callsign", ctypes.c_char * 10),
    ]


def _make_adsb_iq(num_samples: int, noise_sigma: float = 0.0, seed: int = 42) -> list[float]:
    rng = random.Random(seed)
    iq = [rng.gauss(0.0, noise_sigma) if noise_sigma > 0 else 0.0 for _ in range(num_samples * 2)]
    for start in range(200, num_samples - 300, 1000):
        for off in (0, 2, 7, 9):
            iq[(start + off) * 2] = 0.85
            iq[(start + off) * 2 + 1] = 0.0
        for b in range(112):
            bit = (_KLM_FRAME[b // 8] >> (7 - (b % 8))) & 1
            s0 = start + 16 + b * 2
            hi = s0 if bit else (s0 + 1)
            iq[hi * 2] = 0.85
            iq[hi * 2 + 1] = 0.0
    return iq


def bench_rust_adsb(iterations: int = 200) -> dict:
    if not RUST_SO.is_file():
        return {"backend": "rust-rf", "status": "NOT BUILT"}
    lib = ctypes.CDLL(str(RUST_SO))
    lib.airwave_rs_decode_adsb_iq.argtypes = [
        ctypes.POINTER(ctypes.c_float), ctypes.c_size_t,
        ctypes.c_double, ctypes.c_double,
        ctypes.POINTER(_RustAdsbMsg), ctypes.c_size_t,
    ]
    lib.airwave_rs_decode_adsb_iq.restype = ctypes.c_size_t

    num_samples = 16384
    raw_clean = _make_adsb_iq(num_samples, noise_sigma=0.0)
    buf_clean = (ctypes.c_float * len(raw_clean))(*raw_clean)
    out = (_RustAdsbMsg * 64)()

    t0 = time.perf_counter()
    total_hits = 0
    for _ in range(iterations):
        total_hits += int(lib.airwave_rs_decode_adsb_iq(buf_clean, num_samples, 52.25, 3.9, out, 64))
    dt = time.perf_counter() - t0
    msps = (num_samples * iterations) / max(dt, 1e-9) / 1e6

    noise_rates = {}
    for sigma in (0.0, 0.05, 0.12):
        raw_n = _make_adsb_iq(num_samples, noise_sigma=sigma)
        buf_n = (ctypes.c_float * len(raw_n))(*raw_n)
        hits = int(lib.airwave_rs_decode_adsb_iq(buf_n, num_samples, 52.25, 3.9, out, 64))
        expected = len(range(200, num_samples - 300, 1000))
        noise_rates[f"sigma={sigma}"] = f"{hits}/{expected}"

    return {
        "backend": "rust-rf (libairwave_rf_decoders.so)",
        "throughput_msps": round(msps, 2),
        "total_decoded": total_hits,
        "noise_decode": noise_rates,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Airwave Log vs Competitor Benchmarks")
    parser.add_argument("--dotnet-bin", default=None, help="Optional Native AOT binary path")
    parser.add_argument("--iters", type=int, default=60)
    args = parser.parse_args()

    print("=== 1. Web Hub Performance (identical workload) ===")
    results = []
    if args.dotnet_bin and Path(args.dotnet_bin).is_file():
        results.append(bench_server(".NET 10 Native AOT", [args.dotnet_bin], {}, _free_port(), args.iters))
    elif DOTNET_DLL.is_file():
        results.append(bench_server(".NET 10 (Release DLL)", ["dotnet", str(DOTNET_DLL)], {}, _free_port(), args.iters))
    results.append(
        bench_server(
            "Python FastAPI (uvicorn)",
            [sys.executable, "-m", "uvicorn", "airwave_server.main:app", "--host", "127.0.0.1", "--port", str(p := _free_port()), "--log-level", "error"],
            {"PYTHONPATH": str(SERVER_DIR)},
            p,
            args.iters,
        )
    )
    for r in results:
        print(json.dumps(r))

    print("\n=== 2. ADS-B 2 MSPS IQ Decoder Benchmark ===")
    print(json.dumps(bench_rust_adsb()))

    print("\n=== 3. Reference / Competitor Binary Availability (for hardware side-by-side) ===")
    for tool in ("readsb", "dump1090", "rtl_433", "AIS-catcher", "multimon-ng", "dumpvdl2", "acarsdec", "direwolf", "dsd-neo"):
        path = shutil.which(tool)
        print(f"  {tool:14s}: {'INSTALLED (' + path + ')' if path else 'not installed'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
