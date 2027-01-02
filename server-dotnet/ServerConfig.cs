using System.Globalization;
using System.Security.Cryptography;
using System.Text;

namespace AirwaveLog.Server;

internal sealed class ServerConfig
{
    public const long MaxAudioBytes = 25 * 1024 * 1024;
    public const long MaxChirpBytes = 2 * 1024 * 1024;

    public required string DataDir { get; init; }
    public required string ApiToken { get; init; }
    public required string WhisperUrl { get; init; }
    public required bool SeedDemo { get; init; }
    public required string WebDir { get; init; }
    public required string PresetsPath { get; init; }
    public required int CotTcpPort { get; init; }

    public static ServerConfig FromEnvironment()
    {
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

        var seedDemo = (Environment.GetEnvironmentVariable("AIRWAVE_SEED_DEMO") ?? "0").Trim()
            is "1" or "true" or "TRUE" or "yes";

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

        var cotTcpPort = int.TryParse(Environment.GetEnvironmentVariable("AIRWAVE_COT_TCP_PORT"), out var cp)
            && cp is >= 1 and <= 65535 ? cp : 0;

        return new ServerConfig
        {
            DataDir = dataDir,
            ApiToken = apiToken,
            WhisperUrl = whisperUrl,
            SeedDemo = seedDemo,
            WebDir = webDir,
            PresetsPath = presetsPath,
            CotTcpPort = cotTcpPort
        };
    }
}

internal static class HttpEndpointHelpers
{
    public static IResult JsonError(int status, string detail) =>
        Results.Json(new ErrorResponse { Detail = detail }, AppJsonContext.Default.ErrorResponse, statusCode: status);

    public static IResult? CheckAuth(HttpRequest req, string token)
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

    public static async Task<byte[]?> ReadBoundedBytesAsync(IFormFile file, long maxBytes, CancellationToken ct)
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

    public static double? QD(IQueryCollection q, string key) =>
        double.TryParse(q[key], CultureInfo.InvariantCulture, out var v) && double.IsFinite(v) ? v : null;

    public static long? QL(IQueryCollection q, string key) =>
        long.TryParse(q[key], NumberStyles.Integer, CultureInfo.InvariantCulture, out var v) ? v : null;

    public static string? QS(IQueryCollection q, string key) =>
        string.IsNullOrWhiteSpace(q[key]) ? null : q[key].ToString();

    public static IReadOnlyList<string> BuildCotSnapshot(ArchiveStore s, string? tripId, int limit, int staleSeconds)
    {
        var events = new List<string>();
        var txs = s.ListTransmissions(
            q: null, minLat: null, maxLat: null, minLon: null, maxLon: null,
            startUtc: null, endUtc: null, band: null, mode: null, urgency: null,
            tripId: tripId, starred: null, limit: limit, offset: 0).Items;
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
}
