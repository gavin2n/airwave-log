#!/usr/bin/env python3
"""Virtual Dual RTL2832U (rtl_tcp) Server for Airwave Log.

Emulates two RTL2832U + R820T2 dongles over the exact rtl_tcp TCP wire protocol:
  - 12-byte RTL0 header on connect (magic="RTL0", tuner_type=5, gain_count=29)
  - 5-byte big-endian command frames (0x01 freq, 0x02 rate, 0x03 gain_mode,
    0x04 gain, 0x05 ppm, 0x08 agc_mode)
  - Raw unsigned 8-bit interleaved .cu8 IQ sample stream

Supports both:
  1. Tunable synthetic RF world: AM/NFM voice carriers, permanent vehicle RFI
     spurs (Stick #2), periodic Close Call pop-up transmitter (Stick #2), and
     genuine 1090 MHz Mode-S DF17 ADS-B PPM frames (KLM1023 + 38,000 ft position).
  2. Real recorded .cu8 IQ file replay via --cu8-file (looped seamlessly).
"""
from __future__ import annotations

import argparse
import math
import random
import socket
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# Precomputed 4096-entry trig table for fast pure-Python IQ synthesis.
_LUT_SIZE = 4096
_LUT_MASK = _LUT_SIZE - 1
_COS_LUT = [math.cos(2.0 * math.pi * i / _LUT_SIZE) for i in range(_LUT_SIZE)]
_SIN_LUT = [math.sin(2.0 * math.pi * i / _LUT_SIZE) for i in range(_LUT_SIZE)]

_BLOCK_SAMPLES = 16384  # 32 KB per pre-rendered chunk

# Real standard Mode-S DF17 frames (CRC-24 verified).
_ADSB_FRAMES = [
    bytes.fromhex("8D4840D6202CC371C32CE0576098"),  # ICAO 4840D6, callsign KLM1023
    bytes.fromhex("8D40621D58C382D690C8AC2863A7"),  # ICAO 40621D, 38,000 ft near UK
]

# Virtual voice emitters: (freq_hz, mod, amplitude, tone_hz, label)
_VOICE_EMITTERS = [
    (156_800_000, "NFM", 0.42, 900.0, "Marine Ch 16 Distress/Hailing"),
    (156_375_000, "NFM", 0.34, 650.0, "Marine Ch 67 UK Coastguard"),
    (121_500_000, "AM", 0.40, 1000.0, "Aviation Guard Emergency"),
    (124_600_000, "AM", 0.34, 750.0, "London Information (S)"),
    (446_093_750, "NFM", 0.42, 850.0, "PMR446 Ch 8 (Calling)"),
    (27_185_000, "NFM", 0.32, 700.0, "CEPT CB Ch 19 Road/Truckers"),
]

# Vehicle RFI spurs (always ON on Stick #2 for RFI Calibration Wizard testing).
_RFI_SPURS = [
    (446_048_000, 0.32, "LED lightbar DC-DC spur"),
    (145_125_000, 0.30, "Alternator/charger spur"),
]

# Desert Close Call pop-up emitter (Stick #2).
_CLOSE_CALL_EMITTER = (446_156_250, "NFM", 0.46, 1100.0, "Close Call Pop-Up Convoy")


@dataclass
class TunerState:
    center_freq_hz: int = 156_800_000
    sample_rate_hz: int = 2_048_000
    gain_manual: bool = False
    gain_tenths_db: int = 0
    ppm_offset: int = 0
    agc_enabled: bool = False
    version: int = 1
    lock: threading.Lock = field(default_factory=threading.Lock)


def _clamp_u8(val: float) -> int:
    iv = int(round(val * 127.5 + 127.5))
    if iv < 0:
        return 0
    if iv > 255:
        return 255
    return iv


