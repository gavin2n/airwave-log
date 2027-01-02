package com.airwavelog.data

import android.content.Context
import org.json.JSONArray

/**
 * Loads the bundled UK / Europe / North Africa channel database from assets
 * into Room and supports CHIRP CSV imports.
 */
class PresetRepository(private val db: AirwaveDatabase) {

    suspend fun seedBundledPresetsIfEmpty(context: Context, assetName: String = "uk_eu_nafrica.json") {
        val raw = runCatching {
            context.assets.open(assetName).bufferedReader().use { it.readText() }
        }.getOrNull() ?: return
        val arr = JSONArray(raw)
        val entities = mutableListOf<ChannelPresetEntity>()
        for (i in 0 until arr.length()) {
            val obj = arr.getJSONObject(i)
            val regions = obj.optJSONArray("regions") ?: JSONArray()
            val modes = obj.optJSONArray("modes") ?: JSONArray()
            val ctcss = if (obj.isNull("ctcss_hz")) null else obj.optDouble("ctcss_hz")
            entities.add(
                ChannelPresetEntity(
                    id = obj.getString("id"),
                    freqHz = obj.getLong("freq_hz"),
                    modulation = obj.getString("modulation"),
                    bandwidthHz = obj.optInt("bandwidth_hz", 12500),
                    ctcssHz = ctcss,
                    label = obj.getString("label"),
                    band = obj.optString("band", "OTHER"),
                    regionsCsv = (0 until regions.length()).joinToString(",") { regions.getString(it) },
                    modesCsv = (0 until modes.length()).joinToString(",") { modes.getString(it) },
                    priority = obj.optBoolean("priority", false),
                    whisperPromptHint = obj.optString("whisper_prompt_hint", "")
                )
            )
        }
        if (entities.isNotEmpty()) {
            db.presetDao().insertIgnoreAll(entities)
        }
    }

    fun parseChirpCsv(csvText: String): List<ChannelPresetEntity> {
        val lines = csvText.lineSequence().map { it.trim() }.filter { it.isNotEmpty() }.toList()
        if (lines.size < 2) return emptyList()
        val header = lines.first().split(",").map { it.trim() }
        val nameIdx = header.indexOf("Name")
        val freqIdx = header.indexOf("Frequency")
        val modeIdx = header.indexOf("Mode")
        val commentIdx = header.indexOf("Comment")
        if (freqIdx < 0) return emptyList()

        return lines.drop(1).mapIndexedNotNull { idx, line ->
            val cols = line.split(",")
            val freqMhz = cols.getOrNull(freqIdx)?.trim()?.toDoubleOrNull() ?: return@mapIndexedNotNull null
            val freqHz = (freqMhz * 1_000_000.0).toLong()
            val mod = cols.getOrNull(modeIdx)?.trim()?.uppercase()?.takeIf { it in setOf("AM", "NFM", "WFM") } ?: "NFM"
            val label = cols.getOrNull(nameIdx)?.trim().takeUnless { it.isNullOrBlank() } ?: "%.3f MHz".format(freqMhz)
            ChannelPresetEntity(
                id = "chirp-$idx-$freqHz",
                freqHz = freqHz,
                modulation = mod,
                bandwidthHz = if (mod == "AM") 25000 else 12500,
                ctcssHz = null,
                label = label,
                band = "CHIRP",
                regionsCsv = "UK,EU,NAFRICA",
                modesCsv = "HOME,CITY,DESERT",
                priority = false,
                whisperPromptHint = cols.getOrNull(commentIdx)?.trim().orEmpty()
            )
        }
    }
}
