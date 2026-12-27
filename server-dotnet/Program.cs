using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using AirwaveLog.Server;
using Microsoft.Extensions.FileProviders;

const long MaxAudioBytes = 25 * 1024 * 1024;

var builder = WebApplication.CreateSlimBuilder(args);
builder.Services.ConfigureHttpJsonOptions(o =>
{
    o.SerializerOptions.TypeInfoResolverChain.Insert(0, AppJsonContext.Default);
    o.SerializerOptions.TypeInfoResolverChain.Insert(1, ExtraJsonContext.Default);
});

var dataDir = Environment.GetEnvironmentVariable("AIRWAVE_DATA_DIR")
    ?? Path.Combine(AppContext.BaseDirectory, "data");
var apiToken = (Environment.GetEnvironmentVariable("AIRWAVE_API_TOKEN") ?? "").Trim();
var rawWhisperUrl = (Environment.GetEnvironmentVariable("AIRWAVE_WHISPER_URL") ?? "").Trim();
var whisperUrl = Uri.TryCreate(rawWhisperUrl, UriKind.Absolute, out var parsedWhisperUri)
    && parsedWhisperUri.Scheme is "http" or "https"
    ? rawWhisperUrl
    : "";
if (!string.IsNullOrEmpty(rawWhisperUrl) && string.IsNullOrEmpty(whisperUrl))
    Console.Error.WriteLine($"Ignoring invalid AIRWAVE_WHISPER_URL scheme: {rawWhisperUrl}");
var seedDemo = (Environment.GetEnvironmentVariable("AIRWAVE_SEED_DEMO") ?? "0").Trim() is "1" or "true" or "TRUE" or "yes";
var webDir = Environment.GetEnvironmentVariable("AIRWAVE_WEB_DIR")
    ?? Path.GetFullPath(Path.Combine(Directory.GetCurrentDirectory(), "..", "server", "web"));
if (!Directory.Exists(webDir))
{
    var alt = Path.GetFullPath(Path.Combine(Directory.GetCurrentDirectory(), "server", "web"));
    if (Directory.Exists(alt)) webDir = alt;
}
var presetsPath = Environment.GetEnvironmentVariable("AIRWAVE_PRESETS_PATH")
    ?? Path.GetFullPath(Path.Combine(Directory.GetCurrentDirectory(), "..", "shared", "presets", "uk_eu_nafrica.json"));
if (!File.Exists(presetsPath))
{
    var altP = Path.GetFullPath(Path.Combine(Directory.GetCurrentDirectory(), "shared", "presets", "uk_eu_nafrica.json"));
    if (File.Exists(altP)) presetsPath = altP;
}

var broker = new SseBroker();
var cotBroadcaster = new CotBroadcaster();
var cotTcpPort = int.TryParse(Environment.GetEnvironmentVariable("AIRWAVE_COT_TCP_PORT"), out var cp) && cp is >= 1 and <= 65535 ? cp : 0;
using var store = new ArchiveStore(dataDir, broker, cotBroadcaster);
if (seedDemo) DemoSeed.SeedIfEmpty(store);
using var httpHandler = new SocketsHttpHandler
{
    AllowAutoRedirect = false,
    PooledConnectionLifetime = TimeSpan.FromMinutes(2)
};
using var httpClient = new HttpClient(httpHandler) { Timeout = TimeSpan.FromSeconds(120) };

static IReadOnlyList<string> BuildCotSnapshot(ArchiveStore s, string? tripId, int limit, int staleSeconds)
{
    var events = new List<string>();
    var txs = s.ListTransmissions(null, null, null, null, null, null, null, null, null, null, tripId, null, limit, 0).Items;
    foreach (var tx in txs)
    {
        if (CotEventFormatter.FormatTransmission(tx, staleSeconds) is { } xml)
            events.Add(xml);
    }
    var tels = s.ListTelemetry(tripId, null, null, null, limit).Items;
    foreach (var tp in tels)
    {
        if (CotEventFormatter.FormatTelemetry(tp, Math.Min(staleSeconds, 180)) is { } xml)
            events.Add(xml);
    }
    return events;
}

