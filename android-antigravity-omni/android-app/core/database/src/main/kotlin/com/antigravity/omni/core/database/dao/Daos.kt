package com.antigravity.omni.core.database.dao

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import com.antigravity.omni.core.database.entity.AgentTurnEntity
import com.antigravity.omni.core.database.entity.ArtifactEntity
import com.antigravity.omni.core.database.entity.CheckpointEntity
import com.antigravity.omni.core.database.entity.MissionEntity
import com.antigravity.omni.core.model.ArtifactStatus
import com.antigravity.omni.core.model.MissionStatus
import kotlinx.coroutines.flow.Flow

@Dao
interface MissionDao {
    @Query("SELECT * FROM missions ORDER BY updated_at_ms DESC")
    fun observeAll(): Flow<List<MissionEntity>>

    @Query("SELECT * FROM missions WHERE status IN (:activeStatuses) ORDER BY updated_at_ms DESC")
    fun observeByStatuses(activeStatuses: List<MissionStatus>): Flow<List<MissionEntity>>

    @Query("SELECT * FROM missions WHERE id = :id LIMIT 1")
    suspend fun getById(id: String): MissionEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(entity: MissionEntity)

    @Query("UPDATE missions SET status = :status, current_intent = :intent, updated_at_ms = :updatedAtMs WHERE id = :id")
    suspend fun updateStatus(id: String, status: MissionStatus, intent: String, updatedAtMs: Long)

    @Query("UPDATE missions SET step_count = :stepCount, progress_fraction = :progress, current_intent = :intent, updated_at_ms = :updatedAtMs WHERE id = :id")
    suspend fun updateProgress(id: String, stepCount: Int, progress: Float, intent: String, updatedAtMs: Long)

    @Query("DELETE FROM missions WHERE id = :id")
    suspend fun deleteById(id: String)
}

@Dao
interface AgentTurnDao {
    @Query("SELECT * FROM agent_turns WHERE mission_id = :missionId ORDER BY sequence ASC")
    fun observeForMission(missionId: String): Flow<List<AgentTurnEntity>>

    @Query("SELECT * FROM agent_turns WHERE mission_id = :missionId ORDER BY sequence ASC")
    suspend fun listForMission(missionId: String): List<AgentTurnEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insert(entity: AgentTurnEntity)

    @Query("SELECT COALESCE(MAX(sequence), 0) FROM agent_turns WHERE mission_id = :missionId")
    suspend fun maxSequence(missionId: String): Int
}

@Dao
interface ArtifactDao {
    @Query("SELECT * FROM artifacts ORDER BY updated_at_ms DESC")
    fun observeAll(): Flow<List<ArtifactEntity>>

    @Query("SELECT * FROM artifacts WHERE status = :status ORDER BY updated_at_ms DESC")
    fun observeByStatus(status: ArtifactStatus): Flow<List<ArtifactEntity>>

    @Query("SELECT * FROM artifacts WHERE mission_id = :missionId ORDER BY version DESC, updated_at_ms DESC")
    fun observeForMission(missionId: String): Flow<List<ArtifactEntity>>

    @Query("SELECT * FROM artifacts WHERE id = :id LIMIT 1")
    suspend fun getById(id: String): ArtifactEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(entity: ArtifactEntity)

    @Query("UPDATE artifacts SET status = :status, reviewer_feedback = :feedback, updated_at_ms = :updatedAtMs WHERE id = :id")
    suspend fun updateReviewStatus(id: String, status: ArtifactStatus, feedback: String?, updatedAtMs: Long)
}

@Dao
interface CheckpointDao {
    @Query("SELECT * FROM checkpoints WHERE mission_id = :missionId ORDER BY created_at_ms DESC")
    fun observeForMission(missionId: String): Flow<List<CheckpointEntity>>

    @Query("SELECT * FROM checkpoints WHERE id = :id LIMIT 1")
    suspend fun getById(id: String): CheckpointEntity?

    @Query("SELECT * FROM checkpoints WHERE mission_id = :missionId AND rolled_back = 0 ORDER BY created_at_ms DESC LIMIT 1")
    suspend fun latestActiveForMission(missionId: String): CheckpointEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(entity: CheckpointEntity)

    @Query("UPDATE checkpoints SET rolled_back = 1 WHERE id = :id")
    suspend fun markRolledBack(id: String)
}