def _embed_adsb_frame(buf: bytearray, start_sample: int, frame: bytes) -> None:
    """Embed a 112-bit Mode-S DF17 PPM frame at 2 MSPS into an interleaved .cu8 buffer."""
    # Preamble pulses at sample offsets 0, 2, 7, 9 (0, 1.0, 3.5, 4.5 us)
    def set_high(idx: int) -> None:
        buf[idx * 2] = 228
        buf[idx * 2 + 1] = 128

    def set_low(idx: int) -> None:
        buf[idx * 2] = 128
        buf[idx * 2 + 1] = 128

    for k in range(16 + 224):
        set_low(start_sample + k)
    for off in (0, 2, 7, 9):
        set_high(start_sample + off)

    # 112 Manchester-encoded bits (2 samples per bit: 1 = high/low, 0 = low/high)
    for b in range(112):
        bit = (frame[b // 8] >> (7 - (b % 8))) & 1
        s0 = start_sample + 16 + b * 2
        if bit:
            set_high(s0)
            set_low(s0 + 1)
        else:
            set_low(s0)
            set_high(s0 + 1)


def render_rf_block(
    center_freq_hz: int,
    sample_rate_hz: int,
    is_hunter_stick: bool,
    close_call_active: bool,
    num_samples: int = _BLOCK_SAMPLES,
) -> bytes:
    """Render an interleaved .cu8 IQ block for the current tuner configuration."""
    half_bw = sample_rate_hz * 0.48
    buf = bytearray(num_samples * 2)

    # Special clean baseband for 1090 MHz ADS-B Mode-S PPM frames.
    if abs(center_freq_hz - 1_090_000_000) <= 500_000:
        for i in range(num_samples * 2):
            buf[i] = 128
        # Embed both DF17 frames repeatedly so any block read captures KLM1023 cleanly.
        for offset in (200, 1200, 4200, 5200, 8200, 9200, 12200, 13200):
            if offset + 260 < num_samples:
                frame = _ADSB_FRAMES[0 if (offset // 1000) % 2 == 0 else 1]
                _embed_adsb_frame(buf, offset, frame)
        return bytes(buf)

    active_voice = []
    for freq_hz, mod, amp, tone_hz, _label in _VOICE_EMITTERS:
        offset_hz = freq_hz - center_freq_hz
        if abs(offset_hz) <= half_bw:
            active_voice.append((offset_hz, mod, amp, tone_hz))

    active_spurs = []
    if is_hunter_stick:
        for freq_hz, amp, _label in _RFI_SPURS:
            offset_hz = freq_hz - center_freq_hz
            if abs(offset_hz) <= half_bw:
                active_spurs.append((offset_hz, amp))
        if close_call_active:
            cc_freq, cc_mod, cc_amp, cc_tone, _ = _CLOSE_CALL_EMITTER
            offset_hz = cc_freq - center_freq_hz
            if abs(offset_hz) <= half_bw:
                active_voice.append((offset_hz, cc_mod, cc_amp, cc_tone))

    # Build lightweight reproducible noise floor (~ -45 dBFS per sample -> ~ -75 dBFS FFT floor)
    rng = random.Random(1337)
    noise_i = [rng.uniform(-0.02, 0.02) for _ in range(num_samples)]
    noise_q = [rng.uniform(-0.02, 0.02) for _ in range(num_samples)]

    acc_i = noise_i
    acc_q = noise_q
    inv_sr = 1.0 / max(1, sample_rate_hz)

    # Add unmodulated vehicle RFI spurs
    for offset_hz, amp in active_spurs:
        step = offset_hz * inv_sr * _LUT_SIZE
        phase = 0.0
        for i in range(num_samples):
            idx = int(phase) & _LUT_MASK
            acc_i[i] += amp * _COS_LUT[idx]
            acc_q[i] += amp * _SIN_LUT[idx]
            phase += step

    # Add modulated AM / NFM voice carriers
    for offset_hz, mod, amp, tone_hz in active_voice:
        c_step = offset_hz * inv_sr * _LUT_SIZE
        t_step = tone_hz * inv_sr * _LUT_SIZE
        c_phase = 0.0
        t_phase = 0.0
        if mod == "AM":
            for i in range(num_samples):
                ti = int(t_phase) & _LUT_MASK
                ci = int(c_phase) & _LUT_MASK
                env = amp * (0.55 + 0.42 * _SIN_LUT[ti])
                acc_i[i] += env * _COS_LUT[ci]
                acc_q[i] += env * _SIN_LUT[ci]
                c_phase += c_step
                t_phase += t_step
        else:
            # NFM with +/-3.0 kHz peak deviation
            dev_step = 3000.0 * inv_sr * _LUT_SIZE
            for i in range(num_samples):
                ti = int(t_phase) & _LUT_MASK
                ci = int(c_phase) & _LUT_MASK
                acc_i[i] += amp * _COS_LUT[ci]
                acc_q[i] += amp * _SIN_LUT[ci]
                c_phase += c_step + dev_step * _SIN_LUT[ti]
                t_phase += t_step

    for i in range(num_samples):
        buf[i * 2] = _clamp_u8(acc_i[i])
        buf[i * 2 + 1] = _clamp_u8(acc_q[i])
    return bytes(buf)


def _recv_exact(sock: socket.socket, n: int) -> Optional[bytes]:
    out = bytearray()
    while len(out) < n:
        try:
            chunk = sock.recv(n - len(out))
        except OSError:
            return None
        if not chunk:
            return None
        out.extend(chunk)
    return bytes(out)


class VirtualRtlDongleServer:
    def __init__(
        self,
        name: str,
        host: str,
        port: int,
        is_hunter_stick: bool = False,
        cu8_file: Optional[Path] = None,
        fast: bool = False,
        close_call_period: float = 6.0,
        close_call_always: bool = False,
        default_freq_hz: int = 156_800_000,
    ) -> None:
        self.name = name
        self.host = host
        self.port = port
        self.is_hunter_stick = is_hunter_stick
        self.cu8_file = cu8_file
        self.fast = fast
        self.close_call_period = max(0.5, close_call_period)
        self.close_call_always = close_call_always
        self.default_freq_hz = default_freq_hz
        self._stop_event = threading.Event()
        self._sock: Optional[socket.socket] = None
        self.bound_port = port

    def start_background(self) -> threading.Thread:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.host, self.port))
        srv.listen(4)
        srv.settimeout(0.5)
        self._sock = srv
        self.bound_port = srv.getsockname()[1]
        t = threading.Thread(target=self._serve_loop, name=f"rtl-{self.name}", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass

    def _serve_loop(self) -> None:
        assert self._sock is not None
        while not self._stop_event.is_set():
            try:
                cli, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(
                target=self._handle_client, args=(cli, addr), daemon=True
            ).start()

    def _handle_client(self, cli: socket.socket, addr: tuple) -> None:
        state = TunerState(center_freq_hz=self.default_freq_hz)
        stop_client = threading.Event()
        try:
            # 12-byte RTL0 handshake: magic + tuner_type (5=R820T/R820T2) + gain_count (29)
            header = b"RTL0" + struct.pack(">II", 5, 29)
            cli.sendall(header)
        except OSError:
            cli.close()
            return

        def cmd_reader() -> None:
            while not stop_client.is_set() and not self._stop_event.is_set():
                pkt = _recv_exact(cli, 5)
                if pkt is None:
                    stop_client.set()
                    break
                cmd = pkt[0]
                param = struct.unpack(">I", pkt[1:5])[0]
                with state.lock:
                    if cmd == 0x01:
                        state.center_freq_hz = param
                        state.version += 1
                    elif cmd == 0x02:
                        state.sample_rate_hz = max(225_001, min(3_200_000, param))
                        state.version += 1
                    elif cmd == 0x03:
                        state.gain_manual = param != 0
                    elif cmd == 0x04:
                        state.gain_tenths_db = param
                    elif cmd == 0x05:
                        state.ppm_offset = struct.unpack(">i", pkt[1:5])[0]
                    elif cmd == 0x08:
                        state.agc_enabled = param != 0

        reader = threading.Thread(target=cmd_reader, daemon=True)
        reader.start()

        cu8_fh = None
        if self.cu8_file and self.cu8_file.is_file():
            cu8_fh = self.cu8_file.open("rb")

        cached_ver = -1
        cached_cc: Optional[bool] = None
        cached_block = b""
        started = time.monotonic()

        try:
            while not stop_client.is_set() and not self._stop_event.is_set():
                with state.lock:
                    freq = state.center_freq_hz
                    rate = state.sample_rate_hz
                    ver = state.version

                if cu8_fh is not None:
                    chunk = cu8_fh.read(_BLOCK_SAMPLES * 2)
                    if not chunk:
                        cu8_fh.seek(0)
                        chunk = cu8_fh.read(_BLOCK_SAMPLES * 2)
                    if not chunk:
                        break
                    cached_block = chunk
                else:
                    if self.close_call_always:
                        cc_on = True
                    else:
                        elapsed = time.monotonic() - started
                        cc_on = (int(elapsed / self.close_call_period) % 2) == 1
                    if ver != cached_ver or cc_on != cached_cc:
                        cached_block = render_rf_block(
                            center_freq_hz=freq,
                            sample_rate_hz=rate,
                            is_hunter_stick=self.is_hunter_stick,
                            close_call_active=cc_on,
                            num_samples=_BLOCK_SAMPLES,
                        )
                        cached_ver = ver
                        cached_cc = cc_on

                t0 = time.monotonic()
                cli.sendall(cached_block)
                if not self.fast:
                    samples_sent = len(cached_block) / 2.0
                    target_dt = samples_sent / max(1, rate)
                    rem = target_dt - (time.monotonic() - t0)
                    if rem > 0.001:
                        time.sleep(min(rem, 0.05))
        except OSError:
            pass
        finally:
            stop_client.set()
            if cu8_fh is not None:
                cu8_fh.close()
            try:
                cli.close()
            except OSError:
                pass
            _ = addr


def main() -> int:
    parser = argparse.ArgumentParser(description="Virtual Dual RTL2832U (rtl_tcp) Emulator")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (use 0.0.0.0 for LAN tablets)")
    parser.add_argument("--port1", type=int, default=1234, help="Stick #1 (Voice) TCP port")
    parser.add_argument("--port2", type=int, default=1235, help="Stick #2 (Hunter/ADS-B/RFI) TCP port")
    parser.add_argument("--single", action="store_true", help="Run only Stick #1")
    parser.add_argument("--cu8-file", type=Path, default=None, help="Optional .cu8 IQ capture file for Stick #1")
    parser.add_argument("--fast", action="store_true", help="Disable real-time sample pacing (for CI tests)")
    parser.add_argument("--close-call-period", type=float, default=6.0, help="Close Call toggle period (seconds)")
    parser.add_argument("--close-call-always", action="store_true", help="Keep Close Call pop-up signal always ON")
    args = parser.parse_args()

    servers: list[VirtualRtlDongleServer] = []
    s1 = VirtualRtlDongleServer(
        name="stick1-voice",
        host=args.host,
        port=args.port1,
        is_hunter_stick=False,
        cu8_file=args.cu8_file,
        fast=args.fast,
        default_freq_hz=156_800_000,
    )
    s1.start_background()
    servers.append(s1)
    print(f"Virtual RTL2832U #1 (Voice)       listening on {args.host}:{s1.bound_port}", flush=True)

    if not args.single:
        s2 = VirtualRtlDongleServer(
            name="stick2-hunter",
            host=args.host,
            port=args.port2,
            is_hunter_stick=True,
            fast=args.fast,
            close_call_period=args.close_call_period,
            close_call_always=args.close_call_always,
            default_freq_hz=446_100_000,
        )
        s2.start_background()
        servers.append(s2)
        print(f"Virtual RTL2832U #2 (Hunter/ADSB) listening on {args.host}:{s2.bound_port}", flush=True)

    print("Android Emulator host alias: 10.0.2.2 (ports above). Press Ctrl+C to stop.", flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for s in servers:
            s.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
