package com.antigravity.omni.core.agent

import com.antigravity.omni.core.database.OmniRepository
import com.antigravity.omni.core.model.ArtifactRecord
import com.antigravity.omni.core.model.ArtifactStatus
import com.antigravity.omni.core.model.ArtifactType
import com.antigravity.omni.core.model.CodeDiff
import com.antigravity.omni.core.model.CommandLog
import com.antigravity.omni.core.model.DeviceActionTrace
import com.antigravity.omni.core.model.DiffComment
import com.antigravity.omni.core.model.HunkDecision
import com.antigravity.omni.core.model.ImplementationPlan
import com.antigravity.omni.core.model.Walkthrough
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import java.util.UUID

/**
 * Typed Artifact Engine managing versioned ImplementationPlans, CodeDiffs (with per-hunk
 * accept/reject and line-anchored comments), DeviceActionTraces, CommandLogs, and Walkthroughs.
 */
class ArtifactEngine(
    private val repository: OmniRepository
) {
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    suspend fun publishPlan(
        missionId: String,
        plan: ImplementationPlan,
        checkpointId: String? = null
    ): ArtifactRecord = publish(
        missionId = missionId,
        type = ArtifactType.IMPLEMENTATION_PLAN,
        title = plan.title,
        summary = "${plan.steps.size} steps • risk=${plan.estimatedRisk.name}",
        payloadJson = json.encodeToString(plan),
        checkpointId = checkpointId
    )

    suspend fun publishCodeDiff(
        missionId: String,
        title: String,
        diff: CodeDiff,
        checkpointId: String? = null
    ): ArtifactRecord = publish(
        missionId = missionId,
        type = ArtifactType.CODE_DIFF,
        title = title,
        summary = "${diff.files.size} file(s), ${diff.files.sumOf { it.hunks.size }} hunk(s)",
        payloadJson = json.encodeToString(diff),
        checkpointId = checkpointId
    )

    suspend fun publishDeviceActionTrace(
        missionId: String,
        title: String,
        trace: DeviceActionTrace,
        checkpointId: String? = null
    ): ArtifactRecord = publish(
        missionId = missionId,
        type = ArtifactType.DEVICE_ACTION_TRACE,
        title = title,
        summary = "${trace.steps.size} UI step(s) on ${trace.backend.name}",
        payloadJson = json.encodeToString(trace),
        checkpointId = checkpointId
    )

    suspend fun publishCommandLog(
        missionId: String,
        log: CommandLog
    ): ArtifactRecord = publish(
        missionId = missionId,
        type = ArtifactType.COMMAND_LOG,
        title = "Command: ${log.command.take(44)}",
        summary = "exit=${log.exitCode} (${log.durationMs}ms)",
        payloadJson = json.encodeToString(log),
        checkpointId = null
    )

    suspend fun publishWalkthrough(
        missionId: String,
        walkthrough: Walkthrough
    ): ArtifactRecord = publish(
        missionId = missionId,
        type = ArtifactType.WALKTHROUGH,
        title = walkthrough.title,
        summary = walkthrough.summary.take(120),
        payloadJson = json.encodeToString(walkthrough),
        checkpointId = null
    )

    suspend fun updateHunkDecision(
        artifactId: String,
        filePath: String,
        hunkId: String,
        decision: HunkDecision
    ): CodeDiff? {
        val record = repository.getArtifact(artifactId) ?: return null
        if (record.type != ArtifactType.CODE_DIFF) return null
        val diff = json.decodeFromString<CodeDiff>(record.payloadJson)
        val updated = diff.copy(
            files = diff.files.map { file ->
                if (file.filePath != filePath) file
                else file.copy(hunks = file.hunks.map { h -> if (h.id == hunkId) h.copy(decision = decision) else h })
            }
        )
        repository.upsertArtifact(
            record.copy(
                payloadJson = json.encodeToString(updated),
                version = record.version + 1,
                updatedAtMs = System.currentTimeMillis()
            )
        )
        return updated
    }

    suspend fun addLineComment(
        artifactId: String,
        filePath: String,
        hunkId: String,
        lineNumber: Int,
        author: String,
        body: String
    ): CodeDiff? {
        val record = repository.getArtifact(artifactId) ?: return null
        if (record.type != ArtifactType.CODE_DIFF) return null
        val diff = json.decodeFromString<CodeDiff>(record.payloadJson)
        val comment = DiffComment(
            id = "cmt-${UUID.randomUUID().toString().take(8)}",
            lineNumber = lineNumber,
            author = author,
            body = body,
            createdAtMs = System.currentTimeMillis()
        )
        val updated = diff.copy(
            files = diff.files.map { file ->
                if (file.filePath != filePath) file
                else file.copy(
                    hunks = file.hunks.map { h ->
                        if (h.id == hunkId) h.copy(comments = h.comments + comment) else h
                    }
                )
            }
        )
        repository.upsertArtifact(
            record.copy(
                payloadJson = json.encodeToString(updated),
                version = record.version + 1,
                updatedAtMs = System.currentTimeMillis()
            )
        )
        return updated
    }

    suspend fun reviewArtifact(
        artifactId: String,
        approved: Boolean,
        feedback: String? = null
    ) {
        val status = if (approved) ArtifactStatus.APPROVED else ArtifactStatus.REVISION_REQUESTED
        repository.updateArtifactReview(artifactId, status, feedback)
    }

    private suspend fun publish(
        missionId: String,
        type: ArtifactType,
        title: String,
        summary: String,
        payloadJson: String,
        checkpointId: String?
    ): ArtifactRecord {
        val now = System.currentTimeMillis()
        val record = ArtifactRecord(
            id = "art-${UUID.randomUUID().toString().take(8)}",
            missionId = missionId,
            type = type,
            title = title,
            summary = summary,
            version = 1,
            status = ArtifactStatus.PENDING_REVIEW,
            payloadJson = payloadJson,
            checkpointId = checkpointId,
            createdAtMs = now,
            updatedAtMs = now
        )
        repository.upsertArtifact(record)
        return record
    }
}