await using var cotServer = cotTcpPort > 0
    ? new CotTcpServer(cotTcpPort, cotBroadcaster, () => BuildCotSnapshot(store, null, 50, 300))
    : null;
cotServer?.Start();

var app = builder.Build();
app.Use(async (ctx, next) =>
{
    ctx.Response.Headers["X-Content-Type-Options"] = "nosniff";
    ctx.Response.Headers["X-Frame-Options"] = "DENY";
    ctx.Response.Headers["Referrer-Policy"] = "same-origin";
    await next();
});

static IResult JsonError(int status, string detail) =>
    Results.Json(new ErrorResponse { Detail = detail }, AppJsonContext.Default.ErrorResponse, statusCode: status);

static IResult? CheckAuth(HttpRequest req, string token)
{
    if (string.IsNullOrEmpty(token)) return null;
    var hdr = req.Headers.Authorization.ToString();
    if (!hdr.StartsWith("Bearer ", StringComparison.OrdinalIgnoreCase))
        return JsonError(401, "Invalid or missing Bearer token");
    var provided = hdr[7..].Trim();
    var a = SHA256.HashData(Encoding.UTF8.GetBytes(provided));
    var b = SHA256.HashData(Encoding.UTF8.GetBytes(token));
    if (!CryptographicOperations.FixedTimeEquals(a, b))
        return JsonError(401, "Invalid or missing Bearer token");
    return null;
}

static async Task<byte[]?> ReadBoundedBytesAsync(IFormFile file, long maxBytes, CancellationToken ct)
{
    if (file.Length > maxBytes) return null;
    await using var stream = file.OpenReadStream();
    using var ms = new MemoryStream(file.Length > 0 ? (int)Math.Min(file.Length, maxBytes) : 0);
    var buffer = new byte[65536];
    long total = 0;
    while (true)
    {
        var read = await stream.ReadAsync(buffer.AsMemory(0, buffer.Length), ct);
        if (read == 0) break;
        total += read;
        if (total > maxBytes) return null;
        ms.Write(buffer, 0, read);
    }
    return ms.ToArray();
}

static double? QD(IQueryCollection q, string key) =>
    double.TryParse(q[key], System.Globalization.CultureInfo.InvariantCulture, out var v) && double.IsFinite(v) ? v : null;
static string? QS(IQueryCollection q, string key) =>
    string.IsNullOrWhiteSpace(q[key]) ? null : q[key].ToString();

app.MapGet("/favicon.ico", () => Results.NoContent());
app.MapGet("/api/v1/health", () => Results.Json(new HealthResponse(), AppJsonContext.Default.HealthResponse));

app.MapGet("/api/v1/sync/status", (HttpRequest req) =>
{
    if (CheckAuth(req, apiToken) is { } err) return err;
    var body = store.GetSyncStatus(QS(req.Query, "device_id"), !string.IsNullOrEmpty(apiToken), !string.IsNullOrEmpty(whisperUrl));
    return Results.Json(body, AppJsonContext.Default.SyncStatusResponse);
});

app.MapPost("/api/v1/sync/batch", async (HttpRequest req) =>
{
    if (CheckAuth(req, apiToken) is { } err) return err;
    SyncBatchRequest? body;
    try
    {
        body = await JsonSerializer.DeserializeAsync(req.Body, AppJsonContext.Default.SyncBatchRequest, req.HttpContext.RequestAborted);
    }
    catch (JsonException)
    {
        return JsonError(400, "Invalid JSON payload");
    }
    if (body is null) return JsonError(400, "Invalid JSON payload");
    var res = store.SyncBatch(body);
    return Results.Json(res, AppJsonContext.Default.SyncBatchResponse);
});

