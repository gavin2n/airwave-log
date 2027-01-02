using System.Text.Json;
using System.Text.Json.Serialization;

namespace AirwaveLog.Server;

public sealed class DevicePayload
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("model")] public string Model { get; set; } = "";
    [JsonPropertyName("app_version")] public string AppVersion { get; set; } = "";
}

public sealed class TripPayload
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("mode")] public string Mode { get; set; } = "HOME";
    [JsonPropertyName("region")] public string Region { get; set; } = "UK";
    [JsonPropertyName("started_utc")] public string StartedUtc { get; set; } = "";
    [JsonPropertyName("ended_utc")] public string? EndedUtc { get; set; }
    [JsonPropertyName("notes")] public string Notes { get; set; } = "";
}

public sealed class TransmissionPayload
{
    [JsonPropertyName("client_uuid")] public string ClientUuid { get; set; } = "";
    [JsonPropertyName("trip_id")] public string? TripId { get; set; }
    [JsonPropertyName("started_utc")] public string StartedUtc { get; set; } = "";
    [JsonPropertyName("ended_utc")] public string? EndedUtc { get; set; }
    [JsonPropertyName("duration_ms")] public long DurationMs { get; set; }
    [JsonPropertyName("freq_hz")] public long FreqHz { get; set; }
    [JsonPropertyName("modulation")] public string Modulation { get; set; } = "NFM";
    [JsonPropertyName("bandwidth_hz")] public long BandwidthHz { get; set; } = 12500;
    [JsonPropertyName("channel_label")] public string ChannelLabel { get; set; } = "";
    [JsonPropertyName("band")] public string Band { get; set; } = "OTHER";
    [JsonPropertyName("mode")] public string Mode { get; set; } = "HOME";
    [JsonPropertyName("tuner_id")] public string TunerId { get; set; } = "SDR_VOICE";
    [JsonPropertyName("rssi_db")] public double? RssiDb { get; set; }
    [JsonPropertyName("snr_db")] public double? SnrDb { get; set; }
    [JsonPropertyName("lat")] public double? Lat { get; set; }
    [JsonPropertyName("lon")] public double? Lon { get; set; }
    [JsonPropertyName("alt_m")] public double? AltM { get; set; }
    [JsonPropertyName("heading_deg")] public double? HeadingDeg { get; set; }
    [JsonPropertyName("speed_mps")] public double? SpeedMps { get; set; }
    [JsonPropertyName("gps_accuracy_m")] public double? GpsAccuracyM { get; set; }
    [JsonPropertyName("transcript")] public string Transcript { get; set; } = "";
    [JsonPropertyName("transcript_source")] public string TranscriptSource { get; set; } = "device_whisper";
    [JsonPropertyName("transcript_confidence")] public double? TranscriptConfidence { get; set; }
    [JsonPropertyName("language")] public string Language { get; set; } = "en";
    [JsonPropertyName("starred")] public bool Starred { get; set; }
    [JsonPropertyName("notes")] public string Notes { get; set; } = "";
    [JsonPropertyName("has_raw_audio")] public bool HasRawAudio { get; set; }
    [JsonPropertyName("has_denoised_audio")] public bool HasDenoisedAudio { get; set; }
}

public sealed class TelemetryPayload
{
    [JsonPropertyName("client_uuid")] public string ClientUuid { get; set; } = "";
    [JsonPropertyName("trip_id")] public string? TripId { get; set; }
    [JsonPropertyName("source")] public string Source { get; set; } = "";
    [JsonPropertyName("target_id")] public string TargetId { get; set; } = "";
    [JsonPropertyName("callsign_or_name")] public string CallsignOrName { get; set; } = "";
    [JsonPropertyName("observed_utc")] public string ObservedUtc { get; set; } = "";
    [JsonPropertyName("lat")] public double? Lat { get; set; }
    [JsonPropertyName("lon")] public double? Lon { get; set; }
    [JsonPropertyName("alt_m")] public double? AltM { get; set; }
    [JsonPropertyName("heading_deg")] public double? HeadingDeg { get; set; }
    [JsonPropertyName("speed_mps")] public double? SpeedMps { get; set; }
    [JsonPropertyName("metadata")] public JsonElement? Metadata { get; set; }
}

