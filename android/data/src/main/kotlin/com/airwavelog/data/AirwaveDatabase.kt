package com.airwavelog.data

import androidx.room.Dao
import androidx.room.Database
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.RoomDatabase
import kotlinx.coroutines.flow.Flow

@Dao
interface TransmissionDao {
    @Query("SELECT * FROM transmissions ORDER BY startedUtc DESC LIMIT :limit")
    fun observeRecent(limit: Int = 100): Flow<List<TransmissionEntity>>

    @Query("SELECT * FROM transmissions WHERE syncedMetadata = 0 ORDER BY startedUtc ASC LIMIT :limit")
    suspend fun getUnsyncedMetadata(limit: Int = 50): List<TransmissionEntity>

    @Query("SELECT * FROM transmissions WHERE syncedAudio = 0 AND (rawAudioPath IS NOT NULL OR denoisedAudioPath IS NOT NULL) ORDER BY startedUtc ASC LIMIT :limit")
    suspend fun getUnsyncedAudio(limit: Int = 50): List<TransmissionEntity>

    @Query("SELECT * FROM transmissions WHERE clientUuid = :uuid LIMIT 1")
    suspend fun getByUuid(uuid: String): TransmissionEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(tx: TransmissionEntity)

    @Query("UPDATE transmissions SET syncedMetadata = 1 WHERE clientUuid IN (:uuids)")
    suspend fun markMetadataSynced(uuids: List<String>)

    @Query("UPDATE transmissions SET syncedAudio = 1 WHERE clientUuid = :uuid")
    suspend fun markAudioSynced(uuid: String)

    @Query("SELECT COUNT(*) FROM transmissions WHERE syncedMetadata = 0 OR (syncedAudio = 0 AND (rawAudioPath IS NOT NULL OR denoisedAudioPath IS NOT NULL))")
    suspend fun countUnsynced(): Int

    @Query(
        """
        SELECT transmissions.* FROM transmissions
        JOIN transmissions_fts ON transmissions.rowid = transmissions_fts.rowid
        WHERE transmissions_fts MATCH :query
        ORDER BY transmissions.startedUtc DESC
        """
    )
    suspend fun search(query: String): List<TransmissionEntity>
}

@Dao
interface RfiMaskDao {
    @Query("SELECT * FROM rfi_masks ORDER BY calibratedUtc DESC")
    fun observeAll(): Flow<List<RfiMaskEntity>>

    @Query("SELECT * FROM rfi_masks WHERE synced = 0 LIMIT :limit")
    suspend fun getUnsynced(limit: Int = 20): List<RfiMaskEntity>

    @Insert
    suspend fun insert(mask: RfiMaskEntity)

    @Query("UPDATE rfi_masks SET synced = 1 WHERE id IN (:ids)")
    suspend fun markSynced(ids: List<Long>)
}

@Dao
interface TelemetryDao {
    @Query("SELECT * FROM telemetry_points WHERE synced = 0 LIMIT :limit")
    suspend fun getUnsynced(limit: Int = 100): List<TelemetryEntity>

    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insertAll(points: List<TelemetryEntity>)

    @Query("UPDATE telemetry_points SET synced = 1 WHERE clientUuid IN (:uuids)")
    suspend fun markSynced(uuids: List<String>)
}

@Dao
interface TrackDao {
    @Query("SELECT * FROM track_points WHERE synced = 0 LIMIT :limit")
    suspend fun getUnsynced(limit: Int = 200): List<TrackPointEntity>

    @Insert
    suspend fun insert(point: TrackPointEntity)

    @Query("UPDATE track_points SET synced = 1 WHERE id IN (:ids)")
    suspend fun markSynced(ids: List<Long>)
}

@Dao
interface PresetDao {
    @Query("SELECT COUNT(*) FROM channel_presets")
    suspend fun count(): Int

    @Query("SELECT * FROM channel_presets WHERE lockedOut = 0 ORDER BY freqHz ASC")
    fun observeActive(): Flow<List<ChannelPresetEntity>>

    @Query("SELECT * FROM channel_presets ORDER BY priority DESC, freqHz ASC")
    fun observeAll(): Flow<List<ChannelPresetEntity>>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertAll(presets: List<ChannelPresetEntity>)

    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insertIgnoreAll(presets: List<ChannelPresetEntity>)

    @Query("UPDATE channel_presets SET lockedOut = :locked WHERE id = :id")
    suspend fun setLockout(id: String, locked: Boolean)

    @Query("UPDATE channel_presets SET lockedOut = :locked WHERE freqHz = :freqHz")
    suspend fun setLockoutByFreq(freqHz: Long, locked: Boolean): Int
}

@Database(
    entities = [
        TransmissionEntity::class,
        TransmissionFtsEntity::class,
        TripEntity::class,
        TelemetryEntity::class,
        TrackPointEntity::class,
        ChannelPresetEntity::class,
        RfiMaskEntity::class
    ],
    version = 1,
    exportSchema = true
)
abstract class AirwaveDatabase : RoomDatabase() {
    abstract fun transmissionDao(): TransmissionDao
    abstract fun telemetryDao(): TelemetryDao
    abstract fun trackDao(): TrackDao
    abstract fun presetDao(): PresetDao
    abstract fun rfiMaskDao(): RfiMaskDao
}
