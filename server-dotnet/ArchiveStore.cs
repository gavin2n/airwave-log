using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace AirwaveLog.Server;

internal sealed class ArchiveStore : IDisposable
{
    public string DataDir { get; }
    public string AudioDir { get; }
    private readonly SqliteDb _db;
    private readonly SseBroker _broker;
    private readonly CotBroadcaster? _cot;

    public ArchiveStore(string dataDir, SseBroker broker, CotBroadcaster? cot = null)
    {
        DataDir = Path.GetFullPath(dataDir);
        AudioDir = Path.Combine(DataDir, "audio");
        Directory.CreateDirectory(DataDir);
        Directory.CreateDirectory(AudioDir);
        _broker = broker;
        _cot = cot;
        _db = new SqliteDb(Path.Combine(DataDir, "airwave_log.db"));
        InitSchema();
    }

    private void InitSchema()
    {
        _db.WithLock(db =>
        {
            long version = 0;
            using (var vst = db.Prepare("PRAGMA user_version;"))
            {
                if (vst.StepRow()) version = vst.GetInt(0);
            }
            if (version >= 1) return;
            db.Exec("""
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
                transcript, channel_label, band, entities_json, keywords_json, notes,
                content='transmissions', content_rowid='id'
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
                UNIQUE(device_id, trip_id, observed_utc),
                FOREIGN KEY (device_id) REFERENCES devices(id) ON DELETE SET NULL,
                FOREIGN KEY (trip_id) REFERENCES trips(id) ON DELETE SET NULL
            );
            CREATE TABLE IF NOT EXISTS rfi_masks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT,
                vehicle_name TEXT NOT NULL,
                calibrated_utc TEXT NOT NULL,
                bins_json TEXT NOT NULL DEFAULT '[]',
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
            PRAGMA user_version = 1;
            """);
        });
    }

    private static long Count(SqliteDb db, string table)
    {
        using var st = db.Prepare($"SELECT COUNT(*) FROM {table}");
        return st.StepRow() ? st.GetInt(0) : 0L;
    }

    public SyncStatusResponse GetSyncStatus(string? deviceId, bool authRequired, bool whisperEnabled) =>
        _db.WithLock(db =>
        {
            DeviceDto? dev = null;
            if (!string.IsNullOrEmpty(deviceId))
            {
                using var st = db.Prepare("SELECT id,name,model,app_version,last_sync_utc,created_utc FROM devices WHERE id=?");
                st.BindText(1, deviceId);
                if (st.StepRow())
                {
                    dev = new DeviceDto
                    {
                        Id = st.GetText(0), Name = st.GetText(1), Model = st.GetText(2),
                        AppVersion = st.GetText(3), LastSyncUtc = st.GetTextNullable(4), CreatedUtc = st.GetText(5)
                    };
                }
            }
            return new SyncStatusResponse
            {
                Status = "ok",
                ServerTimeUtc = Analyzer.FormatUtc(),
                AuthRequired = authRequired,
                Capabilities = new SyncCapabilitiesDto { Fts5 = true, Retranscribe = whisperEnabled, Runtime = "dotnet-aot" },
                Counts = new SyncCountsDto
                {
                    Devices = Count(db, "devices"),
                    Trips = Count(db, "trips"),
                    Transmissions = Count(db, "transmissions"),
                    TelemetryPoints = Count(db, "telemetry_points"),
                    TrackPoints = Count(db, "track_points")
                },
                Device = dev
            };
        });

    private static void EnsureTrip(SqliteDb db, string? tripId, string deviceId, string startedUtc, string mode = "HOME")
    {
        if (string.IsNullOrEmpty(tripId)) return;
        using var st = db.Prepare(
            "INSERT OR IGNORE INTO trips (id, device_id, name, mode, region, started_utc, notes) VALUES (?,?,?,?,?,?,?)");
        st.BindText(1, tripId).BindText(2, deviceId).BindText(3, tripId).BindText(4, mode)
          .BindText(5, "AUTO").BindText(6, startedUtc).BindText(7, "Auto-created on sync");
        st.StepDone();
    }

    private static string AssignThreadId(SqliteDb db, long freqHz, string startedUtc)
    {
        var targetDt = Analyzer.ParseUtc(startedUtc);
        using (var st = db.Prepare("SELECT thread_id, ended_utc, started_utc FROM transmissions WHERE freq_hz BETWEEN ? AND ? ORDER BY started_utc DESC LIMIT 25"))
        {
            st.BindInt(1, freqHz - 5000).BindInt(2, freqHz + 5000);
            while (st.StepRow())
            {
                var otherDt = Analyzer.ParseUtc(st.GetText(1).Length > 0 ? st.GetText(1) : st.GetText(2));
                if (Math.Abs((targetDt - otherDt).TotalSeconds) <= 90)
                    return st.GetText(0);
            }
        }
        var hash = SHA1.HashData(Encoding.UTF8.GetBytes($"{freqHz}:{startedUtc}"));
        return "thr-" + Convert.ToHexString(hash)[..12].ToLowerInvariant();
    }