public sealed class TrackPointPayload
{
    [JsonPropertyName("trip_id")] public string? TripId { get; set; }
    [JsonPropertyName("observed_utc")] public string ObservedUtc { get; set; } = "";
    [JsonPropertyName("lat")] public double Lat { get; set; }
    [JsonPropertyName("lon")] public double Lon { get; set; }
    [JsonPropertyName("alt_m")] public double? AltM { get; set; }
    [JsonPropertyName("heading_deg")] public double? HeadingDeg { get; set; }
    [JsonPropertyName("speed_mps")] public double? SpeedMps { get; set; }
}

public sealed class RfiMaskPayload
{
    [JsonPropertyName("vehicle_name")] public string VehicleName { get; set; } = "";
    [JsonPropertyName("calibrated_utc")] public string CalibratedUtc { get; set; } = "";
    [JsonPropertyName("bins")] public JsonElement? Bins { get; set; }
}

public sealed class SyncBatchRequest
{
    [JsonPropertyName("device")] public DevicePayload Device { get; set; } = new();
    [JsonPropertyName("trip")] public TripPayload? Trip { get; set; }
    [JsonPropertyName("transmissions")] public List<TransmissionPayload> Transmissions { get; set; } = [];
    [JsonPropertyName("telemetry_points")] public List<TelemetryPayload> TelemetryPoints { get; set; } = [];
    [JsonPropertyName("track_points")] public List<TrackPointPayload> TrackPoints { get; set; } = [];
    [JsonPropertyName("rfi_masks")] public List<RfiMaskPayload> RfiMasks { get; set; } = [];
}

public sealed class SyncBatchResponse
{
    [JsonPropertyName("accepted")] public int Accepted { get; set; }
    [JsonPropertyName("duplicates")] public int Duplicates { get; set; }
    [JsonPropertyName("telemetry_accepted")] public int TelemetryAccepted { get; set; }
    [JsonPropertyName("telemetry_duplicates")] public int TelemetryDuplicates { get; set; }
    [JsonPropertyName("track_points_accepted")] public int TrackPointsAccepted { get; set; }
    [JsonPropertyName("rfi_masks_accepted")] public int RfiMasksAccepted { get; set; }
    [JsonPropertyName("missing_audio_uuids")] public List<string> MissingAudioUuids { get; set; } = [];
    [JsonPropertyName("server_time_utc")] public string ServerTimeUtc { get; set; } = "";
}

public sealed class TransmissionPatchRequest
{
    [JsonPropertyName("starred")] public bool? Starred { get; set; }
    [JsonPropertyName("notes")] public string? Notes { get; set; }
    [JsonPropertyName("transcript")] public string? Transcript { get; set; }
}

