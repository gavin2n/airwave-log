using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace AirwaveLog.Server;

// ---- Additional AOT-Safe DTOs for Ingest, Analytics, Presets & Call-Upload ----

public sealed class PresetDto
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("freq_hz")] public long FreqHz { get; set; }
    [JsonPropertyName("modulation")] public string Modulation { get; set; } = "NFM";
    [JsonPropertyName("bandwidth_hz")] public long BandwidthHz { get; set; }
    [JsonPropertyName("ctcss_hz")] public double? CtcssHz { get; set; }
    [JsonPropertyName("label")] public string Label { get; set; } = "";
    [JsonPropertyName("band")] public string Band { get; set; } = "";
    [JsonPropertyName("regions")] public List<string> Regions { get; set; } = [];
    [JsonPropertyName("modes")] public List<string> Modes { get; set; } = [];
    [JsonPropertyName("priority")] public bool Priority { get; set; }
    [JsonPropertyName("whisper_prompt_hint")] public string WhisperPromptHint { get; set; } = "";
}

public sealed class PresetsListResponse
{
    [JsonPropertyName("total")] public int Total { get; set; }
    [JsonPropertyName("items")] public List<PresetDto> Items { get; set; } = [];
}

public sealed class AisIngestRequest
{
    [JsonPropertyName("sentences")] public List<string> Sentences { get; set; } = [];
    [JsonPropertyName("trip_id")] public string? TripId { get; set; }
    [JsonPropertyName("device_id")] public string? DeviceId { get; set; }
    [JsonPropertyName("observed_utc")] public string? ObservedUtc { get; set; }
}

public sealed class IngestResultResponse
{
    [JsonPropertyName("accepted")] public int Accepted { get; set; }
    [JsonPropertyName("duplicates")] public int Duplicates { get; set; }
    [JsonPropertyName("source")] public string Source { get; set; } = "";
}

public sealed class FollowerAlertDto
{
    [JsonPropertyName("source")] public string Source { get; set; } = "";
    [JsonPropertyName("target_id")] public string TargetId { get; set; } = "";
    [JsonPropertyName("callsign_or_name")] public string CallsignOrName { get; set; } = "";
    [JsonPropertyName("distinct_locations")] public int DistinctLocations { get; set; }
    [JsonPropertyName("observations")] public int Observations { get; set; }
    [JsonPropertyName("first_seen_utc")] public string FirstSeenUtc { get; set; } = "";
    [JsonPropertyName("last_seen_utc")] public string LastSeenUtc { get; set; } = "";
}

public sealed class FollowerAlertsResponse
{
    [JsonPropertyName("window_hours")] public double WindowHours { get; set; }
    [JsonPropertyName("min_locations")] public int MinLocations { get; set; }
    [JsonPropertyName("alerts")] public List<FollowerAlertDto> Alerts { get; set; } = [];
}

public sealed class CampDiffRequest
{
    [JsonPropertyName("baseline_ids")] public List<string> BaselineIds { get; set; } = [];
    [JsonPropertyName("current_ids")] public List<string> CurrentIds { get; set; } = [];
}

public sealed class CampDiffResponse
{
    [JsonPropertyName("new_targets")] public List<string> NewTargets { get; set; } = [];
    [JsonPropertyName("gone_targets")] public List<string> GoneTargets { get; set; } = [];
    [JsonPropertyName("recurring_targets")] public List<string> RecurringTargets { get; set; } = [];
}

public sealed class RdioCallUploadResponse
{
    [JsonPropertyName("status")] public string Status { get; set; } = "ok";
    [JsonPropertyName("client_uuid")] public string ClientUuid { get; set; } = "";
    [JsonPropertyName("audio_bytes")] public long AudioBytes { get; set; }
}

public sealed class ChirpImportItemDto
{
    [JsonPropertyName("label")] public string Label { get; set; } = "";
    [JsonPropertyName("freq_hz")] public long FreqHz { get; set; }
    [JsonPropertyName("modulation")] public string Modulation { get; set; } = "NFM";
    [JsonPropertyName("bandwidth_hz")] public long BandwidthHz { get; set; } = 12500;
    [JsonPropertyName("comment")] public string Comment { get; set; } = "";
}