    public SyncBatchResponse SyncBatch(SyncBatchRequest req)
    {
        var nowUtc = Analyzer.FormatUtc();
        var resp = new SyncBatchResponse { ServerTimeUtc = nowUtc };
        var missingSet = new HashSet<string>(StringComparer.Ordinal);
        var pendingCot = new List<string>();

        _db.WithLock(db =>
        {
            db.Exec("BEGIN");
            try
            {
                using (var st = db.Prepare("""
                    INSERT INTO devices (id, name, model, app_version, last_sync_utc, created_utc)
                    VALUES (?,?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET name=excluded.name, model=excluded.model, app_version=excluded.app_version, last_sync_utc=excluded.last_sync_utc
                    """))
                {
                    st.BindText(1, req.Device.Id).BindText(2, req.Device.Name).BindText(3, req.Device.Model)
                      .BindText(4, req.Device.AppVersion).BindText(5, nowUtc).BindText(6, nowUtc);
                    st.StepDone();
                }

                if (req.Trip is not null)
                {
                    using var st = db.Prepare("""
                        INSERT INTO trips (id, device_id, name, mode, region, started_utc, ended_utc, notes)
                        VALUES (?,?,?,?,?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET name=excluded.name, mode=excluded.mode, region=excluded.region,
                            ended_utc=COALESCE(excluded.ended_utc, trips.ended_utc),
                            notes=CASE WHEN excluded.notes <> '' THEN excluded.notes ELSE trips.notes END
                        """);
                    st.BindText(1, req.Trip.Id).BindText(2, req.Device.Id).BindText(3, req.Trip.Name)
                      .BindText(4, req.Trip.Mode).BindText(5, req.Trip.Region).BindText(6, req.Trip.StartedUtc)
                      .BindText(7, req.Trip.EndedUtc).BindText(8, req.Trip.Notes);
                    st.StepDone();
                }

                foreach (var tx in req.Transmissions)
                {
                    long existingId = 0;
                    string? rawPath = null, denPath = null;
                    using (var chk = db.Prepare("SELECT id, raw_audio_path, denoised_audio_path FROM transmissions WHERE client_uuid=?"))
                    {
                        chk.BindText(1, tx.ClientUuid);
                        if (chk.StepRow())
                        {
                            existingId = chk.GetInt(0);
                            rawPath = chk.GetTextNullable(1);
                            denPath = chk.GetTextNullable(2);
                        }
                    }
                    if (existingId > 0)
                    {
                        resp.Duplicates++;
                        if ((tx.HasRawAudio && string.IsNullOrEmpty(rawPath)) || (tx.HasDenoisedAudio && string.IsNullOrEmpty(denPath)))
                            missingSet.Add(tx.ClientUuid);
                        continue;
                    }

                    var tripId = tx.TripId ?? req.Trip?.Id;
                    EnsureTrip(db, tripId, req.Device.Id, tx.StartedUtc, tx.Mode);
                    var (urgency, keywords, entities) = Analyzer.Analyze(tx.Transcript);
                    var entJson = JsonSerializer.Serialize(entities, AppJsonContext.Default.DictionaryStringListString);
                    var kwJson = JsonSerializer.Serialize(keywords, AppJsonContext.Default.ListString);
                    var threadId = AssignThreadId(db, tx.FreqHz, tx.StartedUtc);

                    using var ins = db.Prepare("""
                        INSERT INTO transmissions (
                            client_uuid, device_id, trip_id, thread_id, started_utc, ended_utc,
                            duration_ms, freq_hz, modulation, bandwidth_hz, channel_label, band,
                            mode, tuner_id, rssi_db, snr_db, lat, lon, alt_m, heading_deg, speed_mps,
                            gps_accuracy_m, transcript, transcript_source, transcript_confidence,
                            language, urgency, entities_json, keywords_json, starred, notes,
                            created_utc, updated_utc
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """);
                    ins.BindText(1, tx.ClientUuid).BindText(2, req.Device.Id).BindText(3, tripId)
                       .BindText(4, threadId).BindText(5, tx.StartedUtc).BindText(6, tx.EndedUtc ?? tx.StartedUtc)
                       .BindInt(7, tx.DurationMs).BindInt(8, tx.FreqHz).BindText(9, tx.Modulation)
                       .BindInt(10, tx.BandwidthHz).BindText(11, tx.ChannelLabel).BindText(12, tx.Band)
                       .BindText(13, tx.Mode).BindText(14, tx.TunerId).BindDoubleNullable(15, tx.RssiDb)
                       .BindDoubleNullable(16, tx.SnrDb).BindDoubleNullable(17, tx.Lat).BindDoubleNullable(18, tx.Lon)
                       .BindDoubleNullable(19, tx.AltM).BindDoubleNullable(20, tx.HeadingDeg).BindDoubleNullable(21, tx.SpeedMps)
                       .BindDoubleNullable(22, tx.GpsAccuracyM).BindText(23, tx.Transcript).BindText(24, tx.TranscriptSource)
                       .BindDoubleNullable(25, tx.TranscriptConfidence).BindText(26, tx.Language).BindText(27, urgency)
                       .BindText(28, entJson).BindText(29, kwJson).BindInt(30, tx.Starred ? 1 : 0)
                       .BindText(31, tx.Notes).BindText(32, nowUtc).BindText(33, nowUtc);
                    ins.StepDone();
                    resp.Accepted++;
                    if (CotEventFormatter.FormatTransmission(tx, urgency) is { } cotTx)
                        pendingCot.Add(cotTx);
                    if (tx.HasRawAudio || tx.HasDenoisedAudio) missingSet.Add(tx.ClientUuid);
                }

                foreach (var tp in req.TelemetryPoints)
                {
                    var tpTrip = tp.TripId ?? req.Trip?.Id;
                    EnsureTrip(db, tpTrip, req.Device.Id, tp.ObservedUtc);
                    var metaJson = tp.Metadata?.GetRawText() ?? "{}";
                    using var ins = db.Prepare("""
                        INSERT OR IGNORE INTO telemetry_points (
                            client_uuid, device_id, trip_id, source, target_id, callsign_or_name,
                            observed_utc, lat, lon, alt_m, heading_deg, speed_mps, metadata_json
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                        """);
                    ins.BindText(1, tp.ClientUuid).BindText(2, req.Device.Id).BindText(3, tpTrip)
                       .BindText(4, tp.Source.ToUpperInvariant()).BindText(5, tp.TargetId).BindText(6, tp.CallsignOrName)
                       .BindText(7, tp.ObservedUtc).BindDoubleNullable(8, tp.Lat).BindDoubleNullable(9, tp.Lon)
                       .BindDoubleNullable(10, tp.AltM).BindDoubleNullable(11, tp.HeadingDeg).BindDoubleNullable(12, tp.SpeedMps)
                       .BindText(13, metaJson);
                    ins.StepDone();
                    if (db.Changes() > 0)
                    {
                        resp.TelemetryAccepted++;
                        if (CotEventFormatter.FormatTelemetry(tp) is { } cotTel)
                            pendingCot.Add(cotTel);
                    }
                    else
                    {
                        resp.TelemetryDuplicates++;
                    }
                }

                foreach (var pt in req.TrackPoints)
                {
                    var ptTrip = pt.TripId ?? req.Trip?.Id;
                    EnsureTrip(db, ptTrip, req.Device.Id, pt.ObservedUtc);
                    using var ins = db.Prepare("""
                        INSERT OR IGNORE INTO track_points (
                            device_id, trip_id, observed_utc, lat, lon, alt_m, heading_deg, speed_mps
                        ) VALUES (?,?,?,?,?,?,?,?)
                        """);
                    ins.BindText(1, req.Device.Id).BindText(2, ptTrip).BindText(3, pt.ObservedUtc)
                       .BindDouble(4, pt.Lat).BindDouble(5, pt.Lon).BindDoubleNullable(6, pt.AltM)
                       .BindDoubleNullable(7, pt.HeadingDeg).BindDoubleNullable(8, pt.SpeedMps);
                    ins.StepDone();
                    if (db.Changes() > 0) resp.TrackPointsAccepted++;
                }

                foreach (var mask in req.RfiMasks)
                {
                    using (var chk = db.Prepare("SELECT 1 FROM rfi_masks WHERE device_id=? AND vehicle_name=? AND calibrated_utc=? LIMIT 1"))
                    {
                        chk.BindText(1, req.Device.Id).BindText(2, mask.VehicleName).BindText(3, mask.CalibratedUtc);
                        if (chk.StepRow()) continue;
                    }
                    var binsJson = mask.Bins?.GetRawText() ?? "[]";
                    using var ins = db.Prepare("INSERT INTO rfi_masks (device_id, vehicle_name, calibrated_utc, bins_json) VALUES (?,?,?,?)");
                    ins.BindText(1, req.Device.Id).BindText(2, mask.VehicleName).BindText(3, mask.CalibratedUtc).BindText(4, binsJson);
                    ins.StepDone();
                    resp.RfiMasksAccepted++;
                }

                db.Exec("COMMIT");
            }
            catch
            {
                if (!db.IsAutoCommit())
                {
                    try { db.Exec("ROLLBACK"); } catch { }
                }
                throw;
            }
        });

        resp.MissingAudioUuids = missingSet.OrderBy(s => s, StringComparer.Ordinal).ToList();
        if (pendingCot.Count > 0) _cot?.BroadcastMany(pendingCot);
        if (resp.Accepted > 0 || resp.TelemetryAccepted > 0 || resp.TrackPointsAccepted > 0 || resp.RfiMasksAccepted > 0)
        {
            var evt = new SseSyncBatchEvent
            {
                DeviceId = req.Device.Id, Accepted = resp.Accepted, TelemetryAccepted = resp.TelemetryAccepted,
                TrackPointsAccepted = resp.TrackPointsAccepted, RfiMasksAccepted = resp.RfiMasksAccepted, ServerTimeUtc = nowUtc
            };
            _broker.Publish("sync_batch", JsonSerializer.Serialize(evt, AppJsonContext.Default.SseSyncBatchEvent));
        }
        return resp;
    }