public sealed class TransmissionDto
{
    [JsonPropertyName("id")] public long Id { get; set; }
    [JsonPropertyName("client_uuid")] public string ClientUuid { get; set; } = "";
    [JsonPropertyName("device_id")] public string? DeviceId { get; set; }
    [JsonPropertyName("trip_id")] public string? TripId { get; set; }
    [JsonPropertyName("thread_id")] public string ThreadId { get; set; } = "";
    [JsonPropertyName("started_utc")] public string StartedUtc { get; set; } = "";
    [JsonPropertyName("ended_utc")] public string EndedUtc { get; set; } = "";
    [JsonPropertyName("duration_ms")] public long DurationMs { get; set; }
    [JsonPropertyName("freq_hz")] public long FreqHz { get; set; }
    [JsonPropertyName("modulation")] public string Modulation { get; set; } = "";
    [JsonPropertyName("bandwidth_hz")] public long BandwidthHz { get; set; }
    [JsonPropertyName("channel_label")] public string ChannelLabel { get; set; } = "";
    [JsonPropertyName("band")] public string Band { get; set; } = "";
    [JsonPropertyName("mode")] public string Mode { get; set; } = "";
    [JsonPropertyName("tuner_id")] public string TunerId { get; set; } = "";
    [JsonPropertyName("rssi_db")] public double? RssiDb { get; set; }
    [JsonPropertyName("snr_db")] public double? SnrDb { get; set; }
    [JsonPropertyName("lat")] public double? Lat { get; set; }
    [JsonPropertyName("lon")] public double? Lon { get; set; }
    [JsonPropertyName("alt_m")] public double? AltM { get; set; }
    [JsonPropertyName("heading_deg")] public double? HeadingDeg { get; set; }
    [JsonPropertyName("speed_mps")] public double? SpeedMps { get; set; }
    [JsonPropertyName("gps_accuracy_m")] public double? GpsAccuracyM { get; set; }
    [JsonPropertyName("transcript")] public string Transcript { get; set; } = "";
    [JsonPropertyName("transcript_source")] public string TranscriptSource { get; set; } = "";
    [JsonPropertyName("transcript_confidence")] public double? TranscriptConfidence { get; set; }
    [JsonPropertyName("language")] public string Language { get; set; } = "en";
    [JsonPropertyName("urgency")] public string Urgency { get; set; } = "NORMAL";
    [JsonPropertyName("entities")] public Dictionary<string, List<string>> Entities { get; set; } = new();
    [JsonPropertyName("keywords")] public List<string> Keywords { get; set; } = [];
    [JsonPropertyName("starred")] public bool Starred { get; set; }
    [JsonPropertyName("notes")] public string Notes { get; set; } = "";
    [JsonPropertyName("has_raw_audio")] public bool HasRawAudio { get; set; }
    [JsonPropertyName("has_denoised_audio")] public bool HasDenoisedAudio { get; set; }
    [JsonPropertyName("audio_url")] public string? AudioUrl { get; set; }
    [JsonPropertyName("raw_audio_path")] public string? RawAudioPath { get; set; }
    [JsonPropertyName("denoised_audio_path")] public string? DenoisedAudioPath { get; set; }
    [JsonPropertyName("correlated_telemetry")] public List<TelemetryDto>? CorrelatedTelemetry { get; set; }
    [JsonPropertyName("thread")] public List<TransmissionDto>? Thread { get; set; }
}

public sealed class TelemetryDto
{
    [JsonPropertyName("id")] public long Id { get; set; }
    [JsonPropertyName("client_uuid")] public string ClientUuid { get; set; } = "";
    [JsonPropertyName("device_id")] public string? DeviceId { get; set; }
    [JsonPropertyName("trip_id")] public string? TripId { get; set; }
    [JsonPropertyName("source")] public string Source { get; set; } = "";
    [JsonPropertyName("target_id")] public string TargetId { get; set; } = "";
    [JsonPropertyName("callsign_or_name")] public string CallsignOrName { get; set; } = "";
    [JsonPropertyName("observed_utc")] public string ObservedUtc { get; set; } = "";
    [JsonPropertyName("lat")] public double? Lat { get; set; }
    [JsonPropertyName("lon")] public double? Lon { get; set; }
    [JsonPropertyName("alt_m")] public double? AltM { get; set; }
    [JsonPropertyName("heading_deg")] public double? HeadingDeg { get; set; }
    [JsonPropertyName("speed_mps")] public double? SpeedMps { get; set; }
    [JsonPropertyName("metadata")] public JsonElement Metadata { get; set; }
}

public sealed class TrackPointDto
{
    [JsonPropertyName("observed_utc")] public string ObservedUtc { get; set; } = "";
    [JsonPropertyName("lat")] public double Lat { get; set; }
    [JsonPropertyName("lon")] public double Lon { get; set; }
    [JsonPropertyName("alt_m")] public double? AltM { get; set; }
    [JsonPropertyName("heading_deg")] public double? HeadingDeg { get; set; }
    [JsonPropertyName("speed_mps")] public double? SpeedMps { get; set; }
}