public sealed class ChirpImportResponse
{
    [JsonPropertyName("parsed")] public int Parsed { get; set; }
    [JsonPropertyName("items")] public List<ChirpImportItemDto> Items { get; set; } = [];
}

[JsonSerializable(typeof(List<PresetDto>))]
[JsonSerializable(typeof(PresetsListResponse))]
[JsonSerializable(typeof(AisIngestRequest))]
[JsonSerializable(typeof(IngestResultResponse))]
[JsonSerializable(typeof(FollowerAlertsResponse))]
[JsonSerializable(typeof(CampDiffRequest))]
[JsonSerializable(typeof(CampDiffResponse))]
[JsonSerializable(typeof(RdioCallUploadResponse))]
[JsonSerializable(typeof(ChirpImportItemDto))]
[JsonSerializable(typeof(ChirpImportResponse))]
[JsonSerializable(typeof(JsonElement))]
public partial class ExtraJsonContext : JsonSerializerContext;

// ---- Sidecar Ingest Decoders (rtl_433, AIS !AIVDM, ACARS/VDL2 JSON) ----

internal static class SidecarParsers
{
    private static string IsoNow() => Analyzer.FormatUtc();

    private static string GetStr(JsonElement obj, string prop) =>
        obj.ValueKind == JsonValueKind.Object && obj.TryGetProperty(prop, out var el) && el.ValueKind == JsonValueKind.String
            ? (el.GetString() ?? "")
            : "";

    internal static string CsvCell(string? raw)
    {
        var s = (raw ?? "").Replace('\r', ' ').Replace('\n', ' ');
        if (s.Length > 0 && (s[0] is '=' or '+' or '-' or '@' or '\t'))
            s = "'" + s;
        return "\"" + s.Replace("\"", "\"\"") + "\"";
    }

    public static TelemetryPayload? ParseRtl433(JsonElement el, string? tripId = null)
    {
        if (el.ValueKind != JsonValueKind.Object) return null;
        var model = GetStr(el, "model").Trim();
        if (string.IsNullOrEmpty(model)) return null;

        var id = el.TryGetProperty("id", out var idEl) ? idEl.ToString() : "unknown";
        var typ = GetStr(el, "type").ToUpperInvariant();
        var category = (typ == "TPMS" || model.Contains("TPMS", StringComparison.OrdinalIgnoreCase) || el.TryGetProperty("pressure_kPa", out _) || el.TryGetProperty("pressure_PSI", out _))
            ? "TPMS"
            : (model.Contains("meter", StringComparison.OrdinalIgnoreCase) || el.TryGetProperty("consumption", out _)) ? "METER"
            : (el.TryGetProperty("temperature_C", out _) || el.TryGetProperty("temperature_F", out _) || el.TryGetProperty("humidity", out _)) ? "WEATHER"
            : "ISM";

        var observed = IsoNow();
        var rawTime = GetStr(el, "time").Trim().Replace(' ', 'T');
        if (rawTime.Length >= 10)
        {
            var hasTz = rawTime.EndsWith('Z') || (rawTime.Length > 10 && rawTime[10..].IndexOfAny(['+', '-']) >= 0);
            observed = hasTz ? rawTime : rawTime + "Z";
        }

        var uuid = $"rtl433-{category.ToLowerInvariant()}-{model}-{id}-{observed}".Replace(' ', '_').Replace(':', '-');
        return new TelemetryPayload
        {
            ClientUuid = uuid.Length > 120 ? uuid[..120] : uuid,
            TripId = tripId,
            Source = category,
            TargetId = $"{model}:{id}",
            CallsignOrName = $"{model} #{id}",
            ObservedUtc = observed,
            Metadata = el.Clone()
        };
    }

