package com.airwavelog.sync

import android.content.Context
import android.os.Build
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.airwavelog.data.AirwaveDatabaseProvider
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.util.UUID

/**
 * Opportunistic background sync worker using the standard 2-arg WorkManager constructor.
 */
class SyncWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val prefs = applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val serverUrl = prefs.getString(KEY_SERVER_URL, "")?.trim().orEmpty()
        val apiToken = prefs.getString(KEY_API_TOKEN, "")?.trim().orEmpty()
        if (serverUrl.isBlank()) return@withContext Result.success()

        val db = AirwaveDatabaseProvider.get(applicationContext)
        val api = AirwaveSyncApi(serverUrl, apiToken)
        val txs = db.transmissionDao().getUnsyncedMetadata(limit = 50)
        val tels = db.telemetryDao().getUnsynced(limit = 100)
        val tracks = db.trackDao().getUnsynced(limit = 200)
        val masks = db.rfiMaskDao().getUnsynced(limit = 20)
        val pendingAudioTxs = db.transmissionDao().getUnsyncedAudio(limit = 50)
        if (txs.isEmpty() && tels.isEmpty() && tracks.isEmpty() && masks.isEmpty() && pendingAudioTxs.isEmpty()) {
            return@withContext Result.success()
        }

        try {
            val deviceId = prefs.getString(KEY_DEVICE_ID, null)?.takeIf { it.isNotBlank() }
                ?: "android-${UUID.randomUUID()}".also { id ->
                    prefs.edit().putString(KEY_DEVICE_ID, id).apply()
                }

            val audioUuids = linkedSetOf<String>()
            pendingAudioTxs.forEach { audioUuids.add(it.clientUuid) }

            if (txs.isNotEmpty() || tels.isNotEmpty() || tracks.isNotEmpty() || masks.isNotEmpty()) {
                val result = api.pushBatch(
                    deviceId = deviceId,
                    deviceName = "${Build.MANUFACTURER} ${Build.MODEL}",
                    deviceModel = Build.MODEL,
                    transmissions = txs,
                    telemetry = tels,
                    tracks = tracks,
                    rfiMasks = masks
                )

                if (txs.isNotEmpty()) {
                    db.transmissionDao().markMetadataSynced(txs.map { it.clientUuid })
                    txs.forEach { tx ->
                        if (tx.rawAudioPath == null && tx.denoisedAudioPath == null) {
                            db.transmissionDao().markAudioSynced(tx.clientUuid)
                        }
                    }
                }
                if (tels.isNotEmpty()) db.telemetryDao().markSynced(tels.map { it.clientUuid })
                if (tracks.isNotEmpty()) db.trackDao().markSynced(tracks.map { it.id })
                if (masks.isNotEmpty()) db.rfiMaskDao().markSynced(masks.map { it.id })
                result.missingAudioUuids.forEach { audioUuids.add(it) }
            }

            var anyAudioFailed = false
            for (uuid in audioUuids) {
                val tx = db.transmissionDao().getByUuid(uuid) ?: continue
                var allOk = true
                tx.denoisedAudioPath?.let { path ->
                    val f = File(path)
                    if (f.exists()) allOk = allOk && api.uploadAudio(uuid, "denoised", f)
                }
                tx.rawAudioPath?.let { path ->
                    val f = File(path)
                    if (f.exists()) allOk = allOk && api.uploadAudio(uuid, "raw", f)
                }
                if (allOk) {
                    db.transmissionDao().markAudioSynced(uuid)
                } else {
                    anyAudioFailed = true
                }
            }
            if (anyAudioFailed) Result.retry() else Result.success()
        } catch (ce: CancellationException) {
            throw ce
        } catch (_: Throwable) {
            Result.retry()
        }
    }

    companion object {
        const val PREFS_NAME = "airwave_sync_prefs"
        const val KEY_SERVER_URL = "server_url"
        const val KEY_API_TOKEN = "api_token"
        const val KEY_DEVICE_ID = "device_id"
    }
}
