package com.antigravity.omni.core.database

import com.antigravity.omni.core.database.dao.AgentTurnDao
import com.antigravity.omni.core.database.dao.ArtifactDao
import com.antigravity.omni.core.database.dao.CheckpointDao
import com.antigravity.omni.core.database.dao.MissionDao
import com.antigravity.omni.core.database.entity.AgentTurnEntity
import com.antigravity.omni.core.database.entity.ArtifactEntity
import com.antigravity.omni.core.database.entity.CheckpointEntity
import com.antigravity.omni.core.database.entity.MissionEntity
import com.antigravity.omni.core.model.AgentTurn
import com.antigravity.omni.core.model.ArtifactRecord
import com.antigravity.omni.core.model.ArtifactStatus
import com.antigravity.omni.core.model.Mission
import com.antigravity.omni.core.model.MissionCheckpoint
import com.antigravity.omni.core.model.MissionStatus
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import java.util.concurrent.ConcurrentHashMap
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Clean repository abstraction over Room so both production Android runtime and JVM tests
 * operate on identical Mission, Turn, Artifact, and Checkpoint persistence semantics.
 */
interface OmniRepository {
    fun observeMissions(): Flow<List<Mission>>
    fun observeArtifacts(): Flow<List<ArtifactRecord>>
    fun observePendingArtifacts(): Flow<List<ArtifactRecord>>
    fun observeTurns(missionId: String): Flow<List<AgentTurn>>
    fun observeCheckpoints(missionId: String): Flow<List<MissionCheckpoint>>

    suspend fun getMission(id: String): Mission?
    suspend fun upsertMission(mission: Mission)
    suspend fun updateMissionStatus(id: String, status: MissionStatus, intent: String, updatedAtMs: Long = System.currentTimeMillis())
    suspend fun appendTurn(turn: AgentTurn)
    suspend fun nextTurnSequence(missionId: String): Int

    suspend fun getArtifact(id: String): ArtifactRecord?
    suspend fun upsertArtifact(artifact: ArtifactRecord)
    suspend fun updateArtifactReview(id: String, status: ArtifactStatus, feedback: String?, updatedAtMs: Long = System.currentTimeMillis())

    suspend fun saveCheckpoint(checkpoint: MissionCheckpoint)
    suspend fun latestActiveCheckpoint(missionId: String): MissionCheckpoint?
    suspend fun markCheckpointRolledBack(checkpointId: String)
}

@Singleton
class RoomOmniRepository @Inject constructor(
    private val missionDao: MissionDao,
    private val turnDao: AgentTurnDao,
    private val artifactDao: ArtifactDao,
    private val checkpointDao: CheckpointDao
) : OmniRepository {

    override fun observeMissions(): Flow<List<Mission>> =
        missionDao.observeAll().map { list -> list.map { it.toModel() } }

    override fun observeArtifacts(): Flow<List<ArtifactRecord>> =
        artifactDao.observeAll().map { list -> list.map { it.toModel() } }

    override fun observePendingArtifacts(): Flow<List<ArtifactRecord>> =
        artifactDao.observeByStatus(ArtifactStatus.PENDING_REVIEW).map { list -> list.map { it.toModel() } }

    override fun observeTurns(missionId: String): Flow<List<AgentTurn>> =
        turnDao.observeForMission(missionId).map { list -> list.map { it.toModel() } }

    override fun observeCheckpoints(missionId: String): Flow<List<MissionCheckpoint>> =
        checkpointDao.observeForMission(missionId).map { list -> list.map { it.toModel() } }

    override suspend fun getMission(id: String): Mission? = missionDao.getById(id)?.toModel()

    override suspend fun upsertMission(mission: Mission) {
        missionDao.upsert(MissionEntity.fromModel(mission))
    }

    override suspend fun updateMissionStatus(id: String, status: MissionStatus, intent: String, updatedAtMs: Long) {
        missionDao.updateStatus(id, status, intent, updatedAtMs)
    }

    override suspend fun appendTurn(turn: AgentTurn) {
        turnDao.insert(AgentTurnEntity.fromModel(turn))
    }

    override suspend fun nextTurnSequence(missionId: String): Int =
        turnDao.maxSequence(missionId) + 1

    override suspend fun getArtifact(id: String): ArtifactRecord? = artifactDao.getById(id)?.toModel()

    override suspend fun upsertArtifact(artifact: ArtifactRecord) {
        artifactDao.upsert(ArtifactEntity.fromModel(artifact))
    }

    override suspend fun updateArtifactReview(id: String, status: ArtifactStatus, feedback: String?, updatedAtMs: Long) {
        artifactDao.updateReviewStatus(id, status, feedback, updatedAtMs)
    }

    override suspend fun saveCheckpoint(checkpoint: MissionCheckpoint) {
        checkpointDao.upsert(CheckpointEntity.fromModel(checkpoint))
    }

    override suspend fun latestActiveCheckpoint(missionId: String): MissionCheckpoint? =
        checkpointDao.latestActiveForMission(missionId)?.toModel()

    override suspend fun markCheckpointRolledBack(checkpointId: String) {
        checkpointDao.markRolledBack(checkpointId)
    }
}

