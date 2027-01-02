using System.Globalization;
using System.Text;
using System.Text.Json;
using static AirwaveLog.Server.HttpEndpointHelpers;

namespace AirwaveLog.Server.Endpoints;

internal static class IngestAndExportEndpoints
{
    public static void Map(WebApplication app, ArchiveStore store, ServerConfig config)
    {
        app.MapGet("/api/v1/presets", (HttpRequest req) =>
        {
            var list = File.Exists(config.PresetsPath)
                ? JsonSerializer.Deserialize(File.ReadAllText(config.PresetsPath), ExtraJsonContext.Default.ListPresetDto) ?? []
                : [];
            var region = QS(req.Query, "region");
            var mode = QS(req.Query, "mode");
            var band = QS(req.Query, "band");
            if (!string.IsNullOrEmpty(region))
                list = list.Where(p => p.Regions.Any(r => r.Equals(region, StringComparison.OrdinalIgnoreCase))).ToList();
            if (!string.IsNullOrEmpty(mode))
                list = list.Where(p => p.Modes.Any(m => m.Equals(mode, StringComparison.OrdinalIgnoreCase))).ToList();
            if (!string.IsNullOrEmpty(band))
                list = list.Where(p => p.Band.Equals(band, StringComparison.OrdinalIgnoreCase)).ToList();
            return Results.Json(new PresetsListResponse { Total = list.Count, Items = list }, ExtraJsonContext.Default.PresetsListResponse);
        });

        app.MapGet("/api/v1/presets/chirp.csv", (HttpContext ctx) =>
        {
            var list = File.Exists(config.PresetsPath)
                ? JsonSerializer.Deserialize(File.ReadAllText(config.PresetsPath), ExtraJsonContext.Default.ListPresetDto) ?? []
                : [];
            ctx.Response.Headers.ContentDisposition = "attachment; filename=\"airwave_presets_chirp.csv\"";
            return Results.Text(SidecarParsers.BuildChirpCsv(list), "text/csv; charset=utf-8");
        });

        app.MapPost("/api/v1/presets/chirp", async (HttpRequest req) =>
        {
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
            if (!req.HasFormContentType)
                return JsonError(400, "Expected multipart/form-data");
            IFormCollection form;
            try
            {
                form = await req.ReadFormAsync(req.HttpContext.RequestAborted);
            }
            catch (InvalidDataException)
            {
                return JsonError(400, "Malformed multipart/form-data payload");
            }
            var file = form.Files.GetFile("file") ?? form.Files.FirstOrDefault();
            if (file is null) return JsonError(400, "Missing file field");
            var bytes = await ReadBoundedBytesAsync(file, ServerConfig.MaxChirpBytes, req.HttpContext.RequestAborted);
            if (bytes is null) return JsonError(413, "CHIRP CSV exceeds 2 MB limit");
            var raw = Encoding.UTF8.GetString(bytes);
            var parsed = SidecarParsers.ParseChirpCsv(raw);
            return Results.Json(parsed, ExtraJsonContext.Default.ChirpImportResponse);
        });

        app.MapPost("/api/v1/ingest/rtl433", async (HttpRequest req) =>
        {
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
            JsonDocument doc;
            try
            {
                doc = await JsonDocument.ParseAsync(req.Body, cancellationToken: req.HttpContext.RequestAborted);
            }
            catch (JsonException)
            {
                return JsonError(400, "Invalid JSON");
            }
            using (doc)
            {
                var tripId = QS(req.Query, "trip_id");
                var tps = new List<TelemetryPayload>();
                if (doc.RootElement.ValueKind == JsonValueKind.Array)
                {
                    foreach (var el in doc.RootElement.EnumerateArray())
                        if (SidecarParsers.ParseRtl433(el, tripId) is { } tp) tps.Add(tp);
                }
                else if (SidecarParsers.ParseRtl433(doc.RootElement, tripId) is { } single)
                {
                    tps.Add(single);
                }
                if (tps.Count == 0)
                    return Results.Json(new IngestResultResponse { Source = "rtl_433" }, ExtraJsonContext.Default.IngestResultResponse);
                var res = store.SyncBatch(new SyncBatchRequest
                {
                    Device = new DevicePayload { Id = QS(req.Query, "device_id") ?? "sidecar-rtl433", Name = "rtl_433 Sidecar", Model = "RTL2832U" },
                    TelemetryPoints = tps
                });
                return Results.Json(
                    new IngestResultResponse { Accepted = res.TelemetryAccepted, Duplicates = res.TelemetryDuplicates, Source = "rtl_433" },
                    ExtraJsonContext.Default.IngestResultResponse);
            }
        });

        app.MapPost("/api/v1/ingest/ais", async (HttpRequest req) =>
        {
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
            AisIngestRequest? body;
            try
            {
                body = await JsonSerializer.DeserializeAsync(
                    req.Body, ExtraJsonContext.Default.AisIngestRequest, req.HttpContext.RequestAborted);
            }
            catch (JsonException)
            {
                return JsonError(400, "Invalid JSON");
            }
            if (body is null) return JsonError(400, "Invalid JSON");
            var tps = new List<TelemetryPayload>();
            foreach (var s in body.Sentences ?? [])
                if (SidecarParsers.ParseAisNmea(s, body.TripId, body.ObservedUtc) is { } tp) tps.Add(tp);
            if (tps.Count == 0)
                return Results.Json(new IngestResultResponse { Source = "AIS" }, ExtraJsonContext.Default.IngestResultResponse);
            var res = store.SyncBatch(new SyncBatchRequest
            {
                Device = new DevicePayload { Id = body.DeviceId ?? "sidecar-ais", Name = "AIS-catcher Sidecar", Model = "RTL2832U" },
                TelemetryPoints = tps
            });
            return Results.Json(
                new IngestResultResponse { Accepted = res.TelemetryAccepted, Duplicates = res.TelemetryDuplicates, Source = "AIS" },
                ExtraJsonContext.Default.IngestResultResponse);
        });

        app.MapPost("/api/v1/ingest/acars", async (HttpRequest req) =>
        {
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
            JsonDocument doc;
            try
            {
                doc = await JsonDocument.ParseAsync(req.Body, cancellationToken: req.HttpContext.RequestAborted);
            }
            catch (JsonException)
            {
                return JsonError(400, "Invalid JSON");
            }
            using (doc)
            {
                var tripId = QS(req.Query, "trip_id");
                var tps = new List<TelemetryPayload>();
                if (doc.RootElement.ValueKind == JsonValueKind.Array)
                {
                    foreach (var el in doc.RootElement.EnumerateArray())
                        if (SidecarParsers.ParseAcarsOrVdl2(el, tripId) is { } tp) tps.Add(tp);
                }
                else if (SidecarParsers.ParseAcarsOrVdl2(doc.RootElement, tripId) is { } single)
                {
                    tps.Add(single);
                }
                if (tps.Count == 0)
                    return Results.Json(new IngestResultResponse { Source = "ACARS" }, ExtraJsonContext.Default.IngestResultResponse);
                var res = store.SyncBatch(new SyncBatchRequest
                {
                    Device = new DevicePayload { Id = QS(req.Query, "device_id") ?? "sidecar-acars", Name = "ACARS/VDL2 Sidecar", Model = "RTL2832U" },
                    TelemetryPoints = tps
                });
                return Results.Json(
                    new IngestResultResponse { Accepted = res.TelemetryAccepted, Duplicates = res.TelemetryDuplicates, Source = "ACARS" },
                    ExtraJsonContext.Default.IngestResultResponse);
            }
        });

        app.MapPost("/api/call-upload", async (HttpRequest req) =>
        {
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
            if (!req.HasFormContentType)
                return JsonError(400, "Expected multipart/form-data");
            IFormCollection form;
            try
            {
                form = await req.ReadFormAsync(req.HttpContext.RequestAborted);
            }
            catch (InvalidDataException)
            {
                return JsonError(400, "Malformed multipart/form-data payload");
            }
            var audio = form.Files.GetFile("audio") ?? form.Files.GetFile("file") ?? form.Files.FirstOrDefault();
            var freqHz = long.TryParse(form["frequency"], out var f) ? f : 0L;
            var systemLabel = form["systemLabel"].ToString();
            var tgLabel = form["talkgroupLabel"].ToString();
            var dateTimeRaw = form["dateTime"].ToString();
            string startedUtc;
            if (!string.IsNullOrWhiteSpace(dateTimeRaw) && long.TryParse(dateTimeRaw, out var unix))
            {
                try
                {
                    var dto = Math.Abs(unix) > 99_999_999_999L
                        ? DateTimeOffset.FromUnixTimeMilliseconds(unix)
                        : DateTimeOffset.FromUnixTimeSeconds(unix);
                    startedUtc = Analyzer.FormatUtc(dto);
                }
                catch (ArgumentOutOfRangeException)
                {
                    startedUtc = Analyzer.FormatUtc();
                }
            }
            else
            {
                startedUtc = !string.IsNullOrWhiteSpace(dateTimeRaw) ? dateTimeRaw : Analyzer.FormatUtc();
            }
            var uuid = $"rdio-{Guid.NewGuid():N}";
            byte[] audioBytes = [];
            if (audio is not null)
            {
                var read = await ReadBoundedBytesAsync(audio, ServerConfig.MaxAudioBytes, req.HttpContext.RequestAborted);
                if (read is null) return JsonError(413, "Audio file exceeds 25 MB limit");
                audioBytes = read;
            }
            store.SyncBatch(new SyncBatchRequest
            {
                Device = new DevicePayload { Id = "rdio-upload", Name = string.IsNullOrEmpty(systemLabel) ? "Rdio Upload" : systemLabel, Model = "External Recorder" },
                Transmissions =
                [
                    new TransmissionPayload
                    {
                        ClientUuid = uuid,
                        StartedUtc = startedUtc,
                        EndedUtc = startedUtc,
                        FreqHz = freqHz,
                        ChannelLabel = string.IsNullOrEmpty(tgLabel) ? systemLabel : tgLabel,
                        Band = freqHz is >= 118_000_000 and <= 137_000_000 ? "AIRBAND" : (freqHz is >= 156_000_000 and <= 162_000_000 ? "MARINE" : "OTHER"),
                        TranscriptSource = "rdio_upload",
                        HasDenoisedAudio = audioBytes.Length > 0
                    }
                ]
            });
            if (audioBytes.Length > 0)
            {
                var (saveStatus, _, saveErr) = store.SaveAudio(uuid, "denoised", audio?.FileName ?? "call.wav", audioBytes, null);
                if (saveStatus != 200)
                    return JsonError(saveStatus, saveErr ?? "Failed to save audio");
            }
            return Results.Json(
                new RdioCallUploadResponse { Status = "ok", ClientUuid = uuid, AudioBytes = audioBytes.Length },
                ExtraJsonContext.Default.RdioCallUploadResponse);
        });

        app.MapGet("/api/v1/analytics/followers", (HttpRequest req) =>
        {
            var hours = double.TryParse(req.Query["hours"], CultureInfo.InvariantCulture, out var h) ? Math.Clamp(h, 0.25, 168.0) : 2.0;
            var minLoc = int.TryParse(req.Query["min_locations"], out var m) ? Math.Clamp(m, 2, 20) : 3;
            return Results.Json(store.GetFollowerAlerts(hours, minLoc), ExtraJsonContext.Default.FollowerAlertsResponse);
        });

        app.MapPost("/api/v1/analytics/camp-diff", async (HttpRequest req) =>
        {
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
            CampDiffRequest? body;
            try
            {
                body = await JsonSerializer.DeserializeAsync(
                    req.Body, ExtraJsonContext.Default.CampDiffRequest, req.HttpContext.RequestAborted);
            }
            catch (JsonException)
            {
                return JsonError(400, "Invalid JSON");
            }
            if (body is null) return JsonError(400, "Invalid JSON");
            return Results.Json(SidecarParsers.ComputeCampDiff(body), ExtraJsonContext.Default.CampDiffResponse);
        });

        app.MapGet("/api/v1/export/geojson", (HttpRequest req) =>
        {
            var q = req.Query;
            bool? starred = bool.TryParse(q["starred"], out var st) ? st : null;
            var rows = store.ListTransmissions(
                q: QS(q, "q"), minLat: QD(q, "min_lat"), maxLat: QD(q, "max_lat"),
                minLon: QD(q, "min_lon"), maxLon: QD(q, "max_lon"), startUtc: QS(q, "start_utc"),
                endUtc: QS(q, "end_utc"), band: QS(q, "band"), mode: QS(q, "mode"),
                urgency: QS(q, "urgency"), tripId: QS(q, "trip_id"), starred: starred,
                limit: 1000, offset: 0, minFreqHz: QL(q, "min_freq_hz"), maxFreqHz: QL(q, "max_freq_hz")).Items;
            using var ms = new MemoryStream();
            using (var w = new Utf8JsonWriter(ms, new JsonWriterOptions { Indented = true }))
            {
                w.WriteStartObject();
                w.WriteString("type", "FeatureCollection");
                w.WriteStartArray("features");
                foreach (var it in rows)
                {
                    if (!it.Lat.HasValue || !it.Lon.HasValue || !double.IsFinite(it.Lat.Value) || !double.IsFinite(it.Lon.Value)) continue;
                    w.WriteStartObject();
                    w.WriteString("type", "Feature");
                    w.WriteStartObject("geometry");
                    w.WriteString("type", "Point");
                    w.WriteStartArray("coordinates");
                    w.WriteNumberValue(it.Lon.Value);
                    w.WriteNumberValue(it.Lat.Value);
                    w.WriteNumberValue(it.AltM.HasValue && double.IsFinite(it.AltM.Value) ? it.AltM.Value : 0.0);
                    w.WriteEndArray();
                    w.WriteEndObject();
                    w.WriteStartObject("properties");
                    w.WriteNumber("id", it.Id);
                    w.WriteString("channel_label", it.ChannelLabel);
                    w.WriteString("band", it.Band);
                    w.WriteString("urgency", it.Urgency);
                    w.WriteString("transcript", it.Transcript);
                    w.WriteEndObject();
                    w.WriteEndObject();
                }
                w.WriteEndArray();
                w.WriteEndObject();
            }
            return Results.Bytes(ms.ToArray(), "application/geo+json", "airwave_log.geojson");
        });

        app.MapGet("/api/v1/export/gpx", (HttpContext ctx) =>
        {
            var q = ctx.Request.Query;
            bool? starred = bool.TryParse(q["starred"], out var st) ? st : null;
            var rows = store.ListTransmissions(
                q: QS(q, "q"), minLat: QD(q, "min_lat"), maxLat: QD(q, "max_lat"),
                minLon: QD(q, "min_lon"), maxLon: QD(q, "max_lon"), startUtc: QS(q, "start_utc"),
                endUtc: QS(q, "end_utc"), band: QS(q, "band"), mode: QS(q, "mode"),
                urgency: QS(q, "urgency"), tripId: QS(q, "trip_id"), starred: starred,
                limit: 1000, offset: 0, minFreqHz: QL(q, "min_freq_hz"), maxFreqHz: QL(q, "max_freq_hz")).Items;
            var sb = new StringBuilder();
            sb.AppendLine("<?xml version=\"1.0\" encoding=\"UTF-8\"?>");
            sb.AppendLine("<gpx version=\"1.1\" creator=\"Airwave Log (.NET AOT)\" xmlns=\"http://www.topografix.com/GPX/1/1\">");
            foreach (var it in rows)
            {
                if (!it.Lat.HasValue || !it.Lon.HasValue || !double.IsFinite(it.Lat.Value) || !double.IsFinite(it.Lon.Value)) continue;
                var freqStr = (it.FreqHz / 1_000_000.0).ToString("F3", CultureInfo.InvariantCulture);
                var name = CotEventFormatter.EscapeXml($"{freqStr} MHz {it.ChannelLabel}", singleLine: true);
                var desc = CotEventFormatter.EscapeXml($"[{it.Urgency}] {it.Transcript}", singleLine: true);
                var latStr = it.Lat.Value.ToString("F6", CultureInfo.InvariantCulture);
                var lonStr = it.Lon.Value.ToString("F6", CultureInfo.InvariantCulture);
                var timeStr = CotEventFormatter.EscapeXml(it.StartedUtc, singleLine: true);
                sb.AppendLine($"  <wpt lat=\"{latStr}\" lon=\"{lonStr}\"><time>{timeStr}</time><name>{name}</name><desc>{desc}</desc></wpt>");
            }
            sb.AppendLine("</gpx>");
            ctx.Response.Headers.ContentDisposition = "attachment; filename=\"airwave_log.gpx\"";
            return Results.Text(sb.ToString(), "application/gpx+xml; charset=utf-8");
        });

        app.MapGet("/api/v1/export/csv", (HttpContext ctx) =>
        {
            var q = ctx.Request.Query;
            bool? starred = bool.TryParse(q["starred"], out var st) ? st : null;
            var rows = store.ListTransmissions(
                q: QS(q, "q"), minLat: QD(q, "min_lat"), maxLat: QD(q, "max_lat"),
                minLon: QD(q, "min_lon"), maxLon: QD(q, "max_lon"), startUtc: QS(q, "start_utc"),
                endUtc: QS(q, "end_utc"), band: QS(q, "band"), mode: QS(q, "mode"),
                urgency: QS(q, "urgency"), tripId: QS(q, "trip_id"), starred: starred,
                limit: 1000, offset: 0, minFreqHz: QL(q, "min_freq_hz"), maxFreqHz: QL(q, "max_freq_hz")).Items;
            static string Num(double? v) => v.HasValue && double.IsFinite(v.Value) ? v.Value.ToString(CultureInfo.InvariantCulture) : "";
            var sb = new StringBuilder();
            sb.AppendLine("id,started_utc,freq_hz,modulation,channel_label,band,mode,rssi_db,snr_db,lat,lon,urgency,transcript");
            foreach (var it in rows)
                sb.AppendLine(FormattableString.Invariant(
                    $"{it.Id},{SidecarParsers.CsvCell(it.StartedUtc)},{it.FreqHz},{SidecarParsers.CsvCell(it.Modulation)},{SidecarParsers.CsvCell(it.ChannelLabel)},{SidecarParsers.CsvCell(it.Band)},{SidecarParsers.CsvCell(it.Mode)},{Num(it.RssiDb)},{Num(it.SnrDb)},{Num(it.Lat)},{Num(it.Lon)},{SidecarParsers.CsvCell(it.Urgency)},{SidecarParsers.CsvCell(it.Transcript)}"));
            ctx.Response.Headers.ContentDisposition = "attachment; filename=\"airwave_log.csv\"";
            return Results.Text(sb.ToString(), "text/csv; charset=utf-8");
        });

        app.MapGet("/api/v1/export/cot", (HttpRequest req) =>
        {
            var q = req.Query;
            var limit = int.TryParse(q["limit"], out var l) ? Math.Clamp(l, 1, 1000) : 200;
            var staleSeconds = int.TryParse(q["stale_seconds"], out var st) ? Math.Clamp(st, 30, 86400) : 300;
            var events = BuildCotSnapshot(store, QS(q, "trip_id"), limit, staleSeconds);
            return Results.Text(CotEventFormatter.FormatEventsDocument(events), "application/xml; charset=utf-8");
        });
    }
}
