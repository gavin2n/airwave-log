# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in **Airwave Log**, please **do not** open a public GitHub issue.

Instead, report it privately using GitHub's Private Vulnerability Reporting:

- https://github.com/gavin2n/airwave-log/security/advisories/new

Please include as much of the following as possible:

- Affected component (e.g. `dsp-core`, `rf-decoders-rs`, `android`, `server-dotnet`, `server`, or `tools`)
- Steps to reproduce or a minimal proof of concept
- Potential impact and suggested remediation (if known)

## Supported Versions

Security fixes are applied to the latest commit on the `main` branch.

## Scope Notes

- Self-hosted hubs are intended to run on a trusted LAN, loopback, or VPN (e.g. Tailscale) with `AIRWAVE_API_TOKEN` configured whenever exposed beyond loopback.
- Radio packet decoders (`rf-decoders-rs` and `dsp-core`) parse untrusted over-the-air frames; memory-safety, parser crash, or FFI boundary bugs are always in scope.