app.MapPost("/api/v1/sync/audio/{clientUuid}", async (string clientUuid, HttpRequest req) =>
{
    if (CheckAuth(req, apiToken) is { } err) return err;
    var variant = QS(req.Query, "variant") ?? "denoised";
    if (variant is not ("raw" or "denoised"))
        return JsonError(400, "Invalid variant");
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
    var bytes = await ReadBoundedBytesAsync(file, MaxAudioBytes, req.HttpContext.RequestAborted);
    if (bytes is null) return JsonError(413, "Audio file exceeds 25 MB limit");
    var shaHdr = req.Headers["X-Content-SHA256"].FirstOrDefault();
    var (status, resp, msg) = store.SaveAudio(clientUuid, variant, file.FileName, bytes, shaHdr);
    if (status != 200 || resp is null)
        return JsonError(status, msg ?? "Upload failed");
    return Results.Json(resp, AppJsonContext.Default.AudioUploadResponse);
});

app.MapGet("/api/v1/transmissions", (HttpRequest req) =>
{
    var q = req.Query;
    var limit = int.TryParse(q["limit"], out var l) ? Math.Clamp(l, 1, 1000) : 200;
    var offset = int.TryParse(q["offset"], out var o) ? Math.Max(0, o) : 0;
    bool? starred = bool.TryParse(q["starred"], out var st) ? st : null;
    var res = store.ListTransmissions(QS(q, "q"), QD(q, "min_lat"), QD(q, "max_lat"), QD(q, "min_lon"), QD(q, "max_lon"),
        QS(q, "start_utc"), QS(q, "end_utc"), QS(q, "band"), QS(q, "mode"), QS(q, "urgency"), QS(q, "trip_id"), starred, limit, offset);
    return Results.Json(res, AppJsonContext.Default.TransmissionListResponse);
});

app.MapGet("/api/v1/transmissions/timeline", (HttpRequest req) =>
{
    var q = req.Query;
    var buckets = int.TryParse(q["buckets"], out var b) ? Math.Clamp(b, 6, 120) : 32;
    var res = store.GetTimeline(QS(q, "q"), QD(q, "min_lat"), QD(q, "max_lat"), QD(q, "min_lon"), QD(q, "max_lon"),
        QS(q, "band"), QS(q, "mode"), QS(q, "urgency"), QS(q, "trip_id"), buckets);
    return Results.Json(res, AppJsonContext.Default.TimelineResponse);
});

app.MapGet("/api/v1/transmissions/{id:long}", (long id) =>
{
    var item = store.GetTransmission(id);
    return item is null ? JsonError(404, "Transmission not found")
        : Results.Json(item, AppJsonContext.Default.TransmissionDto);
});

app.MapPatch("/api/v1/transmissions/{id:long}", async (long id, HttpRequest req) =>
{
    if (CheckAuth(req, apiToken) is { } err) return err;
    TransmissionPatchRequest? body;
    try
    {
        body = await JsonSerializer.DeserializeAsync(req.Body, AppJsonContext.Default.TransmissionPatchRequest, req.HttpContext.RequestAborted);
    }
    catch (JsonException)
    {
        return JsonError(400, "Invalid JSON");
    }
    if (body is null) return JsonError(400, "Invalid JSON");
    var updated = store.PatchTransmission(id, body);
    return updated is null ? JsonError(404, "Transmission not found")
        : Results.Json(updated, AppJsonContext.Default.TransmissionDto);
});

app.MapGet("/api/v1/transmissions/{id:long}/audio", (long id, HttpRequest req) =>
{
    var variant = QS(req.Query, "variant") ?? "denoised";
    if (variant is not ("raw" or "denoised"))
        return JsonError(400, "Invalid variant");
    var path = store.GetAudioFilePath(id, variant);
    if (path is null) return JsonError(404, "No audio clip stored");
    var mime = Path.GetExtension(path).ToLowerInvariant() switch
    {
        ".wav" => "audio/wav",
        ".opus" or ".ogg" => "audio/ogg",
        ".flac" => "audio/flac",
        ".m4a" => "audio/mp4",
        _ => "application/octet-stream"
    };
    return Results.File(path, contentType: mime, fileDownloadName: Path.GetFileName(path));
});

