using System.Text.Json;
using static AirwaveLog.Server.HttpEndpointHelpers;

namespace AirwaveLog.Server.Endpoints;

internal static class TransmissionEndpoints
{
    public static void Map(
        WebApplication app,
        ArchiveStore store,
        SseBroker broker,
        ServerConfig config,
        HttpClient httpClient)
    {
        app.MapGet("/api/v1/transmissions", (HttpRequest req) =>
        {
            var q = req.Query;
            var limit = int.TryParse(q["limit"], out var l) ? Math.Clamp(l, 1, 1000) : 200;
            var offset = int.TryParse(q["offset"], out var o) ? Math.Max(0, o) : 0;
            bool? starred = bool.TryParse(q["starred"], out var st) ? st : null;
            var res = store.ListTransmissions(
                q: QS(q, "q"),
                minLat: QD(q, "min_lat"),
                maxLat: QD(q, "max_lat"),
                minLon: QD(q, "min_lon"),
                maxLon: QD(q, "max_lon"),
                startUtc: QS(q, "start_utc"),
                endUtc: QS(q, "end_utc"),
                band: QS(q, "band"),
                mode: QS(q, "mode"),
                urgency: QS(q, "urgency"),
                tripId: QS(q, "trip_id"),
                starred: starred,
                limit: limit,
                offset: offset,
                minFreqHz: QL(q, "min_freq_hz"),
                maxFreqHz: QL(q, "max_freq_hz"));
            return Results.Json(res, AppJsonContext.Default.TransmissionListResponse);
        });

        app.MapGet("/api/v1/transmissions/timeline", (HttpRequest req) =>
        {
            var q = req.Query;
            var buckets = int.TryParse(q["buckets"], out var b) ? Math.Clamp(b, 6, 120) : 32;
            var res = store.GetTimeline(
                QS(q, "q"), QD(q, "min_lat"), QD(q, "max_lat"), QD(q, "min_lon"), QD(q, "max_lon"),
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
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
            TransmissionPatchRequest? body;
            try
            {
                body = await JsonSerializer.DeserializeAsync(
                    req.Body, AppJsonContext.Default.TransmissionPatchRequest, req.HttpContext.RequestAborted);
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
            if (CheckAuth(ctx.Request, config.ApiToken) is { } err) return err;
            if (string.IsNullOrEmpty(config.WhisperUrl))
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
                resp = await httpClient.PostAsync(config.WhisperUrl, form, ctx.RequestAborted);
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

        app.MapGet("/api/v1/transmissions/{id:long}/rssi-trend", (long id, HttpRequest req) =>
        {
            var tol = long.TryParse(req.Query["freq_tolerance_hz"], out var t) ? Math.Clamp(t, 100, 100000) : 5000;
            var res = store.GetRssiTrend(id, tol);
            return res is null ? JsonError(404, "Transmission not found")
                : Results.Json(res, AppJsonContext.Default.RssiTrendResponse);
        });

        app.MapDelete("/api/v1/transmissions/{id:long}", (long id, HttpRequest req) =>
        {
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
            var res = store.DeleteTransmission(id);
            return res is null ? JsonError(404, "Transmission not found")
                : Results.Json(res, AppJsonContext.Default.DeleteResponse);
        });

        app.MapGet("/api/v1/telemetry", (HttpRequest req) =>
        {
            var q = req.Query;
            var limit = int.TryParse(q["limit"], out var l) ? Math.Clamp(l, 1, 2000) : 500;
            var res = store.ListTelemetry(
                QS(q, "trip_id"),
                QS(q, "source"),
                QS(q, "start_utc"),
                QS(q, "end_utc"),
                limit,
                QD(q, "min_lat"),
                QD(q, "max_lat"),
                QD(q, "min_lon"),
                QD(q, "max_lon"));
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
    }
}