public sealed class TripDto
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("device_id")] public string? DeviceId { get; set; }
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("mode")] public string Mode { get; set; } = "";
    [JsonPropertyName("region")] public string Region { get; set; } = "";
    [JsonPropertyName("started_utc")] public string StartedUtc { get; set; } = "";
    [JsonPropertyName("ended_utc")] public string? EndedUtc { get; set; }
    [JsonPropertyName("notes")] public string Notes { get; set; } = "";
    [JsonPropertyName("transmission_count")] public long TransmissionCount { get; set; }
    [JsonPropertyName("emergency_count")] public long EmergencyCount { get; set; }
    [JsonPropertyName("telemetry_count")] public long TelemetryCount { get; set; }
    [JsonPropertyName("track_points")] public List<TrackPointDto>? TrackPoints { get; set; }
}

public sealed class DeviceDto
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("model")] public string Model { get; set; } = "";
    [JsonPropertyName("app_version")] public string AppVersion { get; set; } = "";
    [JsonPropertyName("last_sync_utc")] public string? LastSyncUtc { get; set; }
    [JsonPropertyName("created_utc")] public string CreatedUtc { get; set; } = "";
    [JsonPropertyName("transmission_count")] public long TransmissionCount { get; set; }
}

public sealed class RfiMaskDto
{
    [JsonPropertyName("id")] public long Id { get; set; }
    [JsonPropertyName("device_id")] public string? DeviceId { get; set; }
    [JsonPropertyName("vehicle_name")] public string VehicleName { get; set; } = "";
    [JsonPropertyName("calibrated_utc")] public string CalibratedUtc { get; set; } = "";
    [JsonPropertyName("bins")] public JsonElement Bins { get; set; }
}

public sealed class BandStatDto
{
    [JsonPropertyName("band")] public string Band { get; set; } = "";
    [JsonPropertyName("count")] public long Count { get; set; }
    [JsonPropertyName("emergency")] public long Emergency { get; set; }
    [JsonPropertyName("watch")] public long Watch { get; set; }
    [JsonPropertyName("avg_rssi_db")] public double? AvgRssiDb { get; set; }
}

public sealed class RssiPointDto
{
    [JsonPropertyName("id")] public long Id { get; set; }
    [JsonPropertyName("started_utc")] public string StartedUtc { get; set; } = "";
    [JsonPropertyName("rssi_db")] public double? RssiDb { get; set; }
    [JsonPropertyName("snr_db")] public double? SnrDb { get; set; }
    [JsonPropertyName("lat")] public double? Lat { get; set; }
    [JsonPropertyName("lon")] public double? Lon { get; set; }
}

public sealed class TimelineBucketDto
{
    [JsonPropertyName("index")] public int Index { get; set; }
    [JsonPropertyName("start_utc")] public string StartUtc { get; set; } = "";
    [JsonPropertyName("end_utc")] public string EndUtc { get; set; } = "";
    [JsonPropertyName("count")] public int Count { get; set; }
    [JsonPropertyName("emergency")] public int Emergency { get; set; }
    [JsonPropertyName("watch")] public int Watch { get; set; }
}

public sealed class HealthResponse
{
    [JsonPropertyName("status")] public string Status { get; set; } = "ok";
    [JsonPropertyName("service")] public string Service { get; set; } = "airwave-log";
    [JsonPropertyName("runtime")] public string Runtime { get; set; } = "dotnet-aot";
}

public sealed class SyncCountsDto
{
    [JsonPropertyName("devices")] public long Devices { get; set; }
    [JsonPropertyName("trips")] public long Trips { get; set; }
    [JsonPropertyName("transmissions")] public long Transmissions { get; set; }
    [JsonPropertyName("telemetry_points")] public long TelemetryPoints { get; set; }
    [JsonPropertyName("track_points")] public long TrackPoints { get; set; }
}