/**
 * Thread-safe in-memory OmniRepository for JVM unit tests and lightweight standalone execution.
 */
class InMemoryOmniRepository : OmniRepository {
    private val missions = MutableStateFlow<Map<String, Mission>>(emptyMap())
    private val turns = MutableStateFlow<Map<String, List<AgentTurn>>>(emptyMap())
    private val artifacts = MutableStateFlow<Map<String, ArtifactRecord>>(emptyMap())
    private val checkpoints = MutableStateFlow<Map<String, List<MissionCheckpoint>>>(emptyMap())
    private val seqMap = ConcurrentHashMap<String, Int>()

    override fun observeMissions(): Flow<List<Mission>> =
        missions.map { it.values.sortedByDescending { m -> m.updatedAtMs } }

    override fun observeArtifacts(): Flow<List<ArtifactRecord>> =
        artifacts.map { it.values.sortedByDescending { a -> a.updatedAtMs } }

    override fun observePendingArtifacts(): Flow<List<ArtifactRecord>> =
        artifacts.map { map ->
            map.values.filter { it.status == ArtifactStatus.PENDING_REVIEW }
                .sortedByDescending { it.updatedAtMs }
        }

    override fun observeTurns(missionId: String): Flow<List<AgentTurn>> =
        turns.map { it[missionId].orEmpty().sortedBy { t -> t.sequence } }

    override fun observeCheckpoints(missionId: String): Flow<List<MissionCheckpoint>> =
        checkpoints.map { it[missionId].orEmpty().sortedByDescending { c -> c.createdAtMs } }

    override suspend fun getMission(id: String): Mission? = missions.value[id]

    override suspend fun upsertMission(mission: Mission) {
        missions.update { it + (mission.id to mission) }
    }

    override suspend fun updateMissionStatus(id: String, status: MissionStatus, intent: String, updatedAtMs: Long) {
        missions.update { current ->
            val existing = current[id] ?: return@update current
            current + (id to existing.copy(status = status, currentIntent = intent, updatedAtMs = updatedAtMs))
        }
    }

    override suspend fun appendTurn(turn: AgentTurn) {
        turns.update { current ->
            val list = current[turn.missionId].orEmpty() + turn
            current + (turn.missionId to list)
        }
        seqMap.compute(turn.missionId) { _, prev -> maxOf(prev ?: 0, turn.sequence) }
    }

    override suspend fun nextTurnSequence(missionId: String): Int =
        seqMap.compute(missionId) { _, prev -> (prev ?: 0) + 1 } ?: 1

    override suspend fun getArtifact(id: String): ArtifactRecord? = artifacts.value[id]

    override suspend fun upsertArtifact(artifact: ArtifactRecord) {
        artifacts.update { it + (artifact.id to artifact) }
    }

    override suspend fun updateArtifactReview(id: String, status: ArtifactStatus, feedback: String?, updatedAtMs: Long) {
        artifacts.update { current ->
            val existing = current[id] ?: return@update current
            current + (id to existing.copy(status = status, reviewerFeedback = feedback, updatedAtMs = updatedAtMs))
        }
    }

    override suspend fun saveCheckpoint(checkpoint: MissionCheckpoint) {
        checkpoints.update { current ->
            val list = current[checkpoint.missionId].orEmpty().filterNot { it.id == checkpoint.id } + checkpoint
            current + (checkpoint.missionId to list)
        }
    }

    override suspend fun latestActiveCheckpoint(missionId: String): MissionCheckpoint? =
        checkpoints.value[missionId].orEmpty()
            .filterNot { it.rolledBack }
            .maxByOrNull { it.createdAtMs }

    override suspend fun markCheckpointRolledBack(checkpointId: String) {
        checkpoints.update { current ->
            current.mapValues { (_, list) ->
                list.map { if (it.id == checkpointId) it.copy(rolledBack = true) else it }
            }
        }
    }
}
