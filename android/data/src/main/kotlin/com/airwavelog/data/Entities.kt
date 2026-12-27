package com.airwavelog.data

import androidx.room.Entity
import androidx.room.Fts4
import androidx.room.PrimaryKey

@Entity(tableName = "transmissions")
data class TransmissionEntity(
    @PrimaryKey val clientUuid: String,
    val tripId: String?,
    val threadId: String,
    val startedUtc: String,
    val endedUtc: String,
    val durationMs: Long,
    val freqHz: Long,
    val modulation: String,
    val bandwidthHz: Int,
    val channelLabel: String,
    val band: String,
    val mode: String,
    val tunerId: String,
    val rssiDb: Double?,
    val snrDb: Double?,
    val lat: Double?,
    val lon: Double?,
    val altM: Double?,
    val headingDeg: Double?,
    val speedMps: Double?,
    val gpsAccuracyM: Double?,
    val transcript: String,
    val transcriptSource: String = "device_whisper",
    val transcriptConfidence: Float? = null,
    val language: String = "en",
    val urgency: String = "NORMAL",
    val starred: Boolean = false,
    val notes: String = "",
    val rawAudioPath: String? = null,
    val denoisedAudioPath: String? = null,
    val syncedMetadata: Boolean = false,
    val syncedAudio: Boolean = false
)

@Fts4(contentEntity = TransmissionEntity::class)
@Entity(tableName = "transmissions_fts")
data class TransmissionFtsEntity(
    val transcript: String,
    val channelLabel: String,
    val band: String,
    val notes: String
)

@Entity(tableName = "trips")
data class TripEntity(
    @PrimaryKey val id: String,
    val name: String,
    val mode: String,
    val region: String,
    val startedUtc: String,
    val endedUtc: String? = null,
    val notes: String = ""
)

@Entity(tableName = "telemetry_points")
data class TelemetryEntity(
    @PrimaryKey val clientUuid: String,
    val tripId: String?,
    val source: String,
    val targetId: String,
    val callsignOrName: String,
    val observedUtc: String,
    val lat: Double?,
    val lon: Double?,
    val altM: Double?,
    val headingDeg: Double?,
    val speedMps: Double?,
    val metadataJson: String = "{}",
    val synced: Boolean = false
)

@Entity(tableName = "track_points")
data class TrackPointEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val tripId: String?,
    val observedUtc: String,
    val lat: Double,
    val lon: Double,
    val altM: Double?,
    val headingDeg: Double?,
    val speedMps: Double?,
    val synced: Boolean = false
)

@Entity(tableName = "channel_presets")
data class ChannelPresetEntity(
    @PrimaryKey val id: String,
    val freqHz: Long,
    val modulation: String,
    val bandwidthHz: Int,
    val ctcssHz: Double?,
    val label: String,
    val band: String,
    val regionsCsv: String,
    val modesCsv: String,
    val priority: Boolean,
    val lockedOut: Boolean = false,
    val whisperPromptHint: String = ""
)

@Entity(tableName = "rfi_masks")
data class RfiMaskEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val vehicleName: String,
    val calibratedUtc: String,
    val binsJson: String,
    val synced: Boolean = false
)