public sealed class SyncCapabilitiesDto
{
    [JsonPropertyName("fts5")] public bool Fts5 { get; set; } = true;
    [JsonPropertyName("retranscribe")] public bool Retranscribe { get; set; }
    [JsonPropertyName("audio_variants")] public string[] AudioVariants { get; set; } = ["raw", "denoised"];
    [JsonPropertyName("runtime")] public string Runtime { get; set; } = "dotnet-aot";
}

public sealed class SyncStatusResponse
{
    [JsonPropertyName("status")] public string Status { get; set; } = "ok";
    [JsonPropertyName("server_time_utc")] public string ServerTimeUtc { get; set; } = "";
    [JsonPropertyName("auth_required")] public bool AuthRequired { get; set; }
    [JsonPropertyName("capabilities")] public SyncCapabilitiesDto Capabilities { get; set; } = new();
    [JsonPropertyName("counts")] public SyncCountsDto Counts { get; set; } = new();
    [JsonPropertyName("device")] public DeviceDto? Device { get; set; }
}

public sealed class AudioUploadResponse
{
    [JsonPropertyName("client_uuid")] public string ClientUuid { get; set; } = "";
    [JsonPropertyName("variant")] public string Variant { get; set; } = "";
    [JsonPropertyName("sha256")] public string Sha256 { get; set; } = "";
    [JsonPropertyName("bytes")] public long Bytes { get; set; }
    [JsonPropertyName("audio_url")] public string AudioUrl { get; set; } = "";
}

public sealed class DeleteResponse
{
    [JsonPropertyName("deleted_id")] public long DeletedId { get; set; }
    [JsonPropertyName("removed_audio_files")] public List<string> RemovedAudioFiles { get; set; } = [];
}

public sealed class TransmissionListResponse
{
    [JsonPropertyName("total")] public long Total { get; set; }
    [JsonPropertyName("limit")] public int Limit { get; set; }
    [JsonPropertyName("offset")] public int Offset { get; set; }
    [JsonPropertyName("items")] public List<TransmissionDto> Items { get; set; } = [];
}

public sealed class TimelineResponse
{
    [JsonPropertyName("min_utc")] public string? MinUtc { get; set; }
    [JsonPropertyName("max_utc")] public string? MaxUtc { get; set; }
    [JsonPropertyName("buckets")] public List<TimelineBucketDto> Buckets { get; set; } = [];
}

public sealed class TelemetryListResponse
{
    [JsonPropertyName("total")] public int Total { get; set; }
    [JsonPropertyName("items")] public List<TelemetryDto> Items { get; set; } = [];
}

public sealed class TripListResponse
{
    [JsonPropertyName("items")] public List<TripDto> Items { get; set; } = [];
}

public sealed class DeviceListResponse
{
    [JsonPropertyName("items")] public List<DeviceDto> Items { get; set; } = [];
}

public sealed class RfiMaskListResponse
{
    [JsonPropertyName("items")] public List<RfiMaskDto> Items { get; set; } = [];
}

public sealed class TopFreqDto
{
    [JsonPropertyName("freq_hz")] public long FreqHz { get; set; }
    [JsonPropertyName("channel_label")] public string ChannelLabel { get; set; } = "";
    [JsonPropertyName("band")] public string Band { get; set; } = "";
    [JsonPropertyName("count")] public long Count { get; set; }
}

public sealed class StatsBandsResponse
{
    [JsonPropertyName("by_band")] public List<BandStatDto> ByBand { get; set; } = [];
    [JsonPropertyName("top_frequencies")] public List<TopFreqDto> TopFrequencies { get; set; } = [];
}

public sealed class RssiTrendResponse
{
    [JsonPropertyName("freq_hz")] public long FreqHz { get; set; }
    [JsonPropertyName("channel_label")] public string ChannelLabel { get; set; } = "";
    [JsonPropertyName("points")] public List<RssiPointDto> Points { get; set; } = [];
}

