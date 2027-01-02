from __future__ import annotations

import hashlib
import json
import math
import struct
import wave
from pathlib import Path

from airwave_server.db import get_audio_dir, get_conn
from airwave_server.indexer import analyze_transmission, assign_thread_id, format_utc


def _synth_radio_wav(path: Path, base_freq: float, duration_s: float = 2.4, seed_offset: int = 0) -> str:
    """Generate a lightweight playable WAV clip resembling filtered radio voice + squelch tail."""
    sample_rate = 16000
    n_samples = int(sample_rate * duration_s)
    frames = bytearray()
    for i in range(n_samples):
        t = i / sample_rate
        # Syllable-like envelope so waveform looks lively and natural.
        syllable = 0.45 + 0.45 * math.sin(2.0 * math.pi * (3.2 + (seed_offset % 3) * 0.7) * t)
        envelope = syllable * math.exp(-0.25 * max(0.0, t - duration_s + 0.5))
        if t < 0.08 or t > duration_s - 0.14:
            # Soft squelch tail chirp/hiss
            val = 0.14 * math.sin(2.0 * math.pi * (920.0 + 180.0 * math.sin(27.0 * t)) * t)
        else:
            f1 = base_freq * (1.0 + 0.18 * math.sin(2.0 * math.pi * 1.9 * t + seed_offset))
            f2 = f1 * 1.49
            tone = 0.55 * math.sin(2.0 * math.pi * f1 * t) + 0.25 * math.sin(2.0 * math.pi * f2 * t)
            val = 0.42 * envelope * tone
        sample = max(-32767, min(32767, int(val * 32767)))
        frames.extend(struct.pack("<h", sample))

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))

    return hashlib.sha256(path.read_bytes()).hexdigest()


