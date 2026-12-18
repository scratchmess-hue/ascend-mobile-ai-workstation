package com.antigravity.omni.core.database.entity

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.ForeignKey
import androidx.room.Index
import androidx.room.PrimaryKey
import com.antigravity.omni.core.model.A2UISurface
import com.antigravity.omni.core.model.AgentTurn
import com.antigravity.omni.core.model.ArtifactRecord
import com.antigravity.omni.core.model.ArtifactStatus
import com.antigravity.omni.core.model.ArtifactType
import com.antigravity.omni.core.model.CheckpointKind
import com.antigravity.omni.core.model.ExecutionSurface
import com.antigravity.omni.core.model.Mission
import com.antigravity.omni.core.model.MissionCheckpoint
import com.antigravity.omni.core.model.MissionKind
import com.antigravity.omni.core.model.MissionStatus
import com.antigravity.omni.core.model.ModelEndpointConfig
import com.antigravity.omni.core.model.SafetyDecision
import com.antigravity.omni.core.model.TurnRole
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

private val dbJson = Json { ignoreUnknownKeys = true; encodeDefaults = true }

@Entity(
    tableName = "missions",
    indices = [Index(value = ["status"]), Index(value = ["updated_at_ms"])]
)
data class MissionEntity(
    @PrimaryKey val id: String,
    val title: String,
    val prompt: String,
    val kind: MissionKind,
    val status: MissionStatus,
    val surface: ExecutionSurface,
    @ColumnInfo(name = "display_session_id") val displaySessionId: String?,
    @ColumnInfo(name = "repo_path") val repoPath: String?,
    @ColumnInfo(name = "target_package") val targetPackage: String?,
    @ColumnInfo(name = "current_intent") val currentIntent: String,
    @ColumnInfo(name = "progress_fraction") val progressFraction: Float,
    @ColumnInfo(name = "step_count") val stepCount: Int,
    @ColumnInfo(name = "max_steps") val maxSteps: Int,
    @ColumnInfo(name = "model_config_json") val modelConfigJson: String,
    @ColumnInfo(name = "created_at_ms") val createdAtMs: Long,
    @ColumnInfo(name = "updated_at_ms") val updatedAtMs: Long,
    @ColumnInfo(name = "last_error") val lastError: String?
) {
    fun toModel(): Mission = Mission(
        id = id,
        title = title,
        prompt = prompt,
        kind = kind,
        status = status,
        surface = surface,
        displaySessionId = displaySessionId,
        repoPath = repoPath,
        targetPackage = targetPackage,
        currentIntent = currentIntent,
        progressFraction = progressFraction,
        stepCount = stepCount,
        maxSteps = maxSteps,
        modelConfig = runCatching { dbJson.decodeFromString<ModelEndpointConfig>(modelConfigJson) }
            .getOrDefault(ModelEndpointConfig()),
        createdAtMs = createdAtMs,
        updatedAtMs = updatedAtMs,
        lastError = lastError
    )

    companion object {
        fun fromModel(model: Mission): MissionEntity = MissionEntity(
            id = model.id,
            title = model.title,
            prompt = model.prompt,
            kind = model.kind,
            status = model.status,
            surface = model.surface,
            displaySessionId = model.displaySessionId,
            repoPath = model.repoPath,
            targetPackage = model.targetPackage,
            currentIntent = model.currentIntent,
            progressFraction = model.progressFraction,
            stepCount = model.stepCount,
            maxSteps = model.maxSteps,
            modelConfigJson = dbJson.encodeToString(model.modelConfig),
            createdAtMs = model.createdAtMs,
            updatedAtMs = model.updatedAtMs,
            lastError = model.lastError
        )
    }
}

