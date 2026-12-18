package com.antigravity.omni.core.database

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.TypeConverter
import androidx.room.TypeConverters
import com.antigravity.omni.core.database.dao.AgentTurnDao
import com.antigravity.omni.core.database.dao.ArtifactDao
import com.antigravity.omni.core.database.dao.CheckpointDao
import com.antigravity.omni.core.database.dao.MissionDao
import com.antigravity.omni.core.database.entity.AgentTurnEntity
import com.antigravity.omni.core.database.entity.ArtifactEntity
import com.antigravity.omni.core.database.entity.CheckpointEntity
import com.antigravity.omni.core.database.entity.MissionEntity
import com.antigravity.omni.core.model.ArtifactStatus
import com.antigravity.omni.core.model.ArtifactType
import com.antigravity.omni.core.model.CheckpointKind
import com.antigravity.omni.core.model.ExecutionSurface
import com.antigravity.omni.core.model.MissionKind
import com.antigravity.omni.core.model.MissionStatus
import com.antigravity.omni.core.model.TurnRole
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import javax.inject.Singleton

class OmniTypeConverters {
    @TypeConverter fun fromMissionKind(v: MissionKind): String = v.name
    @TypeConverter fun toMissionKind(v: String): MissionKind = MissionKind.valueOf(v)

    @TypeConverter fun fromMissionStatus(v: MissionStatus): String = v.name
    @TypeConverter fun toMissionStatus(v: String): MissionStatus = MissionStatus.valueOf(v)

    @TypeConverter fun fromExecutionSurface(v: ExecutionSurface): String = v.name
    @TypeConverter fun toExecutionSurface(v: String): ExecutionSurface = ExecutionSurface.valueOf(v)

    @TypeConverter fun fromTurnRole(v: TurnRole): String = v.name
    @TypeConverter fun toTurnRole(v: String): TurnRole = TurnRole.valueOf(v)

    @TypeConverter fun fromArtifactType(v: ArtifactType): String = v.name
    @TypeConverter fun toArtifactType(v: String): ArtifactType = ArtifactType.valueOf(v)

    @TypeConverter fun fromArtifactStatus(v: ArtifactStatus): String = v.name
    @TypeConverter fun toArtifactStatus(v: String): ArtifactStatus = ArtifactStatus.valueOf(v)

    @TypeConverter fun fromCheckpointKind(v: CheckpointKind): String = v.name
    @TypeConverter fun toCheckpointKind(v: String): CheckpointKind = CheckpointKind.valueOf(v)
}

@Database(
    entities = [
        MissionEntity::class,
        AgentTurnEntity::class,
        ArtifactEntity::class,
        CheckpointEntity::class
    ],
    version = 1,
    exportSchema = true
)
@TypeConverters(OmniTypeConverters::class)
abstract class OmniDatabase : RoomDatabase() {
    abstract fun missionDao(): MissionDao
    abstract fun agentTurnDao(): AgentTurnDao
    abstract fun artifactDao(): ArtifactDao
    abstract fun checkpointDao(): CheckpointDao
}

@Module
@InstallIn(SingletonComponent::class)
object DatabaseModule {
    @Provides
    @Singleton
    fun provideOmniDatabase(@ApplicationContext context: Context): OmniDatabase =
        Room.databaseBuilder(context, OmniDatabase::class.java, "antigravity_omni.db")
            .fallbackToDestructiveMigration(false)
            .build()

    @Provides fun provideMissionDao(db: OmniDatabase): MissionDao = db.missionDao()
    @Provides fun provideAgentTurnDao(db: OmniDatabase): AgentTurnDao = db.agentTurnDao()
    @Provides fun provideArtifactDao(db: OmniDatabase): ArtifactDao = db.artifactDao()
    @Provides fun provideCheckpointDao(db: OmniDatabase): CheckpointDao = db.checkpointDao()
}
