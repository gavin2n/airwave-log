using System.Globalization;
using System.Text.RegularExpressions;
using System.Threading.Channels;

namespace AirwaveLog.Server;

internal static partial class Analyzer
{
    [GeneratedRegex(@"\b(?:MAYDAY|PAN-PAN|PAN PAN|MEDEVAC|MAN OVERBOARD|FLASH FLOOD|ROLLOVER|EMERGENCY|FIRE|SINKING|DISTRESS)\b")]
    private static partial Regex EmergencyKeywordRegex();

    [GeneratedRegex(@"\b(?:SECURITE|GALE WARNING|SMALL CRAFT WARNING|ROAD CLOSED|CONVOY|BOGGED|RECOVERY|ACCIDENT|BREAKDOWN|WIND SHEAR|SOFT SAND|CLOSE CALL|UNKNOWN SIGNAL)\b")]
    private static partial Regex WatchKeywordRegex();

    [GeneratedRegex(@"^[A-Za-z0-9_-]{4,128}\z")]
    private static partial Regex SafeUuidRegex();

    [GeneratedRegex(@"\b(?:BAW\d{1,4}|RYR\d{1,4}|EZY\d{1,4}|RAM\d{1,4}|AFR\d{1,4}|KLM\d{1,4}|DLH\d{1,4}|IBE\d{1,4}|VIR\d{1,4}|SHT\d{1,4}|G-[A-Z]{4}|F-[A-Z]{4}|EC-[A-Z]{3}|CN-[A-Z]{3}|CN8[A-Z0-9-]{1,4}|M0[A-Z0-9]{2,4}|G0[A-Z0-9]{2,4}|EA7[A-Z0-9]{2,4})\b")]
    private static partial Regex CallsignRegex();

    [GeneratedRegex(@"\b(?:MV|SV|FV|MS)\s+[A-Z][A-Za-z0-9]+(?:\s+[A-Z][A-Za-z0-9]+)?")]
    private static partial Regex VesselRegex();

    [GeneratedRegex(@"\bMMSI\s*(\d{9})\b", RegexOptions.IgnoreCase)]
    private static partial Regex MmsiRegex();

    [GeneratedRegex(@"\b(\d{2,4}\.\d{1,4})\s*(?:MHz|kHz)?\b", RegexOptions.IgnoreCase)]
    private static partial Regex FreqRegex();

    [GeneratedRegex(@"[A-Za-z0-9_-]+")]
    private static partial Regex TokenRegex();

    public static bool IsSafeUuid(string? uuid) =>
        !string.IsNullOrEmpty(uuid) && SafeUuidRegex().IsMatch(uuid);

    public static (string Urgency, List<string> Keywords, Dictionary<string, List<string>> Entities) Analyze(string transcript)
    {
        var text = transcript ?? "";
        var upper = text.ToUpperInvariant();
        var emerg = EmergencyKeywordRegex().Matches(upper).Select(m => m.Value).Distinct(StringComparer.Ordinal).ToList();
        var watch = WatchKeywordRegex().Matches(upper).Select(m => m.Value).Distinct(StringComparer.Ordinal).ToList();
        var keywords = emerg.Concat(watch).Distinct(StringComparer.Ordinal).OrderBy(k => k, StringComparer.Ordinal).ToList();
        var urgency = emerg.Count > 0 ? "EMERGENCY" : watch.Count > 0 ? "WATCH" : "NORMAL";

        var entities = new Dictionary<string, List<string>>();
        var callsigns = CallsignRegex().Matches(upper).Select(m => m.Value).Distinct().OrderBy(s => s).ToList();
        var vessels = VesselRegex().Matches(text).Select(m => m.Value).Distinct().OrderBy(s => s).ToList();
        var mmsis = MmsiRegex().Matches(text).Select(m => m.Groups[1].Value).Distinct().OrderBy(s => s).ToList();
        var freqs = FreqRegex().Matches(text).Select(m => m.Groups[1].Value).Distinct().OrderBy(s => s).ToList();
        if (callsigns.Count > 0) entities["callsigns"] = callsigns;
        if (vessels.Count > 0) entities["vessels"] = vessels;
        if (mmsis.Count > 0) entities["mmsi"] = mmsis;
        if (freqs.Count > 0) entities["frequencies"] = freqs;
        return (urgency, keywords, entities);
    }

    public static string SanitizeFtsQuery(string raw)
    {
        var tokens = TokenRegex().Matches(raw.Trim()).Take(16).Select(m => $"\"{m.Value}\"*").ToList();
        return string.Join(' ', tokens);
    }

    public static string FormatUtc(DateTimeOffset? dt = null)
    {
        var v = (dt ?? DateTimeOffset.UtcNow).ToUniversalTime();
        return v.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture);
    }

    public static DateTimeOffset ParseUtc(string raw)
    {
        if (DateTimeOffset.TryParse(raw.Trim(), CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var dto))
            return dto;
        return DateTimeOffset.UtcNow;
    }
}

internal sealed class SseBroker
{
    private readonly object _gate = new();
    private readonly List<Channel<string>> _clients = [];

    public ChannelReader<string> Subscribe(out Channel<string> channel)
    {
        channel = Channel.CreateBounded<string>(new BoundedChannelOptions(64) { FullMode = BoundedChannelFullMode.DropOldest });
        lock (_gate) _clients.Add(channel);
        return channel.Reader;
    }

    public void Unsubscribe(Channel<string> channel)
    {
        lock (_gate) _clients.Remove(channel);
        channel.Writer.TryComplete();
    }

    public void Publish(string eventName, string jsonData)
    {
        var frame = $"event: {eventName}\ndata: {jsonData}\n\n";
        lock (_gate)
        {
            foreach (var ch in _clients) ch.Writer.TryWrite(frame);
        }
    }
}
