using System.Text.Json;
using static AirwaveLog.Server.HttpEndpointHelpers;

namespace AirwaveLog.Server.Endpoints;

internal static class SyncEndpoints
{
    public static void Map(WebApplication app, ArchiveStore store, ServerConfig config)
    {
        app.MapGet("/favicon.ico", () => Results.NoContent());
        app.MapGet("/api/v1/health", () => Results.Json(new HealthResponse(), AppJsonContext.Default.HealthResponse));

        app.MapGet("/api/v1/sync/status", (HttpRequest req) =>
        {
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
            var body = store.GetSyncStatus(
                QS(req.Query, "device_id"),
                !string.IsNullOrEmpty(config.ApiToken),
                !string.IsNullOrEmpty(config.WhisperUrl));
            return Results.Json(body, AppJsonContext.Default.SyncStatusResponse);
        });

        app.MapPost("/api/v1/sync/batch", async (HttpRequest req) =>
        {
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
            SyncBatchRequest? body;
            try
            {
                body = await JsonSerializer.DeserializeAsync(
                    req.Body, AppJsonContext.Default.SyncBatchRequest, req.HttpContext.RequestAborted);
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
            if (CheckAuth(req, config.ApiToken) is { } err) return err;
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
            var bytes = await ReadBoundedBytesAsync(file, ServerConfig.MaxAudioBytes, req.HttpContext.RequestAborted);
            if (bytes is null) return JsonError(413, "Audio file exceeds 25 MB limit");
            var shaHdr = req.Headers["X-Content-SHA256"].FirstOrDefault();
            var (status, resp, msg) = store.SaveAudio(clientUuid, variant, file.FileName, bytes, shaHdr);
            if (status != 200 || resp is null)
                return JsonError(status, msg ?? "Upload failed");
            return Results.Json(resp, AppJsonContext.Default.AudioUploadResponse);
        });
    }
}