    public static TelemetryPayload? ParseAcarsOrVdl2(JsonElement el, string? tripId = null)
    {
        if (el.ValueKind != JsonValueKind.Object) return null;
        string tail = "", flight = "", icao = "", label = "", text = "", proto = "ACARS";
        if (el.TryGetProperty("vdl2", out var vdl2) && vdl2.ValueKind == JsonValueKind.Object)
        {
            proto = "VDL2";
            if (vdl2.TryGetProperty("avlc", out var avlc) && avlc.ValueKind == JsonValueKind.Object)
            {
                if (avlc.TryGetProperty("src", out var src) && src.ValueKind == JsonValueKind.Object)
                    icao = GetStr(src, "addr").ToUpperInvariant();
                if (avlc.TryGetProperty("acars", out var ac) && ac.ValueKind == JsonValueKind.Object)
                {
                    tail = GetStr(ac, "reg").Trim().TrimStart('.');
                    flight = GetStr(ac, "flight").Trim();
                    label = GetStr(ac, "label").Trim();
                    text = GetStr(ac, "msg_text").Trim();
                }
            }
        }
        else
        {
            tail = GetStr(el, "tail").Trim().TrimStart('.');
            flight = GetStr(el, "flight").Trim();
            icao = GetStr(el, "icao").ToUpperInvariant();
            label = GetStr(el, "label").Trim();
            text = GetStr(el, "text").Trim();
        }
        if (string.IsNullOrEmpty(tail) && string.IsNullOrEmpty(flight) && string.IsNullOrEmpty(icao) && string.IsNullOrEmpty(text))
            return null;

        var observed = IsoNow();
        var target = !string.IsNullOrEmpty(icao) ? icao : (!string.IsNullOrEmpty(tail) ? tail : flight);
        var hash = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(
            Encoding.UTF8.GetBytes($"{observed}:{target}:{label}:{text}"))).ToLowerInvariant()[..16];
        return new TelemetryPayload
        {
            ClientUuid = $"{proto.ToLowerInvariant()}-{target}-{hash}".Replace(' ', '_'),
            TripId = tripId,
            Source = proto,
            TargetId = target,
            CallsignOrName = !string.IsNullOrEmpty(flight) ? flight : target,
            ObservedUtc = observed,
            Metadata = el.Clone()
        };
    }

    private static bool VerifyNmeaChecksum(string trimmed)
    {
        var starIdx = trimmed.LastIndexOf('*');
        if (starIdx < 0) return true;
        if (starIdx + 3 > trimmed.Length || (trimmed[0] != '!' && trimmed[0] != '$')) return false;
        var expectedHex = trimmed.AsSpan(starIdx + 1, 2);
        if (!byte.TryParse(expectedHex, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out var expected))
            return false;
        byte x = 0;
        for (var i = 1; i < starIdx; i++) x ^= (byte)trimmed[i];
        return x == expected;
    }

    public static TelemetryPayload? ParseAisNmea(string sentence, string? tripId = null, string? observedUtc = null)
    {
        if (string.IsNullOrWhiteSpace(sentence)) return null;
        var trimmed = sentence.Trim();
        if (!VerifyNmeaChecksum(trimmed)) return null;
        var clean = trimmed.Split('*')[0];
        var parts = clean.Split(',');
        if (parts.Length < 7 || (!parts[0].EndsWith("AIVDM", StringComparison.Ordinal) && !parts[0].EndsWith("AIVDO", StringComparison.Ordinal)))
            return null;
        var payload = parts[5];
        if (!int.TryParse(parts[6], out var fill) || fill < 0 || fill > 5) return null;
        var bits = new List<int>(payload.Length * 6);
        foreach (var ch in payload)
        {
            int v;
            if (ch is >= '0' and <= 'W') v = ch - 48;
            else if (ch is >= '`' and <= 'w') v = ch - 56;
            else return null;
            for (var s = 5; s >= 0; s--) bits.Add((v >> s) & 1);
        }
        if (fill >= bits.Count) return null;
        if (fill > 0) bits.RemoveRange(bits.Count - fill, fill);
        if (bits.Count < 168) return null;

        int U(int start, int len)
        {
            var val = 0;
            for (var i = 0; i < len; i++) val = (val << 1) | bits[start + i];
            return val;
        }
        int S(int start, int len)
        {
            var val = U(start, len);
            var sign = 1 << (len - 1);
            return (val & sign) != 0 ? val - (1 << len) : val;
        }

        var msgType = U(0, 6);
        var mmsi = U(8, 30).ToString("D9", CultureInfo.InvariantCulture);
        double? lat = null, lon = null, sog = null, cog = null, hdg = null;
        if (msgType is 1 or 2 or 3)
        {
            var s = U(50, 10) / 10.0;
            var lr = S(61, 28);
            var ar = S(89, 27);
            var c = U(116, 12) / 10.0;
            var h = U(128, 9);
            lat = ar == 0x3412140 ? null : Math.Round(ar / 600000.0, 6);
            lon = lr == 0x6791AC0 ? null : Math.Round(lr / 600000.0, 6);
            sog = s >= 102.3 ? null : s * 0.514444;
            cog = c >= 360.0 ? null : c;
            hdg = h == 511 ? null : h;
        }
        else if (msgType == 18)
        {
            var s = U(46, 10) / 10.0;
            var lr = S(57, 28);
            var ar = S(85, 27);
            var c = U(112, 12) / 10.0;
            var h = U(124, 9);
            lat = ar == 0x3412140 ? null : Math.Round(ar / 600000.0, 6);
            lon = lr == 0x6791AC0 ? null : Math.Round(lr / 600000.0, 6);
            sog = s >= 102.3 ? null : s * 0.514444;
            cog = c >= 360.0 ? null : c;
            hdg = h == 511 ? null : h;
        }
        else return null;

        if ((lat.HasValue && (lat.Value < -90.0 || lat.Value > 90.0)) ||
            (lon.HasValue && (lon.Value < -180.0 || lon.Value > 180.0)))
            return null;

        var obs = string.IsNullOrWhiteSpace(observedUtc) ? IsoNow() : observedUtc!;
        var hash = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(
            Encoding.UTF8.GetBytes($"{mmsi}:{obs}:{lat}:{lon}"))).ToLowerInvariant()[..16];
        return new TelemetryPayload
        {
            ClientUuid = $"ais-{mmsi}-{hash}",
            TripId = tripId,
            Source = "AIS",
            TargetId = mmsi,
            CallsignOrName = mmsi,
            ObservedUtc = obs,
            Lat = lat,
            Lon = lon,
            AltM = 0.0,
            HeadingDeg = hdg ?? cog,
            SpeedMps = sog
        };
    }

    public static string BuildChirpCsv(List<PresetDto> presets)
    {
        var sb = new StringBuilder();
        sb.AppendLine("Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,Mode,TStep,Skip,Comment");
        var loc = 1;
        foreach (var p in presets)
        {
            if (p.Modulation == "TELEMETRY") continue;
            var mode = p.Modulation == "AM" ? "AM" : (p.BandwidthHz <= 12500 ? "NFM" : "FM");
            var tone = p.CtcssHz.HasValue ? "Tone" : "";
            var rTone = p.CtcssHz.HasValue ? p.CtcssHz.Value.ToString("F1", CultureInfo.InvariantCulture) : "88.5";
            var name = CsvCell(p.Label);
            var comment = CsvCell($"{p.Band} [{string.Join("/", p.Regions)}]");
            sb.AppendLine($"{loc++},{name},{p.FreqHz / 1_000_000.0:F6},,0.000000,{tone},{rTone},{rTone},023,NN,{mode},6.25,,{comment}");
        }
        return sb.ToString();
    }

    private static List<string> ParseCsvLine(string line)
    {
        var fields = new List<string>();
        var sb = new StringBuilder();
        var inQuotes = false;
        for (var i = 0; i < line.Length; i++)
        {
            var ch = line[i];
            if (inQuotes)
            {
                if (ch == '"')
                {
                    if (i + 1 < line.Length && line[i + 1] == '"')
                    {
                        sb.Append('"');
                        i++;
                    }
                    else
                    {
                        inQuotes = false;
                    }
                }
                else
                {
                    sb.Append(ch);
                }
            }
            else if (ch == '"' && sb.Length == 0)
            {
                inQuotes = true;
            }
            else if (ch == ',')
            {
                fields.Add(sb.ToString());
                sb.Clear();
            }
            else
            {
                sb.Append(ch);
            }
        }
        fields.Add(sb.ToString());
        return fields;
    }

    public static ChirpImportResponse ParseChirpCsv(string raw)
    {
        var items = new List<ChirpImportItemDto>();
        if (string.IsNullOrWhiteSpace(raw)) return new ChirpImportResponse();
        var lines = raw.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');
        var headers = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        var startIdx = 0;
        for (var i = 0; i < lines.Length; i++)
        {
            if (string.IsNullOrWhiteSpace(lines[i])) continue;
            var cols = ParseCsvLine(lines[i]);
            for (var c = 0; c < cols.Count; c++)
            {
                var key = cols[c].Trim();
                if (!string.IsNullOrEmpty(key) && !headers.ContainsKey(key))
                    headers[key] = c;
            }
            startIdx = i + 1;
            break;
        }
        if (!headers.TryGetValue("Frequency", out var freqIdx))
            return new ChirpImportResponse();

        headers.TryGetValue("Name", out var nameIdx);
        var hasName = headers.ContainsKey("Name");
        headers.TryGetValue("Mode", out var modeIdx);
        var hasMode = headers.ContainsKey("Mode");
        headers.TryGetValue("Comment", out var commentIdx);
        var hasComment = headers.ContainsKey("Comment");

        for (var i = startIdx; i < lines.Length; i++)
        {
            if (string.IsNullOrWhiteSpace(lines[i])) continue;
            var cols = ParseCsvLine(lines[i]);
            if (freqIdx >= cols.Count) continue;
            var freqStr = cols[freqIdx].Trim();
            if (!double.TryParse(freqStr, NumberStyles.Float, CultureInfo.InvariantCulture, out var mhz) ||
                !double.IsFinite(mhz) || mhz <= 0)
                continue;
            var freqHz = (long)Math.Round(mhz * 1_000_000.0);
            var mode = hasMode && modeIdx < cols.Count ? cols[modeIdx].Trim().ToUpperInvariant() : "NFM";
            if (mode is not ("AM" or "NFM" or "WFM")) mode = "NFM";
            var label = hasName && nameIdx < cols.Count ? cols[nameIdx].Trim() : "";
            if (string.IsNullOrEmpty(label))
                label = $"{(freqHz / 1_000_000.0).ToString("F3", CultureInfo.InvariantCulture)} MHz";
            var comment = hasComment && commentIdx < cols.Count ? cols[commentIdx].Trim() : "";
            items.Add(new ChirpImportItemDto
            {
                Label = label,
                FreqHz = freqHz,
                Modulation = mode,
                BandwidthHz = mode == "AM" ? 25000 : 12500,
                Comment = comment
            });
        }
        return new ChirpImportResponse { Parsed = items.Count, Items = items };
    }

    public static CampDiffResponse ComputeCampDiff(CampDiffRequest req)
    {
        var baseSet = new HashSet<string>((req.BaselineIds ?? []).Where(s => !string.IsNullOrWhiteSpace(s)), StringComparer.OrdinalIgnoreCase);
        var currSet = new HashSet<string>((req.CurrentIds ?? []).Where(s => !string.IsNullOrWhiteSpace(s)), StringComparer.OrdinalIgnoreCase);
        return new CampDiffResponse
        {
            NewTargets = currSet.Except(baseSet, StringComparer.OrdinalIgnoreCase).OrderBy(s => s, StringComparer.OrdinalIgnoreCase).ToList(),
            GoneTargets = baseSet.Except(currSet, StringComparer.OrdinalIgnoreCase).OrderBy(s => s, StringComparer.OrdinalIgnoreCase).ToList(),
            RecurringTargets = currSet.Intersect(baseSet, StringComparer.OrdinalIgnoreCase).OrderBy(s => s, StringComparer.OrdinalIgnoreCase).ToList()
        };
    }
}
