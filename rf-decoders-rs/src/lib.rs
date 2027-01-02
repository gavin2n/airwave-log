//! Memory-safe decoders for untrusted over-the-air RF binary frames.
//!
//! Covers Mode-S DF17 ADS-B, AX.25 / APRS position frames, and Marine AIS 6-bit payloads,
//! with zero unsafe code in the parsers themselves and a small C ABI layer in `ffi.rs`
//! so C++20 `dsp-core` and Android NDK can plug this in behind `IAdsbDecoderBackend`.

pub mod adsb;
pub mod ais;
pub mod aprs;
pub mod ffi;
