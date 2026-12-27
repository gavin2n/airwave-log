"""Aviation ACARS / VDL2 / HFDL JSON adapter shim (acarsdec, dumpvdl2, acars-oxide + libacars)."""
from __future__ import annotations

from typing import Any

from airwave_server.adapters.base import AcarsDecoderPort, DecodedAcarsMessage


class JsonAcarsAdapter:
    """Normalizes JSON events emitted by `acarsdec`, `dumpvdl2`, or `acars-oxide` (with `libacars`)."""

    backend_name = "json_acars"

    def parse_json_event(self, payload: dict[str, Any]) -> DecodedAcarsMessage | None:
        if not isinstance(payload, dict):
            return None

        # dumpvdl2 nests application metadata under `vdl2.avlc.acars`
        if "vdl2" in payload and isinstance(payload["vdl2"], dict):
            vdl2 = payload["vdl2"]
            avlc = vdl2.get("avlc") or {}
            acars = avlc.get("acars") or {}
            freq_hz = int(vdl2["freq"]) if vdl2.get("freq") is not None else None
            src_icao = str((avlc.get("src") or {}).get("addr") or "")
            dst_addr = str((avlc.get("dst") or {}).get("addr") or "")
            tail = str(acars.get("reg") or "").strip().lstrip(".")
            flight = str(acars.get("flight") or "").strip()
            label = str(acars.get("label") or "").strip()
            text = str(acars.get("msg_text") or "").strip()
            if not (tail or flight or text or src_icao):
                return None
            return DecodedAcarsMessage(
                tail=tail,
                flight=flight,
                icao=src_icao.upper(),
                label=label,
                text=text,
                freq_hz=freq_hz,
                ground_station=dst_addr.upper(),
                source_protocol="VDL2",
                backend=self.backend_name,
                raw_metadata={
                    k: v
                    for k, v in {
                        "blk_id": acars.get("blk_id"),
                        "msg_num": acars.get("msg_num"),
                        "sig_level": vdl2.get("sig_level"),
                        "noise_level": vdl2.get("noise_level"),
                    }.items()
                    if v is not None
                },
            )

        # acarsdec / acars-oxide flat schema
        tail = str(payload.get("tail") or payload.get("reg") or "").strip().lstrip(".")
        flight = str(payload.get("flight") or "").strip()
        label = str(payload.get("label") or "").strip()
        text = str(payload.get("text") or payload.get("msg_text") or "").strip()
        freq_val = payload.get("freq")
        freq_hz: int | None = None
        if isinstance(freq_val, (int, float)):
            # acarsdec emits MHz float (e.g. 131.725); Hz integers are > 1_000_000
            freq_hz = int(round(freq_val * 1_000_000)) if freq_val < 1_000 else int(freq_val)
        if not (tail or flight or text):
            return None
        return DecodedAcarsMessage(
            tail=tail,
            flight=flight,
            icao=str(payload.get("icao") or "").upper(),
            label=label,
            text=text,
            freq_hz=freq_hz,
            ground_station=str(payload.get("station_id") or payload.get("ground_station") or ""),
            source_protocol="ACARS",
            backend=self.backend_name,
            raw_metadata={
                k: v
                for k, v in {
                    "msgno": payload.get("msgno"),
                    "mode": payload.get("mode"),
                    "level": payload.get("level"),
                    "libacars": payload.get("libacars"),
                }.items()
                if v is not None
            },
        )


def get_acars_decoder(preferred: str = "auto") -> AcarsDecoderPort:
    _ = preferred
    return JsonAcarsAdapter()