app.MapPost("/api/v1/transmissions/{id:long}/retranscribe", async (long id, HttpContext ctx) =>
{
    if (CheckAuth(ctx.Request, apiToken) is { } err) return err;
    if (string.IsNullOrEmpty(whisperUrl))
        return JsonError(503, "Server re-transcription disabled. Set AIRWAVE_WHISPER_URL to a faster-whisper endpoint.");

    var tx = store.GetTransmission(id);
    if (tx is null) return JsonError(404, "Transmission not found");
    var audioPath = store.GetAudioFilePath(id, "denoised");
    if (audioPath is null) return JsonError(404, "No audio clip stored");

    var lang = string.IsNullOrWhiteSpace(tx.Language) ? "en" : tx.Language;
    using var form = new MultipartFormDataContent();
    form.Add(new StringContent(lang), "language");
    var bytes = await File.ReadAllBytesAsync(audioPath, ctx.RequestAborted);
    form.Add(new ByteArrayContent(bytes), "file", Path.GetFileName(audioPath));

    HttpResponseMessage resp;
    try
    {
        resp = await httpClient.PostAsync(whisperUrl, form, ctx.RequestAborted);
    }
    catch (TaskCanceledException) when (!ctx.RequestAborted.IsCancellationRequested)
    {
        return JsonError(504, "Whisper endpoint timed out");
    }
    catch (HttpRequestException ex)
    {
        return JsonError(502, $"Whisper endpoint error: {ex.Message}");
    }

    using (resp)
    {
        if (!resp.IsSuccessStatusCode)
            return JsonError(502, $"Whisper endpoint HTTP {(int)resp.StatusCode}");

        string text;
        string? respLang = null;
        try
        {
            using var doc = JsonDocument.Parse(await resp.Content.ReadAsStringAsync(ctx.RequestAborted));
            text = doc.RootElement.TryGetProperty("text", out var te) && te.ValueKind == JsonValueKind.String
                ? (te.GetString() ?? "").Trim() : "";
            if (doc.RootElement.TryGetProperty("language", out var le) && le.ValueKind == JsonValueKind.String)
                respLang = le.GetString();
        }
        catch (JsonException)
        {
            return JsonError(502, "Whisper endpoint returned invalid JSON");
        }
        if (string.IsNullOrEmpty(text))
            return JsonError(502, "Whisper endpoint returned empty transcript");

        var updated = store.UpdateTranscript(id, text, "server_whisper", respLang);
        if (updated is null) return JsonError(404, "Transmission not found");
        broker.Publish("transmission_updated", JsonSerializer.Serialize(new SseTxIdEvent { TxId = id }, AppJsonContext.Default.SseTxIdEvent));
        return Results.Json(updated, AppJsonContext.Default.TransmissionDto);
    }
});

app.MapGet("/api/v1/presets", (HttpRequest req) =>
{
    var list = File.Exists(presetsPath)
        ? JsonSerializer.Deserialize(File.ReadAllText(presetsPath), ExtraJsonContext.Default.ListPresetDto) ?? []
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
    var list = File.Exists(presetsPath)
        ? JsonSerializer.Deserialize(File.ReadAllText(presetsPath), ExtraJsonContext.Default.ListPresetDto) ?? []
        : [];
    ctx.Response.Headers.ContentDisposition = "attachment; filename=\"airwave_presets_chirp.csv\"";
    return Results.Text(SidecarParsers.BuildChirpCsv(list), "text/csv; charset=utf-8");
});

app.MapPost("/api/v1/ingest/rtl433", async (HttpRequest req) =>
{
    if (CheckAuth(req, apiToken) is { } err) return err;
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
        return Results.Json(new IngestResultResponse { Accepted = res.TelemetryAccepted, Duplicates = res.TelemetryDuplicates, Source = "rtl_433" }, ExtraJsonContext.Default.IngestResultResponse);
    }
});

app.MapPost("/api/v1/ingest/ais", async (HttpRequest req) =>
{
    if (CheckAuth(req, apiToken) is { } err) return err;
    AisIngestRequest? body;
    try
    {
        body = await JsonSerializer.DeserializeAsync(req.Body, ExtraJsonContext.Default.AisIngestRequest, req.HttpContext.RequestAborted);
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
    return Results.Json(new IngestResultResponse { Accepted = res.TelemetryAccepted, Duplicates = res.TelemetryDuplicates, Source = "AIS" }, ExtraJsonContext.Default.IngestResultResponse);
});

app.MapPost("/api/v1/ingest/acars", async (HttpRequest req) =>
{
    if (CheckAuth(req, apiToken) is { } err) return err;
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
        return Results.Json(new IngestResultResponse { Accepted = res.TelemetryAccepted, Duplicates = res.TelemetryDuplicates, Source = "ACARS" }, ExtraJsonContext.Default.IngestResultResponse);
    }
});