def seed_demo_data() -> None:
    with get_conn() as conn:
        existing = conn.execute("SELECT COUNT(*) AS c FROM transmissions").fetchone()["c"]
        if existing > 0:
            return

        now_utc = format_utc()
        audio_dir = get_audio_dir()

        conn.execute(
            """
            INSERT OR IGNORE INTO devices (id, name, model, app_version, last_sync_utc, created_utc)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            ("tablet-active5-01", "Galaxy Tab Active5", "SM-X306B", "0.1.0", now_utc, now_utc),
        )

        trips = [
            (
                "trip-uk-channel-home",
                "tablet-active5-01",
                "English Channel Home Base",
                "HOME",
                "UK",
                "2026-12-25T07:00:00Z",
                "2026-12-25T20:00:00Z",
                "Loft discone + FM notch + 2-way splitter into dual RTL2832U",
            ),
            (
                "trip-morocco-atlas-2026",
                "tablet-active5-01",
                "Atlas & Merzouga Desert Overland",
                "DESERT",
                "NAFRICA",
                "2026-12-26T06:30:00Z",
                "2026-12-26T18:30:00Z",
                "4x4 roof whip + Close Call hunter + offline Whisper",
            ),
        ]
        conn.executemany(
            """
            INSERT OR IGNORE INTO trips (id, device_id, name, mode, region, started_utc, ended_utc, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            trips,
        )

        morocco_track = [
            ("trip-morocco-atlas-2026", "2026-12-26T07:00:00Z", 31.6295, -7.9811, 466.0, 125.0, 14.5),
            ("trip-morocco-atlas-2026", "2026-12-26T08:15:00Z", 31.3450, -7.4200, 1780.0, 118.0, 11.2),
            ("trip-morocco-atlas-2026", "2026-12-26T09:30:00Z", 30.9335, -6.9370, 1150.0, 96.0, 16.0),
            ("trip-morocco-atlas-2026", "2026-12-26T11:00:00Z", 31.3620, -5.8510, 1340.0, 88.0, 17.5),
            ("trip-morocco-atlas-2026", "2026-12-26T13:15:00Z", 31.4980, -4.5320, 960.0, 135.0, 15.0),
            ("trip-morocco-atlas-2026", "2026-12-26T15:00:00Z", 31.1024, -4.0118, 720.0, 170.0, 8.4),
        ]
        for trip_id, obs, lat, lon, alt, hdg, spd in morocco_track:
            conn.execute(
                """
                INSERT OR IGNORE INTO track_points (device_id, trip_id, observed_utc, lat, lon, alt_m, heading_deg, speed_mps)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("tablet-active5-01", trip_id, obs, lat, lon, alt, hdg, spd),
            )

        demo_txs = [
            # UK Home Base — Marine & Aviation
            ("demo-uk-01", "trip-uk-channel-home", "2026-12-25T08:12:04Z", "2026-12-25T08:12:14Z", 10000, 156800000, "NFM", 16000, "Marine Ch 16 Distress/Hailing", "MARINE", "HOME", "SDR_VOICE", -58.4, 21.5, 51.1279, 1.3134, 42.0, 0.0, 0.0, "Dover Coastguard, Dover Coastguard, this is MV Channel Star MMSI 235009812 on channel 16, request radio check, over."),
            ("demo-uk-02", "trip-uk-channel-home", "2026-12-25T08:12:32Z", "2026-12-25T08:12:41Z", 9000, 156800000, "NFM", 16000, "Marine Ch 16 Distress/Hailing", "MARINE", "HOME", "SDR_VOICE", -52.1, 24.8, 51.1279, 1.3134, 42.0, 0.0, 0.0, "MV Channel Star, Dover Coastguard, loud and clear strength five. Switch working channel 67 for maritime safety information."),
            ("demo-uk-03", "trip-uk-channel-home", "2026-12-25T08:14:10Z", "2026-12-25T08:14:25Z", 15000, 156375000, "NFM", 16000, "Marine Ch 67 UK Coastguard", "MARINE", "HOME", "SDR_VOICE", -53.8, 22.1, 51.1279, 1.3134, 42.0, 0.0, 0.0, "Securite, Securite, all stations. Gale Warning issued for Dover and Wight, southwest force eight expected by 1800 UTC."),
            ("demo-uk-04", "trip-uk-channel-home", "2026-12-25T09:42:18Z", "2026-12-25T09:42:27Z", 9000, 124600000, "AM", 25000, "London Information (S)", "AIRBAND", "HOME", "SDR_VOICE", -64.0, 16.4, 51.1537, 0.9600, 42.0, 0.0, 0.0, "London Information, G-ABCD requesting Basic Service routing Dover to Lydd at 2500 feet, QNH 1018."),
            ("demo-uk-05", "trip-uk-channel-home", "2026-12-25T10:15:50Z", "2026-12-25T10:16:02Z", 12000, 124225000, "AM", 25000, "Gatwick Tower", "AIRBAND", "HOME", "SDR_VOICE", -66.5, 14.9, 51.1537, -0.1821, 62.0, 0.0, 0.0, "EZY412, Gatwick Tower, wind two four zero at one four knots, cleared to land runway 26 left."),
            ("demo-uk-06", "trip-uk-channel-home", "2026-12-25T12:04:11Z", "2026-12-25T12:04:22Z", 11000, 118500000, "AM", 25000, "Heathrow Tower", "AIRBAND", "HOME", "SDR_VOICE", -69.2, 13.0, 51.4700, -0.4543, 25.0, 0.0, 0.0, "BAW118, hold short runway 27 left behind arriving BAW204, expect lineup clearance in one minute."),
            ("demo-uk-07", "trip-uk-channel-home", "2026-12-25T14:22:05Z", "2026-12-25T14:22:19Z", 14000, 156800000, "NFM", 16000, "Marine Ch 16 Distress/Hailing", "MARINE", "HOME", "SDR_VOICE", -60.3, 19.7, 51.0550, 1.4220, 42.0, 0.0, 0.0, "Pan-Pan, Pan-Pan, Pan-Pan. Sailing vessel SV Kestrel taking on water 4 miles south of Folkestone, engine disabled, two persons on board."),
            ("demo-uk-08", "trip-uk-channel-home", "2026-12-25T16:10:00Z", "2026-12-25T16:10:12Z", 12000, 156600000, "NFM", 16000, "Marine Ch 12 Port Ops / VTS", "MARINE", "HOME", "SDR_VOICE", -55.0, 20.5, 51.1190, 1.3350, 42.0, 0.0, 0.0, "Dover Port Control, ferry inbound Eastern Entrance berth four, pilot not required. Copy near A20 seafront."),
            ("demo-uk-09", "trip-uk-channel-home", "2026-12-25T18:05:33Z", "2026-12-25T18:05:44Z", 11000, 121500000, "AM", 25000, "Aviation Guard Emergency", "AIRBAND", "HOME", "SDR_VOICE", -71.0, 11.8, 50.9500, 0.5500, 42.0, 0.0, 0.0, "Guard 121.5 test check from RYR884 overhead Kent coast, monitoring frequency."),
            # Morocco Desert Overland — PMR446, CB27, Airband, Close Call
            ("demo-ma-01", "trip-morocco-atlas-2026", "2026-12-26T07:22:15Z", "2026-12-26T07:22:24Z", 9000, 446093750, "NFM", 12500, "PMR446 Ch 8 (Calling)", "PMR446", "DESERT", "SDR_VOICE", -57.2, 22.0, 31.6295, -7.9811, 466.0, 125.0, 14.5, "Convoy radio check leaving Marrakech south on N9 toward Tizi n'Tichka pass, all three vehicles copy."),
            ("demo-ma-02", "trip-morocco-atlas-2026", "2026-12-26T08:40:02Z", "2026-12-26T08:40:14Z", 12000, 27185000, "NFM", 10000, "CEPT CB Ch 19 Road/Truckers", "CB27", "DESERT", "SDR_VOICE", -63.5, 15.2, 31.3450, -7.4200, 1780.0, 118.0, 11.2, "Heads up on N9 north side switchbacks, road closed briefly for rockfall clearance near summit."),
            ("demo-ma-03", "trip-morocco-atlas-2026", "2026-12-26T09:38:44Z", "2026-12-26T09:38:53Z", 9000, 118700000, "AM", 25000, "Marrakech Menara Tower", "AIRBAND", "DESERT", "SDR_VOICE", -74.1, 10.6, 30.9335, -6.9370, 1150.0, 96.0, 16.0, "RAM408, cleared climb flight level 160 direct Ouarzazate, wind calm, QNH 1021."),
            ("demo-ma-04", "trip-morocco-atlas-2026", "2026-12-26T11:18:10Z", "2026-12-26T11:18:22Z", 12000, 446093750, "NFM", 12500, "PMR446 Ch 8 (Calling)", "PMR446", "DESERT", "SDR_VOICE", -49.8, 27.1, 31.3620, -5.8510, 1340.0, 88.0, 17.5, "Tail vehicle spotted flash flood runoff crossing the dry oued 2 km ahead on N10. Hold position before crossing."),
            ("demo-ma-05", "trip-morocco-atlas-2026", "2026-12-26T13:25:00Z", "2026-12-26T13:25:10Z", 10000, 27155000, "NFM", 10000, "CEPT CB Ch 16 4x4 Convoy", "CB27", "DESERT", "SDR_VOICE", -61.0, 18.4, 31.4980, -4.5320, 960.0, 135.0, 15.0, "Air down tyres at Erfoud junction, soft sand reported along western Erg Chebbi piste."),
            ("demo-ma-06", "trip-morocco-atlas-2026", "2026-12-26T15:06:12Z", "2026-12-26T15:06:21Z", 9000, 446056250, "NFM", 12500, "PMR446 Ch 5", "PMR446", "DESERT", "SDR_VOICE", -46.2, 31.4, 31.1024, -4.0118, 720.0, 170.0, 8.4, "Tail-end Cruiser bogged at crest 31.1024, -4.0118. Deploying maxtrax and recovery strap."),
            ("demo-ma-07", "trip-morocco-atlas-2026", "2026-12-26T15:06:48Z", "2026-12-26T15:06:56Z", 8000, 446056250, "NFM", 12500, "PMR446 Ch 5", "PMR446", "DESERT", "SDR_VOICE", -45.7, 32.0, 31.1024, -4.0118, 720.0, 170.0, 8.4, "Copy, lead vehicle turning back down dune apron for winch recovery."),
            ("demo-ma-08", "trip-morocco-atlas-2026", "2026-12-26T15:44:20Z", "2026-12-26T15:44:27Z", 7000, 145500000, "NFM", 12500, "Close Call Hit: 2m FM Calling", "HAM", "DESERT", "SDR_HUNTER", -54.3, 25.0, 31.1024, -4.0118, 720.0, 0.0, 0.0, "Unknown signal caught by Close Call: CN8XX calling CQ mobile near Merzouga ridge, five and nine."),
        ]

        for idx, row in enumerate(demo_txs):
            (
                cuuid, trip_id, start_u, end_u, dur_ms, freq_hz, mod, bw, label,
                band, mode, tuner, rssi, snr, lat, lon, alt, hdg, spd, transcript,
            ) = row
            analysis = analyze_transmission(transcript, band=band, freq_hz=freq_hz)
            thread_id = assign_thread_id(conn, freq_hz, start_u)
            wav_path = audio_dir / f"{cuuid}_denoised.wav"
            base_tone = 390.0 if mod == "AM" else 520.0
            sha = _synth_radio_wav(wav_path, base_tone + (idx % 5) * 35.0, duration_s=2.4, seed_offset=idx)

            conn.execute(
                """
                INSERT INTO transmissions (
                    client_uuid, device_id, trip_id, thread_id, started_utc, ended_utc,
                    duration_ms, freq_hz, modulation, bandwidth_hz, channel_label, band,
                    mode, tuner_id, rssi_db, snr_db, lat, lon, alt_m, heading_deg, speed_mps,
                    gps_accuracy_m, transcript, transcript_source, transcript_confidence,
                    language, urgency, entities_json, keywords_json, starred, notes,
                    denoised_audio_path, denoised_audio_sha256, created_utc, updated_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cuuid, "tablet-active5-01", trip_id, thread_id, start_u, end_u,
                    dur_ms, freq_hz, mod, bw, label, band,
                    mode, tuner, rssi, snr, lat, lon, alt, hdg, spd,
                    4.0, transcript, "device_whisper", 0.88,
                    "en", analysis.urgency, json.dumps(analysis.entities), json.dumps(analysis.keywords),
                    1 if analysis.urgency == "EMERGENCY" else 0,
                    "",
                    wav_path.name, sha, now_utc, now_utc,
                ),
            )

        telemetry = [
            ("tel-ais-01", "trip-uk-channel-home", "AIS", "235009812", "MV CHANNEL STAR", "2026-12-25T08:12:00Z", 51.0920, 1.3850, 0.0, 215.0, 8.2, {"vessel_type": "Cargo", "dest": "CALAIS"}),
            ("tel-ais-02", "trip-uk-channel-home", "AIS", "235011440", "SV KESTREL", "2026-12-25T14:21:55Z", 51.0180, 1.2100, 0.0, 340.0, 1.5, {"vessel_type": "Sailing", "status": "Restricted"}),
            ("tel-adsb-01", "trip-uk-channel-home", "ADSB", "40093E", "BAW118", "2026-12-25T12:04:05Z", 51.4680, -0.3900, 420.0, 270.0, 72.0, {"squawk": "4421", "type": "A35K"}),
            ("tel-adsb-02", "trip-uk-channel-home", "ADSB", "406A21", "EZY412", "2026-12-25T10:15:40Z", 51.1480, -0.1150, 310.0, 258.0, 68.0, {"squawk": "1204", "type": "A20N"}),
            ("tel-adsb-03", "trip-uk-channel-home", "ADSB", "4CA811", "RYR884", "2026-12-25T18:05:25Z", 51.0800, 0.7200, 10970.0, 132.0, 224.0, {"squawk": "5510", "type": "B738"}),
            ("tel-aprs-01", "trip-morocco-atlas-2026", "APRS", "CN8XX-9", "CN8XX-9", "2026-12-26T15:44:00Z", 31.1450, -4.0450, 735.0, 180.0, 11.0, {"comment": "Overland Land Cruiser"}),
            ("tel-tpms-01", "trip-morocco-atlas-2026", "TPMS", "TPMS-3B71A", "Rear Left (2.1 bar)", "2026-12-26T13:24:50Z", 31.4980, -4.5320, 960.0, 135.0, 15.0, {"pressure_kpa": 210, "temp_c": 38.4}),
            ("tel-adsb-04", "trip-morocco-atlas-2026", "ADSB", "0200AB", "RAM408", "2026-12-26T09:38:30Z", 31.2200, -7.1200, 4880.0, 122.0, 165.0, {"squawk": "2214", "type": "B738"}),
        ]
        for t_uuid, trip_id, src, tid, name, obs, lat, lon, alt, hdg, spd, meta in telemetry:
            conn.execute(
                """
                INSERT OR IGNORE INTO telemetry_points (
                    client_uuid, device_id, trip_id, source, target_id, callsign_or_name,
                    observed_utc, lat, lon, alt_m, heading_deg, speed_mps, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (t_uuid, "tablet-active5-01", trip_id, src, tid, name, obs, lat, lon, alt, hdg, spd, json.dumps(meta)),
            )

        conn.execute(
            """
            INSERT INTO rfi_masks (device_id, vehicle_name, calibrated_utc, bins_json)
            VALUES (?, ?, ?, ?)
            """,
            (
                "tablet-active5-01",
                "Overland 4x4",
                "2026-12-26T06:15:00Z",
                json.dumps([
                    {"freq_hz": 145125000, "power_db": -49.1, "note": "DC-DC charger spur"},
                    {"freq_hz": 446048000, "power_db": -53.4, "note": "LED lightbar driver"},
                ]),
            ),
        )