    public (int Status, AudioUploadResponse? Body, string? Error) SaveAudio(
        string clientUuid, string variant, string fileName, byte[] content, string? expectedSha256)
    {
        if (!Analyzer.IsSafeUuid(clientUuid))
            return (400, null, "Invalid client_uuid");
        if (variant is not ("raw" or "denoised"))
            return (400, null, "Invalid variant");

        var digest = Convert.ToHexString(SHA256.HashData(content)).ToLowerInvariant();
        if (!string.IsNullOrWhiteSpace(expectedSha256) && !string.Equals(expectedSha256.Trim(), digest, StringComparison.OrdinalIgnoreCase))
            return (422, null, "SHA-256 checksum mismatch");

        var ext = Path.GetExtension(fileName ?? "clip.wav").ToLowerInvariant();
        if (ext is not (".opus" or ".ogg" or ".wav" or ".flac" or ".m4a")) ext = ".wav";
        var destName = $"{clientUuid}_{variant}{ext}";
        var audioRoot = Path.TrimEndingDirectorySeparator(AudioDir);
        var fullPath = Path.GetFullPath(Path.Combine(audioRoot, destName));
        if (!fullPath.StartsWith(audioRoot + Path.DirectorySeparatorChar, StringComparison.Ordinal))
            return (400, null, "Unsafe filename path");

        var colPath = variant == "raw" ? "raw_audio_path" : "denoised_audio_path";
        var colSha = variant == "raw" ? "raw_audio_sha256" : "denoised_audio_sha256";
        long txId = 0;
        string? oldRel = null;
        var found = _db.WithLock(db =>
        {
            using var st = db.Prepare($"SELECT id, {colPath} FROM transmissions WHERE client_uuid=?");
            st.BindText(1, clientUuid);
            if (!st.StepRow()) return false;
            txId = st.GetInt(0);
            oldRel = st.GetTextNullable(1);
            return true;
        });
        if (!found) return (404, null, "Transmission not found; sync metadata batch first");

        var tmpPath = $"{fullPath}.{Guid.NewGuid():N}.tmp";
        try
        {
            File.WriteAllBytes(tmpPath, content);
            File.Move(tmpPath, fullPath, overwrite: true);
        }
        catch
        {
            try { if (File.Exists(tmpPath)) File.Delete(tmpPath); } catch { }
            throw;
        }

        var updated = _db.WithLock(db =>
        {
            using var upd = db.Prepare($"UPDATE transmissions SET {colPath}=?, {colSha}=?, updated_utc=? WHERE id=?");
            upd.BindText(1, destName).BindText(2, digest).BindText(3, Analyzer.FormatUtc()).BindInt(4, txId);
            upd.StepDone();
            return db.Changes() > 0;
        });
        if (!updated)
        {
            try { if (File.Exists(fullPath)) File.Delete(fullPath); } catch { }
            return (404, null, "Transmission not found; sync metadata batch first");
        }
        if (!string.IsNullOrEmpty(oldRel) && !string.Equals(oldRel, destName, StringComparison.Ordinal))
        {
            var oldFull = Path.GetFullPath(Path.Combine(audioRoot, oldRel));
            if (oldFull.StartsWith(audioRoot + Path.DirectorySeparatorChar, StringComparison.Ordinal))
            {
                try { if (File.Exists(oldFull)) File.Delete(oldFull); } catch { }
            }
        }

        _broker.Publish("audio_uploaded", JsonSerializer.Serialize(
            new SseAudioEvent { ClientUuid = clientUuid, Variant = variant, TxId = txId },
            AppJsonContext.Default.SseAudioEvent));

        return (200, new AudioUploadResponse
        {
            ClientUuid = clientUuid, Variant = variant, Sha256 = digest, Bytes = content.Length,
            AudioUrl = $"/api/v1/transmissions/{txId}/audio?variant={variant}"
        }, null);
    }

