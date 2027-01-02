# Airwave Log Documentation

Self-hosted dual-RTL2832U radio logging, AI voice transcription, overland GPS correlation, Android Auto control, and ATAK Cursor-on-Target (CoT) integration for **UK, Europe, and North Africa**.

## Guides & References

- [Install Guide](install-guide.md) — Setting up the Android client, `.NET 10` Native AOT hub, Python reference server, Docker Compose, and virtual RTL2832U emulator.
- [Feature Overview](feature-overview.md) — Monitoring modes, dual-dongle roles, preset banks, web archive UI, Android Auto, and ATAK/Meshtastic integration.
- [Architecture](architecture.md) — System boundaries across C++20 DSP (`dsp-core`), Rust packet decoders (`rf-decoders-rs`), Android modules, and dual backends.
- [Hardware & Compliance](hardware-and-compliance.md) — Dongles, antennas, splitters, USB-PD wiring, Heltec V4 co-location, and regional receive-only guidance.
- [v1 Field Test Checklist](v1-field-test-checklist.md) — Step-by-step checks for first bench and overland testing once hardware arrives.
- [Benchmarks](benchmarks.md) — DSP, decoder, and server performance reference notes.
- [Ideas & Roadmap](ideas-and-roadmap.md) — Future SDR capabilities and planned enhancements.

## Links

- [GitHub Repository](https://github.com/gavin2n/airwave-log)
- [Issues](https://github.com/gavin2n/airwave-log/issues)
- [Discussions](https://github.com/gavin2n/airwave-log/discussions)
- [Security Advisories](https://github.com/gavin2n/airwave-log/security/advisories)
