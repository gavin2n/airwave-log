package com.airwavelog.data

import android.content.Context
import androidx.room.Room
import androidx.room.migration.Migration

object AirwaveDatabaseProvider {
    /** Explicit forward schema migrations (append new Migration(from, to) entries on schema bumps). */
    val ALL_MIGRATIONS: Array<Migration> = emptyArray()

    @Volatile
    private var instance: AirwaveDatabase? = null

    fun get(context: Context): AirwaveDatabase =
        instance ?: synchronized(this) {
            instance ?: Room.databaseBuilder(
                context.applicationContext,
                AirwaveDatabase::class.java,
                "airwave_log.db"
            )
                .addMigrations(*ALL_MIGRATIONS)
                .fallbackToDestructiveMigrationOnDowngrade()
                .build()
                .also { instance = it }
        }
}