    private const string TxSelectCols =
        "t.id,t.client_uuid,t.device_id,t.trip_id,t.thread_id,t.started_utc,t.ended_utc,t.duration_ms,t.freq_hz,t.modulation," +
        "t.bandwidth_hz,t.channel_label,t.band,t.mode,t.tuner_id,t.rssi_db,t.snr_db,t.lat,t.lon,t.alt_m,t.heading_deg,t.speed_mps," +
        "t.gps_accuracy_m,t.transcript,t.transcript_source,t.transcript_confidence,t.language,t.urgency,t.entities_json,t.keywords_json," +
        "t.starred,t.notes,t.raw_audio_path,t.denoised_audio_path";

    private static TransmissionDto ReadTx(SqliteStmt st)
    {
        var id = st.GetInt(0);
        var rawPath = st.GetTextNullable(32);
        var denPath = st.GetTextNullable(33);
        Dictionary<string, List<string>> entities;
        try
        {
            entities = JsonSerializer.Deserialize(st.GetText(28), AppJsonContext.Default.DictionaryStringListString) ?? new();
        }
        catch (JsonException)
        {
            entities = new();
        }
        List<string> keywords;
        try
        {
            keywords = JsonSerializer.Deserialize(st.GetText(29), AppJsonContext.Default.ListString) ?? [];
        }
        catch (JsonException)
        {
            keywords = [];
        }
        string? audioUrl = !string.IsNullOrEmpty(denPath) ? $"/api/v1/transmissions/{id}/audio?variant=denoised"
            : !string.IsNullOrEmpty(rawPath) ? $"/api/v1/transmissions/{id}/audio?variant=raw" : null;
        return new TransmissionDto
        {
            Id = id, ClientUuid = st.GetText(1), DeviceId = st.GetTextNullable(2), TripId = st.GetTextNullable(3),
            ThreadId = st.GetText(4), StartedUtc = st.GetText(5), EndedUtc = st.GetText(6), DurationMs = st.GetInt(7),
            FreqHz = st.GetInt(8), Modulation = st.GetText(9), BandwidthHz = st.GetInt(10), ChannelLabel = st.GetText(11),
            Band = st.GetText(12), Mode = st.GetText(13), TunerId = st.GetText(14), RssiDb = st.GetDoubleNullable(15),
            SnrDb = st.GetDoubleNullable(16), Lat = st.GetDoubleNullable(17), Lon = st.GetDoubleNullable(18),
            AltM = st.GetDoubleNullable(19), HeadingDeg = st.GetDoubleNullable(20), SpeedMps = st.GetDoubleNullable(21),
            GpsAccuracyM = st.GetDoubleNullable(22), Transcript = st.GetText(23), TranscriptSource = st.GetText(24),
            TranscriptConfidence = st.GetDoubleNullable(25), Language = st.GetText(26), Urgency = st.GetText(27),
            Entities = entities, Keywords = keywords, Starred = st.GetInt(30) != 0, Notes = st.GetText(31),
            RawAudioPath = rawPath, DenoisedAudioPath = denPath,
            HasRawAudio = !string.IsNullOrEmpty(rawPath), HasDenoisedAudio = !string.IsNullOrEmpty(denPath), AudioUrl = audioUrl
        };
    }

    private static (string FromSql, string WhereSql, List<object> Params) BuildFilter(
        string? q, double? minLat, double? maxLat, double? minLon, double? maxLon,
        string? startUtc, string? endUtc, string? band, string? mode, string? urgency, string? tripId, bool? starred,
        long? minFreqHz = null, long? maxFreqHz = null)
    {
        var clauses = new List<string>();
        var prms = new List<object>();
        var useFts = false;
        if (!string.IsNullOrWhiteSpace(q))
        {
            var fts = Analyzer.SanitizeFtsQuery(q);
            if (!string.IsNullOrEmpty(fts)) { useFts = true; clauses.Add("transmissions_fts MATCH ?"); prms.Add(fts); }
        }
        if (minLat.HasValue) { clauses.Add("t.lat >= ?"); prms.Add(minLat.Value); }
        if (maxLat.HasValue) { clauses.Add("t.lat <= ?"); prms.Add(maxLat.Value); }
        if (minLon.HasValue) { clauses.Add("t.lon >= ?"); prms.Add(minLon.Value); }
        if (maxLon.HasValue) { clauses.Add("t.lon <= ?"); prms.Add(maxLon.Value); }
        if (!string.IsNullOrEmpty(startUtc)) { clauses.Add("t.started_utc >= ?"); prms.Add(startUtc); }
        if (!string.IsNullOrEmpty(endUtc)) { clauses.Add("t.started_utc <= ?"); prms.Add(endUtc); }
        if (minFreqHz.HasValue) { clauses.Add("t.freq_hz >= ?"); prms.Add(minFreqHz.Value); }
        if (maxFreqHz.HasValue) { clauses.Add("t.freq_hz <= ?"); prms.Add(maxFreqHz.Value); }
        if (!string.IsNullOrEmpty(band) && !band.Equals("ALL", StringComparison.OrdinalIgnoreCase)) { clauses.Add("UPPER(t.band)=?"); prms.Add(band.ToUpperInvariant()); }
        if (!string.IsNullOrEmpty(mode) && !mode.Equals("ALL", StringComparison.OrdinalIgnoreCase)) { clauses.Add("UPPER(t.mode)=?"); prms.Add(mode.ToUpperInvariant()); }
        if (!string.IsNullOrEmpty(urgency) && !urgency.Equals("ALL", StringComparison.OrdinalIgnoreCase)) { clauses.Add("UPPER(t.urgency)=?"); prms.Add(urgency.ToUpperInvariant()); }
        if (!string.IsNullOrEmpty(tripId) && tripId != "ALL") { clauses.Add("t.trip_id=?"); prms.Add(tripId); }
        if (starred == true) clauses.Add("t.starred=1");
        var fromSql = useFts ? "FROM transmissions t JOIN transmissions_fts ON transmissions_fts.rowid = t.id" : "FROM transmissions t";
        var whereSql = clauses.Count > 0 ? " WHERE " + string.Join(" AND ", clauses) : "";
        return (fromSql, whereSql, prms);
    }