// Rdio Scanner compatible ingestion endpoint (Trunk-Recorder, SDRTrunk, RTLSDR-Airband, DSDPlus)
app.MapPost("/api/call-upload", async (HttpRequest req) =>
{
    if (CheckAuth(req, apiToken) is { } err) return err;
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
        var read = await ReadBoundedBytesAsync(audio, MaxAudioBytes, req.HttpContext.RequestAborted);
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
    return Results.Json(new RdioCallUploadResponse { Status = "ok", ClientUuid = uuid, AudioBytes = audioBytes.Length }, ExtraJsonContext.Default.RdioCallUploadResponse);
});

app.MapGet("/api/v1/analytics/followers", (HttpRequest req) =>
{
    var hours = double.TryParse(req.Query["hours"], CultureInfo.InvariantCulture, out var h) ? Math.Clamp(h, 0.25, 168.0) : 2.0;
    var minLoc = int.TryParse(req.Query["min_locations"], out var m) ? Math.Clamp(m, 2, 20) : 3;
    return Results.Json(store.GetFollowerAlerts(hours, minLoc), ExtraJsonContext.Default.FollowerAlertsResponse);
});

app.MapPost("/api/v1/analytics/camp-diff", async (HttpRequest req) =>
{
    if (CheckAuth(req, apiToken) is { } err) return err;
    CampDiffRequest? body;
    try
    {
        body = await JsonSerializer.DeserializeAsync(req.Body, ExtraJsonContext.Default.CampDiffRequest, req.HttpContext.RequestAborted);
    }
    catch (JsonException)
    {
        return JsonError(400, "Invalid JSON");
    }
    if (body is null) return JsonError(400, "Invalid JSON");
    return Results.Json(SidecarParsers.ComputeCampDiff(body), ExtraJsonContext.Default.CampDiffResponse);
});

app.MapGet("/api/v1/transmissions/{id:long}/rssi-trend", (long id, HttpRequest req) =>
{
    var tol = long.TryParse(req.Query["freq_tolerance_hz"], out var t) ? Math.Clamp(t, 100, 100000) : 5000;
    var res = store.GetRssiTrend(id, tol);
    return res is null ? JsonError(404, "Transmission not found")
        : Results.Json(res, AppJsonContext.Default.RssiTrendResponse);
});

app.MapDelete("/api/v1/transmissions/{id:long}", (long id, HttpRequest req) =>
{
    if (CheckAuth(req, apiToken) is { } err) return err;
    var res = store.DeleteTransmission(id);
    return res is null ? JsonError(404, "Transmission not found")
        : Results.Json(res, AppJsonContext.Default.DeleteResponse);
});

app.MapGet("/api/v1/telemetry", (HttpRequest req) =>
{
    var q = req.Query;
    var limit = int.TryParse(q["limit"], out var l) ? Math.Clamp(l, 1, 2000) : 500;
    var res = store.ListTelemetry(QS(q, "trip_id"), QS(q, "source"), QS(q, "start_utc"), QS(q, "end_utc"), limit);
    return Results.Json(res, AppJsonContext.Default.TelemetryListResponse);
});

app.MapGet("/api/v1/trips", () => Results.Json(store.ListTrips(), AppJsonContext.Default.TripListResponse));

app.MapGet("/api/v1/trips/{tripId}/digest", (string tripId) =>
{
    var d = store.GetTripDigest(tripId);
    return d is null ? JsonError(404, "Trip not found")
        : Results.Json(d, AppJsonContext.Default.TripDigestResponse);
});

app.MapGet("/api/v1/devices", () => Results.Json(store.ListDevices(), AppJsonContext.Default.DeviceListResponse));
app.MapGet("/api/v1/rfi-masks", () => Results.Json(store.ListRfiMasks(), AppJsonContext.Default.RfiMaskListResponse));
app.MapGet("/api/v1/stats/bands", () => Results.Json(store.GetStatsBands(), AppJsonContext.Default.StatsBandsResponse));