public sealed class DigestHighlightDto
{
    [JsonPropertyName("id")] public long Id { get; set; }
    [JsonPropertyName("started_utc")] public string StartedUtc { get; set; } = "";
    [JsonPropertyName("freq_mhz")] public double FreqMhz { get; set; }
    [JsonPropertyName("channel_label")] public string ChannelLabel { get; set; } = "";
    [JsonPropertyName("urgency")] public string Urgency { get; set; } = "";
    [JsonPropertyName("transcript")] public string Transcript { get; set; } = "";
}

public sealed class TripDigestResponse
{
    [JsonPropertyName("trip")] public TripDto Trip { get; set; } = new();
    [JsonPropertyName("total_transmissions")] public int TotalTransmissions { get; set; }
    [JsonPropertyName("by_band")] public Dictionary<string, int> ByBand { get; set; } = new();
    [JsonPropertyName("by_urgency")] public Dictionary<string, int> ByUrgency { get; set; } = new();
    [JsonPropertyName("telemetry_by_source")] public Dictionary<string, int> TelemetryBySource { get; set; } = new();
    [JsonPropertyName("rfi_masks_stored")] public long RfiMasksStored { get; set; }
    [JsonPropertyName("summary")] public string Summary { get; set; } = "";
    [JsonPropertyName("highlights")] public List<DigestHighlightDto> Highlights { get; set; } = [];
}

public sealed class ErrorResponse
{
    [JsonPropertyName("detail")] public string Detail { get; set; } = "";
}

public sealed class SseSyncBatchEvent
{
    [JsonPropertyName("device_id")] public string DeviceId { get; set; } = "";
    [JsonPropertyName("accepted")] public int Accepted { get; set; }
    [JsonPropertyName("telemetry_accepted")] public int TelemetryAccepted { get; set; }
    [JsonPropertyName("track_points_accepted")] public int TrackPointsAccepted { get; set; }
    [JsonPropertyName("rfi_masks_accepted")] public int RfiMasksAccepted { get; set; }
    [JsonPropertyName("server_time_utc")] public string ServerTimeUtc { get; set; } = "";
}

public sealed class SseAudioEvent
{
    [JsonPropertyName("client_uuid")] public string ClientUuid { get; set; } = "";
    [JsonPropertyName("variant")] public string Variant { get; set; } = "";
    [JsonPropertyName("tx_id")] public long TxId { get; set; }
}

public sealed class SseTxIdEvent
{
    [JsonPropertyName("tx_id")] public long TxId { get; set; }
}

[JsonSourceGenerationOptions(DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull)]
[JsonSerializable(typeof(SyncBatchRequest))]
[JsonSerializable(typeof(SyncBatchResponse))]
[JsonSerializable(typeof(TransmissionPatchRequest))]
[JsonSerializable(typeof(TransmissionDto))]
[JsonSerializable(typeof(TransmissionListResponse))]
[JsonSerializable(typeof(TimelineResponse))]
[JsonSerializable(typeof(TelemetryListResponse))]
[JsonSerializable(typeof(TripListResponse))]
[JsonSerializable(typeof(DeviceListResponse))]
[JsonSerializable(typeof(RfiMaskListResponse))]
[JsonSerializable(typeof(StatsBandsResponse))]
[JsonSerializable(typeof(RssiTrendResponse))]
[JsonSerializable(typeof(TripDigestResponse))]
[JsonSerializable(typeof(HealthResponse))]
[JsonSerializable(typeof(SyncStatusResponse))]
[JsonSerializable(typeof(AudioUploadResponse))]
[JsonSerializable(typeof(DeleteResponse))]
[JsonSerializable(typeof(ErrorResponse))]
[JsonSerializable(typeof(SseSyncBatchEvent))]
[JsonSerializable(typeof(SseAudioEvent))]
[JsonSerializable(typeof(SseTxIdEvent))]
[JsonSerializable(typeof(Dictionary<string, List<string>>))]
[JsonSerializable(typeof(List<string>))]
public partial class AppJsonContext : JsonSerializerContext;
