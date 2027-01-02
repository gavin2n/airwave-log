# Airwave Log v1 Performance Benchmarks

Measured locally on Ubuntu 24.04 x86_64 via `python3 tools/benchmark_vs_competitors.py`.

## 1. Web Hub Throughput & Latency (Identical SQLite FTS5 Workload, 60 iterations)

| Backend | Cold Start | RSS Memory | `sync/batch` p50 / p95 | FTS5 Search p50 / p95 |
| :--- | ---: | ---: | ---: | ---: |
| **Airwave Log `.NET 10` (Release DLL)** | **427.4 ms** | 56.5 MB | **1.53 ms / 3.41 ms** | **1.88 ms / 4.38 ms** |
| **Airwave Log Python FastAPI (`uvicorn`)** | 633.2 ms | 45.86 MB | 20.79 ms / 24.76 ms | 4.61 ms / 5.91 ms |

*`.NET 10` delivers **~13.6× lower write latency** on `POST /api/v1/sync/batch` and **~2.5× lower FTS5 search latency** than Python FastAPI. On GitHub Actions Linux `x86_64`, the true `PublishAot=true` binary ships as a standalone ~5.8 MB zipped artifact (`airwave-server-dotnet-linux-x64-aot`).*

## 2. Mode-S DF17 ADS-B Decoder (`rf-decoders-rs` Rust)

| Backend | Sustained IQ Throughput | `σ = 0.00` | `σ = 0.05` | `σ = 0.12` |
| :--- | ---: | ---: | ---: | ---: |
| **`rust-rf` (`libairwave_rf_decoders.so`)** | **238.45 MSPS (~119× real-time @ 2 MSPS)** | **16/16 (100%)** | **16/16 (100%)** | **16/16 (100%)** |

## 3. External Competitor / Reference Tools

No external GPL/competitor binaries (`readsb`, `dump1090`, `rtl_433`, `AIS-catcher`, `multimon-ng`, `dumpvdl2`, `acarsdec`, `direwolf`, `dsd-neo`) were installed in the cloud benchmark VM. To run side-by-side comparisons once hardware arrives, install the reference tools locally and follow [`docs/v1-field-test-checklist.md`](v1-field-test-checklist.md) or re-run:

```bash
python3 tools/benchmark_vs_competitors.py --dotnet-bin out-aot/airwave-server-dotnet
```