    private static void BindParams(SqliteStmt st, List<object> prms, int startIdx = 1)
    {
        for (var i = 0; i < prms.Count; i++)
        {
            switch (prms[i])
            {
                case string s: st.BindText(startIdx + i, s); break;
                case double d: st.BindDouble(startIdx + i, d); break;
                case long l: st.BindInt(startIdx + i, l); break;
                case int n: st.BindInt(startIdx + i, n); break;
            }
        }
    }

    public TransmissionListResponse ListTransmissions(
        string? q, double? minLat, double? maxLat, double? minLon, double? maxLon,
        string? startUtc, string? endUtc, string? band, string? mode, string? urgency,
        string? tripId, bool? starred, int limit = 200, int offset = 0,
        long? minFreqHz = null, long? maxFreqHz = null) =>
        _db.WithLock(db =>
        {
            var (fromSql, whereSql, prms) = BuildFilter(
                q, minLat, maxLat, minLon, maxLon, startUtc, endUtc, band, mode, urgency, tripId, starred,
                minFreqHz, maxFreqHz);
            long total;
            using (var cnt = db.Prepare($"SELECT COUNT(*) {fromSql}{whereSql}"))
            {
                BindParams(cnt, prms);
                total = cnt.StepRow() ? cnt.GetInt(0) : 0;
            }
            var items = new List<TransmissionDto>();
            using (var st = db.Prepare($"SELECT {TxSelectCols} {fromSql}{whereSql} ORDER BY t.started_utc DESC LIMIT ? OFFSET ?"))
            {
                BindParams(st, prms);
                st.BindInt(prms.Count + 1, limit).BindInt(prms.Count + 2, offset);
                while (st.StepRow()) items.Add(ReadTx(st));
            }
            return new TransmissionListResponse { Total = total, Limit = limit, Offset = offset, Items = items };
        });

    public TimelineResponse GetTimeline(string? q, double? minLat, double? maxLat, double? minLon, double? maxLon, string? band, string? mode, string? urgency, string? tripId, int buckets = 36) =>
        _db.WithLock(db =>
        {
            var (fromSql, whereSql, prms) = BuildFilter(q, minLat, maxLat, minLon, maxLon, null, null, band, mode, urgency, tripId, null);
            var rows = new List<(DateTimeOffset Dt, string Urgency)>();
            using (var st = db.Prepare($"SELECT t.started_utc, t.urgency {fromSql}{whereSql} ORDER BY t.started_utc ASC"))
            {
                BindParams(st, prms);
                while (st.StepRow()) rows.Add((Analyzer.ParseUtc(st.GetText(0)), st.GetText(1)));
            }
            if (rows.Count == 0) return new TimelineResponse();
            var minDt = rows[0].Dt;
            var maxDt = rows[^1].Dt;
            var spanS = Math.Max(60.0, (maxDt - minDt).TotalSeconds);
            var stepS = spanS / buckets;
            var outBuckets = new List<TimelineBucketDto>(buckets);
            for (var i = 0; i < buckets; i++)
            {
                outBuckets.Add(new TimelineBucketDto
                {
                    Index = i,
                    StartUtc = Analyzer.FormatUtc(minDt.AddSeconds(i * stepS)),
                    EndUtc = Analyzer.FormatUtc(minDt.AddSeconds((i + 1) * stepS))
                });
            }
            foreach (var (dt, urg) in rows)
            {
                var idx = Math.Min(buckets - 1, Math.Max(0, (int)((dt - minDt).TotalSeconds / stepS)));
                outBuckets[idx].Count++;
                if (urg == "EMERGENCY") outBuckets[idx].Emergency++;
                else if (urg == "WATCH") outBuckets[idx].Watch++;
            }
            return new TimelineResponse { MinUtc = Analyzer.FormatUtc(minDt), MaxUtc = Analyzer.FormatUtc(maxDt), Buckets = outBuckets };
        });

