package com.airwavelog.sync

import com.airwavelog.data.TelemetryEntity
import com.airwavelog.data.TrackPointEntity
import com.airwavelog.data.TransmissionEntity
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

data class SyncBatchResult(
    val accepted: Int,
    val duplicates: Int,
    val missingAudioUuids: List<String>
)

data class SyncServerStatus(
    val status: String,
    val transmissionCount: Int,
    val authRequired: Boolean,
    val fts5Enabled: Boolean
)

/**
 * HTTP client matching server/airwave_server/routes/sync.py verbatim.
 */
class AirwaveSyncApi(
    private val baseUrl: String,
    private val apiToken: String = "",
    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(45, TimeUnit.SECONDS)
        .writeTimeout(60, TimeUnit.SECONDS)
        .build()
) {
    private val cleanBase = baseUrl.trimEnd('/')

    private fun Request.Builder.withAuth(): Request.Builder = apply {
        if (apiToken.isNotBlank()) header("Authorization", "Bearer $apiToken")
    }

    fun checkStatus(): SyncServerStatus {
        val req = Request.Builder()
            .url("$cleanBase/api/v1/sync/status")
            .withAuth()
            .get()
            .build()
        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) error("Status check failed: HTTP ${resp.code}")
            val json = JSONObject(resp.body?.string().orEmpty())
            val counts = json.optJSONObject("counts") ?: JSONObject()
            val caps = json.optJSONObject("capabilities") ?: JSONObject()
            return SyncServerStatus(
                status = json.optString("status", "ok"),
                transmissionCount = counts.optInt("transmissions", 0),
                authRequired = json.optBoolean("auth_required", false),
                fts5Enabled = caps.optBoolean("fts5", false)
            )
        }
    }

    fun pushBatch(
        deviceId: String,
        deviceName: String,
        deviceModel: String,
        transmissions: List<TransmissionEntity>,
        telemetry: List<TelemetryEntity>,
        tracks: List<TrackPointEntity>,
        rfiMasks: List<com.airwavelog.data.RfiMaskEntity> = emptyList()
    ): SyncBatchResult {
        val bodyJson = JSONObject().apply {
            put(
                "device",
                JSONObject().apply {
                    put("id", deviceId)
                    put("name", deviceName)
                    put("model", deviceModel)
                    put("app_version", "0.2.0")
                }
            )
            put("rfi_masks", JSONArray().apply {
                rfiMasks.forEach { m ->
                    put(JSONObject().apply {
                        put("vehicle_name", m.vehicleName)
                        put("calibrated_utc", m.calibratedUtc)
                        put("bins", JSONArray(m.binsJson))
                    })
                }
            })
            put("transmissions", JSONArray().apply {
                transmissions.forEach { tx ->
                    put(JSONObject().apply {
                        put("client_uuid", tx.clientUuid)
                        put("trip_id", tx.tripId)
                        put("started_utc", tx.startedUtc)
                        put("ended_utc", tx.endedUtc)
                        put("duration_ms", tx.durationMs)
                        put("freq_hz", tx.freqHz)
                        put("modulation", tx.modulation)
                        put("bandwidth_hz", tx.bandwidthHz)
                        put("channel_label", tx.channelLabel)
                        put("band", tx.band)
                        put("mode", tx.mode)
                        put("tuner_id", tx.tunerId)
                        put("rssi_db", tx.rssiDb)
                        put("snr_db", tx.snrDb)
                        put("lat", tx.lat)
                        put("lon", tx.lon)
                        put("alt_m", tx.altM)
                        put("heading_deg", tx.headingDeg)
                        put("speed_mps", tx.speedMps)
                        put("gps_accuracy_m", tx.gpsAccuracyM)
                        put("transcript", tx.transcript)
                        put("transcript_source", tx.transcriptSource)
                        put("transcript_confidence", tx.transcriptConfidence)
                        put("language", tx.language)
                        put("starred", tx.starred)
                        put("notes", tx.notes)
                        put("has_raw_audio", !tx.rawAudioPath.isNullOrBlank())
                        put("has_denoised_audio", !tx.denoisedAudioPath.isNullOrBlank())
                    })
                }
            })
            put("telemetry_points", JSONArray().apply {
                telemetry.forEach { tp ->
                    put(JSONObject().apply {
                        put("client_uuid", tp.clientUuid)
                        put("trip_id", tp.tripId)
                        put("source", tp.source)
                        put("target_id", tp.targetId)
                        put("callsign_or_name", tp.callsignOrName)
                        put("observed_utc", tp.observedUtc)
                        put("lat", tp.lat)
                        put("lon", tp.lon)
                        put("alt_m", tp.altM)
                        put("heading_deg", tp.headingDeg)
                        put("speed_mps", tp.speedMps)
                        put("metadata", JSONObject(tp.metadataJson))
                    })
                }
            })
            put("track_points", JSONArray().apply {
                tracks.forEach { pt ->
                    put(JSONObject().apply {
                        put("trip_id", pt.tripId)
                        put("observed_utc", pt.observedUtc)
                        put("lat", pt.lat)
                        put("lon", pt.lon)
                        put("alt_m", pt.altM)
                        put("heading_deg", pt.headingDeg)
                        put("speed_mps", pt.speedMps)
                    })
                }
            })
        }

        val req = Request.Builder()
            .url("$cleanBase/api/v1/sync/batch")
            .withAuth()
            .post(bodyJson.toString().toRequestBody("application/json".toMediaType()))
            .build()

        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) error("Sync batch failed: HTTP ${resp.code}")
            val json = JSONObject(resp.body?.string().orEmpty())
            val missing = json.optJSONArray("missing_audio_uuids") ?: JSONArray()
            val missingList = (0 until missing.length()).map { missing.getString(it) }
            return SyncBatchResult(
                accepted = json.optInt("accepted"),
                duplicates = json.optInt("duplicates"),
                missingAudioUuids = missingList
            )
        }
    }

    fun uploadAudio(clientUuid: String, variant: String, file: File): Boolean {
        val sha256 = sha256Hex(file)
        val mime = when (file.extension.lowercase()) {
            "opus", "ogg" -> "audio/ogg"
            "wav" -> "audio/wav"
            else -> "application/octet-stream"
        }.toMediaType()

        val body = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart("file", file.name, file.asRequestBody(mime))
            .build()

        val req = Request.Builder()
            .url("$cleanBase/api/v1/sync/audio/$clientUuid?variant=$variant")
            .withAuth()
            .header("X-Content-SHA256", sha256)
            .post(body)
            .build()

        client.newCall(req).execute().use { resp ->
            return resp.isSuccessful
        }
    }

    private fun sha256Hex(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buf = ByteArray(8192)
            while (true) {
                val n = input.read(buf)
                if (n <= 0) break
                digest.update(buf, 0, n)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }
}
