from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Iterator
from contextlib import contextmanager


def get_data_dir() -> Path:
    data_dir = Path(os.environ.get("AIRWAVE_DATA_DIR", Path(__file__).resolve().parents[1] / "data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "audio").mkdir(parents=True, exist_ok=True)
    return data_dir


def get_db_path() -> Path:
    return get_data_dir() / "airwave_log.db"


def get_audio_dir() -> Path:
    audio_dir = get_data_dir() / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    return audio_dir


def get_presets_path() -> Path:
    env_path = os.environ.get("AIRWAVE_PRESETS_PATH")
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parents[2] / "shared" / "presets" / "uk_eu_nafrica.json"


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    app_version TEXT NOT NULL DEFAULT '',
    last_sync_utc TEXT,
    created_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trips (
    id TEXT PRIMARY KEY,
    device_id TEXT,
    name TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'HOME',
    region TEXT NOT NULL DEFAULT 'UK',
    started_utc TEXT NOT NULL,
    ended_utc TEXT,
    notes TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS transmissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_uuid TEXT NOT NULL UNIQUE,
    device_id TEXT,
    trip_id TEXT,
    thread_id TEXT NOT NULL,
    started_utc TEXT NOT NULL,
    ended_utc TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    freq_hz INTEGER NOT NULL,
    modulation TEXT NOT NULL DEFAULT 'NFM',
    bandwidth_hz INTEGER NOT NULL DEFAULT 12500,
    channel_label TEXT NOT NULL DEFAULT '',
    band TEXT NOT NULL DEFAULT 'OTHER',
    mode TEXT NOT NULL DEFAULT 'HOME',
    tuner_id TEXT NOT NULL DEFAULT 'SDR_VOICE',
    rssi_db REAL,
    snr_db REAL,
    lat REAL,
    lon REAL,
    alt_m REAL,
    heading_deg REAL,
    speed_mps REAL,
    gps_accuracy_m REAL,
    transcript TEXT NOT NULL DEFAULT '',
    transcript_source TEXT NOT NULL DEFAULT 'device_whisper',
    transcript_confidence REAL,
    language TEXT NOT NULL DEFAULT 'en',
    urgency TEXT NOT NULL DEFAULT 'NORMAL',
    entities_json TEXT NOT NULL DEFAULT '{}',
    keywords_json TEXT NOT NULL DEFAULT '[]',
    starred INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    raw_audio_path TEXT,
    raw_audio_sha256 TEXT,
    denoised_audio_path TEXT,
    denoised_audio_sha256 TEXT,
    created_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL,
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL,
    FOREIGN KEY (trip_id) REFERENCES trips(id) ON DELETE SET NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS transmissions_fts USING fts5(
    transcript,
    channel_label,
    band,
    entities_json,
    keywords_json,
    notes,
    content='transmissions',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS transmissions_ai AFTER INSERT ON transmissions BEGIN
    INSERT INTO transmissions_fts(rowid, transcript, channel_label, band, entities_json, keywords_json, notes)
    VALUES (new.id, new.transcript, new.channel_label, new.band, new.entities_json, new.keywords_json, new.notes);
END;

CREATE TRIGGER IF NOT EXISTS transmissions_ad AFTER DELETE ON transmissions BEGIN
    INSERT INTO transmissions_fts(transmissions_fts, rowid, transcript, channel_label, band, entities_json, keywords_json, notes)
    VALUES('delete', old.id, old.transcript, old.channel_label, old.band, old.entities_json, old.keywords_json, old.notes);
END;

CREATE TRIGGER IF NOT EXISTS transmissions_au AFTER UPDATE ON transmissions BEGIN
    INSERT INTO transmissions_fts(transmissions_fts, rowid, transcript, channel_label, band, entities_json, keywords_json, notes)
    VALUES('delete', old.id, old.transcript, old.channel_label, old.band, old.entities_json, old.keywords_json, old.notes);
    INSERT INTO transmissions_fts(rowid, transcript, channel_label, band, entities_json, keywords_json, notes)
    VALUES (new.id, new.transcript, new.channel_label, new.band, new.entities_json, new.keywords_json, new.notes);
END;

CREATE TABLE IF NOT EXISTS telemetry_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_uuid TEXT NOT NULL UNIQUE,
    device_id TEXT,
    trip_id TEXT,
    source TEXT NOT NULL,
    target_id TEXT NOT NULL,
    callsign_or_name TEXT NOT NULL DEFAULT '',
    observed_utc TEXT NOT NULL,
    lat REAL,
    lon REAL,
    alt_m REAL,
    heading_deg REAL,
    speed_mps REAL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL,
    FOREIGN KEY (trip_id) REFERENCES trips(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS track_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT,
    trip_id TEXT,
    observed_utc TEXT NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    alt_m REAL,
    heading_deg REAL,
    speed_mps REAL,
    UNIQUE(trip_id, observed_utc, lat, lon),
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL,
    FOREIGN KEY (trip_id) REFERENCES trips(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS rfi_masks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT,
    vehicle_name TEXT NOT NULL,
    calibrated_utc TEXT NOT NULL,
    bins_json TEXT NOT NULL,
    FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_tx_started ON transmissions(started_utc);
CREATE INDEX IF NOT EXISTS idx_tx_latlon ON transmissions(lat, lon);
CREATE INDEX IF NOT EXISTS idx_tx_freq ON transmissions(freq_hz);
CREATE INDEX IF NOT EXISTS idx_tx_band_urgency ON transmissions(band, urgency);
CREATE INDEX IF NOT EXISTS idx_tx_trip ON transmissions(trip_id);
CREATE INDEX IF NOT EXISTS idx_tx_thread ON transmissions(thread_id);
CREATE INDEX IF NOT EXISTS idx_tel_obs_latlon ON telemetry_points(observed_utc, lat, lon);
CREATE INDEX IF NOT EXISTS idx_tel_source ON telemetry_points(source);
CREATE INDEX IF NOT EXISTS idx_track_trip_obs ON track_points(trip_id, observed_utc);
"""


def connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(get_db_path()), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        row = conn.execute("PRAGMA user_version;").fetchone()
        version = int(row[0]) if row else 0
        if version < 1:
            conn.executescript(SCHEMA_SQL)
            conn.execute("PRAGMA user_version = 1;")


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = connect_db()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