app.MapGet("/api/v1/export/geojson", (HttpRequest req) =>
{
    var q = req.Query;
    bool? starred = bool.TryParse(q["starred"], out var st) ? st : null;
    var rows = store.ListTransmissions(QS(q, "q"), QD(q, "min_lat"), QD(q, "max_lat"), QD(q, "min_lon"), QD(q, "max_lon"),
        QS(q, "start_utc"), QS(q, "end_utc"), QS(q, "band"), QS(q, "mode"), QS(q, "urgency"), QS(q, "trip_id"), starred, 1000, 0).Items;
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
            w.WriteNumberValue(it.Lon.Value); w.WriteNumberValue(it.Lat.Value);
            w.WriteNumberValue(it.AltM.HasValue && double.IsFinite(it.AltM.Value) ? it.AltM.Value : 0.0);
            w.WriteEndArray();
            w.WriteEndObject();
            w.WriteStartObject("properties");
            w.WriteNumber("id", it.Id); w.WriteString("channel_label", it.ChannelLabel);
            w.WriteString("band", it.Band); w.WriteString("urgency", it.Urgency); w.WriteString("transcript", it.Transcript);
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
    var rows = store.ListTransmissions(QS(q, "q"), QD(q, "min_lat"), QD(q, "max_lat"), QD(q, "min_lon"), QD(q, "max_lon"),
        QS(q, "start_utc"), QS(q, "end_utc"), QS(q, "band"), QS(q, "mode"), QS(q, "urgency"), QS(q, "trip_id"), starred, 1000, 0).Items;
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
    var rows = store.ListTransmissions(QS(q, "q"), QD(q, "min_lat"), QD(q, "max_lat"), QD(q, "min_lon"), QD(q, "max_lon"),
        QS(q, "start_utc"), QS(q, "end_utc"), QS(q, "band"), QS(q, "mode"), QS(q, "urgency"), QS(q, "trip_id"), starred, 1000, 0).Items;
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

app.MapGet("/api/v1/events", async (HttpContext ctx) =>
{
    ctx.Response.Headers.ContentType = "text/event-stream";
    ctx.Response.Headers.CacheControl = "no-cache";
    ctx.Response.Headers["X-Accel-Buffering"] = "no";
    var reader = broker.Subscribe(out var channel);
    try
    {
        await ctx.Response.WriteAsync("event: connected\ndata: {\"status\":\"ok\"}\n\n", ctx.RequestAborted);
        await ctx.Response.Body.FlushAsync(ctx.RequestAborted);
        while (!ctx.RequestAborted.IsCancellationRequested)
        {
            using var cts = CancellationTokenSource.CreateLinkedTokenSource(ctx.RequestAborted);
            cts.CancelAfter(TimeSpan.FromSeconds(15));
            try
            {
                if (await reader.WaitToReadAsync(cts.Token))
                {
                    while (reader.TryRead(out var msg))
                        await ctx.Response.WriteAsync(msg, ctx.RequestAborted);
                    await ctx.Response.Body.FlushAsync(ctx.RequestAborted);
                }
                else
                {
                    break;
                }
            }
            catch (OperationCanceledException) when (!ctx.RequestAborted.IsCancellationRequested)
            {
                await ctx.Response.WriteAsync(": keepalive\n\n", ctx.RequestAborted);
                await ctx.Response.Body.FlushAsync(ctx.RequestAborted);
            }
        }
    }
    catch (OperationCanceledException) { }
    catch (IOException) { }
    catch (ObjectDisposedException) { }
    finally
    {
        broker.Unsubscribe(channel);
    }
});

if (Directory.Exists(webDir))
{
    app.UseStaticFiles(new StaticFileOptions
    {
        FileProvider = new PhysicalFileProvider(webDir),
        RequestPath = "/static"
    });
    app.MapGet("/", () => Results.File(Path.Combine(webDir, "index.html"), "text/html; charset=utf-8"));
}

app.Run();