    private static TelemetryDto ReadTel(SqliteStmt st)
    {
        var metaRaw = st.GetText(13);
        JsonElement meta;
        try
        {
            using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(metaRaw) ? "{}" : metaRaw);
            meta = doc.RootElement.Clone();
        }
        catch (JsonException)
        {
            using var empty = JsonDocument.Parse("{}");
            meta = empty.RootElement.Clone();
        }
        return new TelemetryDto
        {
            Id = st.GetInt(0), ClientUuid = st.GetText(1), DeviceId = st.GetTextNullable(2), TripId = st.GetTextNullable(3),
            Source = st.GetText(4), TargetId = st.GetText(5), CallsignOrName = st.GetText(6), ObservedUtc = st.GetText(7),
            Lat = st.GetDoubleNullable(8), Lon = st.GetDoubleNullable(9), AltM = st.GetDoubleNullable(10),
            HeadingDeg = st.GetDoubleNullable(11), SpeedMps = st.GetDoubleNullable(12), Metadata = meta
        };
    }

    public TransmissionDto? GetTransmission(long id) =>
        _db.WithLock(db =>
        {
            TransmissionDto? item = null;
            using (var st = db.Prepare($"SELECT {TxSelectCols} FROM transmissions t WHERE t.id=?"))
            {
                st.BindInt(1, id);
                if (st.StepRow()) item = ReadTx(st);
            }
            if (item is null) return null;

            var dt = Analyzer.ParseUtc(item.StartedUtc);
            var tMin = Analyzer.FormatUtc(dt.AddMinutes(-5));
            var tMax = Analyzer.FormatUtc(dt.AddMinutes(5));
            var corr = new List<TelemetryDto>();
            using (var tst = db.Prepare("SELECT id,client_uuid,device_id,trip_id,source,target_id,callsign_or_name,observed_utc,lat,lon,alt_m,heading_deg,speed_mps,metadata_json FROM telemetry_points WHERE observed_utc BETWEEN ? AND ? ORDER BY observed_utc ASC LIMIT 25"))
            {
                tst.BindText(1, tMin).BindText(2, tMax);
                while (tst.StepRow()) corr.Add(ReadTel(tst));
            }
            item.CorrelatedTelemetry = corr;

            var thread = new List<TransmissionDto>();
            using (var th = db.Prepare($"SELECT {TxSelectCols} FROM transmissions t WHERE t.thread_id=? ORDER BY t.started_utc ASC"))
            {
                th.BindText(1, item.ThreadId);
                while (th.StepRow()) thread.Add(ReadTx(th));
            }
            item.Thread = thread;
            return item;
        });

    public TransmissionDto? PatchTransmission(long id, TransmissionPatchRequest patch) =>
        _db.WithLock(db =>
        {
            TransmissionDto? existing = null;
            using (var st = db.Prepare($"SELECT {TxSelectCols} FROM transmissions t WHERE t.id=?"))
            {
                st.BindInt(1, id);
                if (st.StepRow()) existing = ReadTx(st);
            }
            if (existing is null) return null;
            var starred = patch.Starred ?? existing.Starred;
            var notes = patch.Notes ?? existing.Notes;
            var transcript = patch.Transcript ?? existing.Transcript;
            var src = patch.Transcript is not null ? "manual" : existing.TranscriptSource;
            var (urg, kws, ents) = Analyzer.Analyze(transcript);
            using (var upd = db.Prepare("UPDATE transmissions SET starred=?,notes=?,transcript=?,transcript_source=?,urgency=?,entities_json=?,keywords_json=?,updated_utc=? WHERE id=?"))
            {
                upd.BindInt(1, starred ? 1 : 0).BindText(2, notes).BindText(3, transcript).BindText(4, src)
                   .BindText(5, urg).BindText(6, JsonSerializer.Serialize(ents, AppJsonContext.Default.DictionaryStringListString))
                   .BindText(7, JsonSerializer.Serialize(kws, AppJsonContext.Default.ListString))
                   .BindText(8, Analyzer.FormatUtc()).BindInt(9, id);
                upd.StepDone();
            }
            using var get = db.Prepare($"SELECT {TxSelectCols} FROM transmissions t WHERE t.id=?");
            get.BindInt(1, id);
            return get.StepRow() ? ReadTx(get) : null;
        });

    public TransmissionDto? UpdateTranscript(long id, string text, string source, string? language) =>
        _db.WithLock(db =>
        {
            TransmissionDto? existing = null;
            using (var st = db.Prepare($"SELECT {TxSelectCols} FROM transmissions t WHERE t.id=?"))
            {
                st.BindInt(1, id);
                if (st.StepRow()) existing = ReadTx(st);
            }
            if (existing is null) return null;
            var lang = !string.IsNullOrWhiteSpace(language) ? language.Trim() : existing.Language;
            var (urg, kws, ents) = Analyzer.Analyze(text);
            using (var upd = db.Prepare("UPDATE transmissions SET transcript=?,transcript_source=?,language=?,urgency=?,entities_json=?,keywords_json=?,updated_utc=? WHERE id=?"))
            {
                upd.BindText(1, text).BindText(2, source).BindText(3, lang)
                   .BindText(4, urg).BindText(5, JsonSerializer.Serialize(ents, AppJsonContext.Default.DictionaryStringListString))
                   .BindText(6, JsonSerializer.Serialize(kws, AppJsonContext.Default.ListString))
                   .BindText(7, Analyzer.FormatUtc()).BindInt(8, id);
                upd.StepDone();
            }
            using var get = db.Prepare($"SELECT {TxSelectCols} FROM transmissions t WHERE t.id=?");
            get.BindInt(1, id);
            return get.StepRow() ? ReadTx(get) : null;
        });

    public string? GetAudioFilePath(long id, string variant) =>
        _db.WithLock(db =>
        {
            using var st = db.Prepare("SELECT raw_audio_path, denoised_audio_path FROM transmissions WHERE id=?");
            st.BindInt(1, id);
            if (!st.StepRow()) return null;
            var raw = st.GetTextNullable(0);
            var den = st.GetTextNullable(1);
            var rel = variant == "raw" ? (raw ?? den) : (den ?? raw);
            if (string.IsNullOrEmpty(rel)) return null;
            var audioRoot = Path.TrimEndingDirectorySeparator(AudioDir);
            var full = Path.GetFullPath(Path.Combine(audioRoot, rel));
            return (full.StartsWith(audioRoot + Path.DirectorySeparatorChar, StringComparison.Ordinal) && File.Exists(full)) ? full : null;
        });

    public DeleteResponse? DeleteTransmission(long id)
    {
        string? raw = null, den = null;
        var existed = _db.WithLock(db =>
        {
            using (var st = db.Prepare("SELECT raw_audio_path, denoised_audio_path FROM transmissions WHERE id=?"))
            {
                st.BindInt(1, id);
                if (!st.StepRow()) return false;
                raw = st.GetTextNullable(0);
                den = st.GetTextNullable(1);
            }
            using var del = db.Prepare("DELETE FROM transmissions WHERE id=?");
            del.BindInt(1, id);
            del.StepDone();
            return db.Changes() > 0;
        });
        if (!existed) return null;

        var removed = new List<string>();
        var audioRoot = Path.TrimEndingDirectorySeparator(AudioDir);
        foreach (var rel in new[] { raw, den })
        {
            if (string.IsNullOrEmpty(rel)) continue;
            var full = Path.GetFullPath(Path.Combine(audioRoot, rel));
            if (full.StartsWith(audioRoot + Path.DirectorySeparatorChar, StringComparison.Ordinal) && File.Exists(full))
            {
                try
                {
                    File.Delete(full);
                    removed.Add(rel);
                }
                catch { }
            }
        }
        _broker.Publish("transmission_deleted", JsonSerializer.Serialize(new SseTxIdEvent { TxId = id }, AppJsonContext.Default.SseTxIdEvent));
        return new DeleteResponse { DeletedId = id, RemovedAudioFiles = removed };
    }

    public TelemetryListResponse ListTelemetry(
        string? tripId, string? source, string? startUtc, string? endUtc, int limit = 500,
        double? minLat = null, double? maxLat = null, double? minLon = null, double? maxLon = null) =>
        _db.WithLock(db =>
        {
            var clauses = new List<string>();
            var prms = new List<object>();
            if (!string.IsNullOrEmpty(tripId) && tripId != "ALL") { clauses.Add("trip_id=?"); prms.Add(tripId); }
            if (!string.IsNullOrEmpty(source) && !source.Equals("ALL", StringComparison.OrdinalIgnoreCase)) { clauses.Add("UPPER(source)=?"); prms.Add(source.ToUpperInvariant()); }
            if (!string.IsNullOrEmpty(startUtc)) { clauses.Add("observed_utc >= ?"); prms.Add(startUtc); }
            if (!string.IsNullOrEmpty(endUtc)) { clauses.Add("observed_utc <= ?"); prms.Add(endUtc); }
            if (minLat.HasValue) { clauses.Add("lat >= ?"); prms.Add(minLat.Value); }
            if (maxLat.HasValue) { clauses.Add("lat <= ?"); prms.Add(maxLat.Value); }
            if (minLon.HasValue) { clauses.Add("lon >= ?"); prms.Add(minLon.Value); }
            if (maxLon.HasValue) { clauses.Add("lon <= ?"); prms.Add(maxLon.Value); }
            var where = clauses.Count > 0 ? " WHERE " + string.Join(" AND ", clauses) : "";
            var items = new List<TelemetryDto>();
            using var st = db.Prepare($"SELECT id,client_uuid,device_id,trip_id,source,target_id,callsign_or_name,observed_utc,lat,lon,alt_m,heading_deg,speed_mps,metadata_json FROM telemetry_points{where} ORDER BY observed_utc DESC LIMIT ?");
            BindParams(st, prms);
            st.BindInt(prms.Count + 1, limit);
            while (st.StepRow()) items.Add(ReadTel(st));
            return new TelemetryListResponse { Total = items.Count, Items = items };
        });

    public TripListResponse ListTrips() =>
        _db.WithLock(db =>
        {
            var trips = new List<TripDto>();
            using (var st = db.Prepare("""
                SELECT tr.id, tr.device_id, tr.name, tr.mode, tr.region, tr.started_utc, tr.ended_utc, tr.notes,
                       (SELECT COUNT(*) FROM transmissions tx WHERE tx.trip_id=tr.id),
                       (SELECT COUNT(*) FROM transmissions tx WHERE tx.trip_id=tr.id AND tx.urgency='EMERGENCY'),
                       (SELECT COUNT(*) FROM telemetry_points tp WHERE tp.trip_id=tr.id)
                FROM trips tr ORDER BY tr.started_utc DESC
                """))
            {
                while (st.StepRow())
                {
                    trips.Add(new TripDto
                    {
                        Id = st.GetText(0), DeviceId = st.GetTextNullable(1), Name = st.GetText(2), Mode = st.GetText(3),
                        Region = st.GetText(4), StartedUtc = st.GetText(5), EndedUtc = st.GetTextNullable(6), Notes = st.GetText(7),
                        TransmissionCount = st.GetInt(8), EmergencyCount = st.GetInt(9), TelemetryCount = st.GetInt(10)
                    });
                }
            }
            foreach (var tr in trips)
            {
                var pts = new List<TrackPointDto>();
                using var ps = db.Prepare("SELECT observed_utc,lat,lon,alt_m,heading_deg,speed_mps FROM track_points WHERE trip_id=? ORDER BY observed_utc ASC");
                ps.BindText(1, tr.Id);
                while (ps.StepRow())
                {
                    pts.Add(new TrackPointDto
                    {
                        ObservedUtc = ps.GetText(0), Lat = ps.GetDoubleNullable(1) ?? 0, Lon = ps.GetDoubleNullable(2) ?? 0,
                        AltM = ps.GetDoubleNullable(3), HeadingDeg = ps.GetDoubleNullable(4), SpeedMps = ps.GetDoubleNullable(5)
                    });
                }
                tr.TrackPoints = pts;
            }
            return new TripListResponse { Items = trips };
        });

    public TripDigestResponse? GetTripDigest(string tripId) =>
        _db.WithLock(db =>
        {
            TripDto? trip = null;
            using (var st = db.Prepare("SELECT id,device_id,name,mode,region,started_utc,ended_utc,notes FROM trips WHERE id=?"))
            {
                st.BindText(1, tripId);
                if (st.StepRow())
                    trip = new TripDto { Id = st.GetText(0), DeviceId = st.GetTextNullable(1), Name = st.GetText(2), Mode = st.GetText(3), Region = st.GetText(4), StartedUtc = st.GetText(5), EndedUtc = st.GetTextNullable(6), Notes = st.GetText(7) };
            }
            if (trip is null) return null;

            var txs = new List<TransmissionDto>();
            using (var tx = db.Prepare($"SELECT {TxSelectCols} FROM transmissions t WHERE t.trip_id=? ORDER BY t.started_utc ASC"))
            {
                tx.BindText(1, tripId);
                while (tx.StepRow()) txs.Add(ReadTx(tx));
            }
            var byBand = new Dictionary<string, int>();
            var byUrg = new Dictionary<string, int>();
            var highlights = new List<DigestHighlightDto>();
            foreach (var r in txs)
            {
                byBand[r.Band] = byBand.GetValueOrDefault(r.Band) + 1;
                byUrg[r.Urgency] = byUrg.GetValueOrDefault(r.Urgency) + 1;
                if (r.Urgency is "EMERGENCY" or "WATCH")
                    highlights.Add(new DigestHighlightDto { Id = r.Id, StartedUtc = r.StartedUtc, FreqMhz = Math.Round(r.FreqHz / 1_000_000.0, 4), ChannelLabel = r.ChannelLabel, Urgency = r.Urgency, Transcript = r.Transcript });
            }
            var telSrc = new Dictionary<string, int>();
            using (var ts = db.Prepare("SELECT source, COUNT(*) FROM telemetry_points WHERE trip_id=? GROUP BY source"))
            {
                ts.BindText(1, tripId);
                while (ts.StepRow()) telSrc[ts.GetText(0)] = (int)ts.GetInt(1);
            }
            return new TripDigestResponse
            {
                Trip = trip, TotalTransmissions = txs.Count, ByBand = byBand, ByUrgency = byUrg,
                TelemetryBySource = telSrc, RfiMasksStored = Count(db, "rfi_masks"),
                Summary = $"{txs.Count} logged voice transmissions across {byBand.Count} bands.",
                Highlights = highlights
            };
        });

    public DeviceListResponse ListDevices() =>
        _db.WithLock(db =>
        {
            var items = new List<DeviceDto>();
            using var st = db.Prepare("SELECT d.id,d.name,d.model,d.app_version,d.last_sync_utc,d.created_utc,(SELECT COUNT(*) FROM transmissions tx WHERE tx.device_id=d.id) FROM devices d ORDER BY COALESCE(d.last_sync_utc,d.created_utc) DESC");
            while (st.StepRow())
            {
                items.Add(new DeviceDto
                {
                    Id = st.GetText(0), Name = st.GetText(1), Model = st.GetText(2), AppVersion = st.GetText(3),
                    LastSyncUtc = st.GetTextNullable(4), CreatedUtc = st.GetText(5), TransmissionCount = st.GetInt(6)
                });
            }
            return new DeviceListResponse { Items = items };
        });

    public RfiMaskListResponse ListRfiMasks() =>
        _db.WithLock(db =>
        {
            var items = new List<RfiMaskDto>();
            using var st = db.Prepare("SELECT id,device_id,vehicle_name,calibrated_utc,bins_json FROM rfi_masks ORDER BY calibrated_utc DESC LIMIT 50");
            while (st.StepRow())
            {
                var binsRaw = st.GetText(4);
                JsonElement bins;
                try
                {
                    using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(binsRaw) ? "[]" : binsRaw);
                    bins = doc.RootElement.Clone();
                }
                catch (JsonException)
                {
                    using var empty = JsonDocument.Parse("[]");
                    bins = empty.RootElement.Clone();
                }
                items.Add(new RfiMaskDto { Id = st.GetInt(0), DeviceId = st.GetTextNullable(1), VehicleName = st.GetText(2), CalibratedUtc = st.GetText(3), Bins = bins });
            }
            return new RfiMaskListResponse { Items = items };
        });

    public StatsBandsResponse GetStatsBands() =>
        _db.WithLock(db =>
        {
            var bands = new List<BandStatDto>();
            using (var st = db.Prepare("SELECT band,COUNT(*),SUM(CASE WHEN urgency='EMERGENCY' THEN 1 ELSE 0 END),SUM(CASE WHEN urgency='WATCH' THEN 1 ELSE 0 END),ROUND(AVG(rssi_db),1) FROM transmissions GROUP BY band ORDER BY COUNT(*) DESC"))
            {
                while (st.StepRow())
                    bands.Add(new BandStatDto { Band = st.GetText(0), Count = st.GetInt(1), Emergency = st.GetInt(2), Watch = st.GetInt(3), AvgRssiDb = st.GetDoubleNullable(4) });
            }
            var top = new List<TopFreqDto>();
            using (var st = db.Prepare("SELECT freq_hz,channel_label,band,COUNT(*) FROM transmissions GROUP BY freq_hz ORDER BY COUNT(*) DESC, freq_hz ASC LIMIT 10"))
            {
                while (st.StepRow())
                    top.Add(new TopFreqDto { FreqHz = st.GetInt(0), ChannelLabel = st.GetText(1), Band = st.GetText(2), Count = st.GetInt(3) });
            }
            return new StatsBandsResponse { ByBand = bands, TopFrequencies = top };
        });

    public RssiTrendResponse? GetRssiTrend(long txId, long tolHz = 5000) =>
        _db.WithLock(db =>
        {
            long freqHz; string label;
            using (var st = db.Prepare("SELECT freq_hz, channel_label FROM transmissions WHERE id=?"))
            {
                st.BindInt(1, txId);
                if (!st.StepRow()) return null;
                freqHz = st.GetInt(0);
                label = st.GetText(1);
            }
            var pts = new List<RssiPointDto>();
            using (var st = db.Prepare("SELECT id,started_utc,rssi_db,snr_db,lat,lon FROM transmissions WHERE freq_hz BETWEEN ? AND ? AND rssi_db IS NOT NULL ORDER BY started_utc ASC LIMIT 40"))
            {
                st.BindInt(1, freqHz - tolHz).BindInt(2, freqHz + tolHz);
                while (st.StepRow())
                    pts.Add(new RssiPointDto { Id = st.GetInt(0), StartedUtc = st.GetText(1), RssiDb = st.GetDoubleNullable(2), SnrDb = st.GetDoubleNullable(3), Lat = st.GetDoubleNullable(4), Lon = st.GetDoubleNullable(5) });
            }
            return new RssiTrendResponse { FreqHz = freqHz, ChannelLabel = label, Points = pts };
        });

    public FollowerAlertsResponse GetFollowerAlerts(double windowHours = 2.0, int minLocations = 3) =>
        _db.WithLock(db =>
        {
            var observations = new List<(string Source, string TargetId, string Label, DateTimeOffset Dt, string Iso, int LatBucket, int LonBucket)>();
            using (var st = db.Prepare("SELECT source, target_id, callsign_or_name, observed_utc, lat, lon FROM telemetry_points WHERE lat IS NOT NULL AND lon IS NOT NULL ORDER BY observed_utc ASC"))
            {
                while (st.StepRow())
                {
                    var lat = st.GetDoubleNullable(4);
                    var lon = st.GetDoubleNullable(5);
                    if (!lat.HasValue || !lon.HasValue) continue;
                    var iso = st.GetText(3);
                    // ~0.005 deg ~= 500 m spatial cell for distinct location clustering
                    var lb = (int)Math.Round(lat.Value / 0.005);
                    var nb = (int)Math.Round(lon.Value / 0.005);
                    observations.Add((st.GetText(0), st.GetText(1), st.GetText(2), Analyzer.ParseUtc(iso), iso, lb, nb));
                }
            }

            var alerts = new List<FollowerAlertDto>();
            foreach (var grp in observations.GroupBy(o => (o.Source, o.TargetId)))
            {
                var list = grp.ToList();
                var maxDt = list[^1].Dt;
                var cutoff = maxDt.AddHours(-windowHours);
                var recent = list.Where(x => x.Dt >= cutoff).ToList();
                var distinctCells = recent.Select(x => (x.LatBucket, x.LonBucket)).Distinct().Count();
                if (distinctCells >= minLocations)
                {
                    alerts.Add(new FollowerAlertDto
                    {
                        Source = grp.Key.Source,
                        TargetId = grp.Key.TargetId,
                        CallsignOrName = recent[^1].Label,
                        DistinctLocations = distinctCells,
                        Observations = recent.Count,
                        FirstSeenUtc = recent[0].Iso,
                        LastSeenUtc = recent[^1].Iso
                    });
                }
            }
            return new FollowerAlertsResponse
            {
                WindowHours = windowHours,
                MinLocations = minLocations,
                Alerts = alerts.OrderByDescending(a => a.DistinctLocations).ToList()
            };
        });

    public void Dispose() => _db.Dispose();
}
