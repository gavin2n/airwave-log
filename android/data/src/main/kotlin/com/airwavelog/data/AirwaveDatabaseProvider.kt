package com.airwavelog.data

import android.content.Context
import androidx.room.Room

object AirwaveDatabaseProvider {
    @Volatile
    private var instance: AirwaveDatabase? = null

    fun get(context: Context): AirwaveDatabase =
        instance ?: synchronized(this) {
            instance ?: Room.databaseBuilder(
                context.applicationContext,
                AirwaveDatabase::class.java,
                "airwave_log.db"
            ).fallbackToDestructiveMigration().build().also { instance = it }
        }
}