@Entity(
    tableName = "agent_turns",
    foreignKeys = [
        ForeignKey(
            entity = MissionEntity::class,
            parentColumns = ["id"],
            childColumns = ["mission_id"],
            onDelete = ForeignKey.CASCADE
        )
    ],
    indices = [Index(value = ["mission_id", "sequence"])]
)
data class AgentTurnEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "mission_id") val missionId: String,
    val sequence: Int,
    val role: TurnRole,
    val content: String,
    val intent: String?,
    @ColumnInfo(name = "tool_name") val toolName: String?,
    @ColumnInfo(name = "tool_arguments_json") val toolArgumentsJson: String?,
    @ColumnInfo(name = "tool_result_json") val toolResultJson: String?,
    @ColumnInfo(name = "safety_decision_json") val safetyDecisionJson: String?,
    @ColumnInfo(name = "safety_acknowledged") val safetyAcknowledged: Boolean,
    @ColumnInfo(name = "a2ui_surface_json") val a2uiSurfaceJson: String?,
    @ColumnInfo(name = "created_at_ms") val createdAtMs: Long
) {
    fun toModel(): AgentTurn = AgentTurn(
        id = id,
        missionId = missionId,
        sequence = sequence,
        role = role,
        content = content,
        intent = intent,
        toolName = toolName,
        toolArgumentsJson = toolArgumentsJson,
        toolResultJson = toolResultJson,
        safetyDecision = safetyDecisionJson?.let { runCatching { dbJson.decodeFromString<SafetyDecision>(it) }.getOrNull() },
        safetyAcknowledged = safetyAcknowledged,
        a2uiSurface = a2uiSurfaceJson?.let { runCatching { dbJson.decodeFromString<A2UISurface>(it) }.getOrNull() },
        createdAtMs = createdAtMs
    )

    companion object {
        fun fromModel(model: AgentTurn): AgentTurnEntity = AgentTurnEntity(
            id = model.id,
            missionId = model.missionId,
            sequence = model.sequence,
            role = model.role,
            content = model.content,
            intent = model.intent,
            toolName = model.toolName,
            toolArgumentsJson = model.toolArgumentsJson,
            toolResultJson = model.toolResultJson,
            safetyDecisionJson = model.safetyDecision?.let { dbJson.encodeToString(it) },
            safetyAcknowledged = model.safetyAcknowledged,
            a2uiSurfaceJson = model.a2uiSurface?.let { dbJson.encodeToString(it) },
            createdAtMs = model.createdAtMs
        )
    }
}

@Entity(
    tableName = "artifacts",
    foreignKeys = [
        ForeignKey(
            entity = MissionEntity::class,
            parentColumns = ["id"],
            childColumns = ["mission_id"],
            onDelete = ForeignKey.CASCADE
        )
    ],
    indices = [Index(value = ["mission_id"]), Index(value = ["status"])]
)
data class ArtifactEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "mission_id") val missionId: String,
    val type: ArtifactType,
    val title: String,
    val summary: String,
    val version: Int,
    val status: ArtifactStatus,
    @ColumnInfo(name = "payload_json") val payloadJson: String,
    @ColumnInfo(name = "reviewer_feedback") val reviewerFeedback: String?,
    @ColumnInfo(name = "checkpoint_id") val checkpointId: String?,
    @ColumnInfo(name = "created_at_ms") val createdAtMs: Long,
    @ColumnInfo(name = "updated_at_ms") val updatedAtMs: Long
) {
    fun toModel(): ArtifactRecord = ArtifactRecord(
        id = id,
        missionId = missionId,
        type = type,
        title = title,
        summary = summary,
        version = version,
        status = status,
        payloadJson = payloadJson,
        reviewerFeedback = reviewerFeedback,
        checkpointId = checkpointId,
        createdAtMs = createdAtMs,
        updatedAtMs = updatedAtMs
    )

    companion object {
        fun fromModel(model: ArtifactRecord): ArtifactEntity = ArtifactEntity(
            id = model.id,
            missionId = model.missionId,
            type = model.type,
            title = model.title,
            summary = model.summary,
            version = model.version,
            status = model.status,
            payloadJson = model.payloadJson,
            reviewerFeedback = model.reviewerFeedback,
            checkpointId = model.checkpointId,
            createdAtMs = model.createdAtMs,
            updatedAtMs = model.updatedAtMs
        )
    }
}

@Entity(
    tableName = "checkpoints",
    foreignKeys = [
        ForeignKey(
            entity = MissionEntity::class,
            parentColumns = ["id"],
            childColumns = ["mission_id"],
            onDelete = ForeignKey.CASCADE
        )
    ],
    indices = [Index(value = ["mission_id", "created_at_ms"])]
)
data class CheckpointEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "mission_id") val missionId: String,
    val kind: CheckpointKind,
    val label: String,
    val reference: String,
    @ColumnInfo(name = "metadata_json") val metadataJson: String,
    @ColumnInfo(name = "created_at_ms") val createdAtMs: Long,
    @ColumnInfo(name = "rolled_back") val rolledBack: Boolean
) {
    fun toModel(): MissionCheckpoint = MissionCheckpoint(
        id = id,
        missionId = missionId,
        kind = kind,
        label = label,
        reference = reference,
        metadataJson = metadataJson,
        createdAtMs = createdAtMs,
        rolledBack = rolledBack
    )

    companion object {
        fun fromModel(model: MissionCheckpoint): CheckpointEntity = CheckpointEntity(
            id = model.id,
            missionId = model.missionId,
            kind = model.kind,
            label = model.label,
            reference = model.reference,
            metadataJson = model.metadataJson,
            createdAtMs = model.createdAtMs,
            rolledBack = model.rolledBack
        )
    }
}
