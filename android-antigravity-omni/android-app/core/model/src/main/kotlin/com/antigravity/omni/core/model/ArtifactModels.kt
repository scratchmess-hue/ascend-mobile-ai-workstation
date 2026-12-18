package com.antigravity.omni.core.model

import kotlinx.serialization.Serializable

@Serializable
enum class ArtifactType {
    IMPLEMENTATION_PLAN,
    CODE_DIFF,
    DEVICE_ACTION_TRACE,
    COMMAND_LOG,
    WALKTHROUGH
}

@Serializable
enum class ArtifactStatus {
    PENDING_REVIEW,
    APPROVED,
    REVISION_REQUESTED,
    REJECTED,
    SUPERSEDED
}

@Serializable
data class ArtifactRecord(
    val id: String,
    val missionId: String,
    val type: ArtifactType,
    val title: String,
    val summary: String,
    val version: Int = 1,
    val status: ArtifactStatus = ArtifactStatus.PENDING_REVIEW,
    val payloadJson: String,
    val reviewerFeedback: String? = null,
    val checkpointId: String? = null,
    val createdAtMs: Long,
    val updatedAtMs: Long
)

@Serializable
data class ImplementationPlan(
    val title: String,
    val objective: String,
    val steps: List<PlanStep>,
    val affectedFiles: List<String> = emptyList(),
    val affectedPackages: List<String> = emptyList(),
    val estimatedRisk: ActionRiskTier = ActionRiskTier.TIER_1_LOW_RISK
)

@Serializable
data class PlanStep(
    val index: Int,
    val title: String,
    val detail: String,
    val completed: Boolean = false
)

@Serializable
enum class HunkDecision {
    PENDING,
    ACCEPTED,
    REJECTED
}

@Serializable
data class DiffLine(
    val kind: DiffLineKind,
    val oldLineNumber: Int?,
    val newLineNumber: Int?,
    val text: String
)

@Serializable
enum class DiffLineKind {
    CONTEXT,
    ADDED,
    REMOVED
}

@Serializable
data class DiffComment(
    val id: String,
    val lineNumber: Int,
    val author: String,
    val body: String,
    val createdAtMs: Long
)

@Serializable
data class DiffHunk(
    val id: String,
    val header: String,
    val oldStart: Int,
    val oldCount: Int,
    val newStart: Int,
    val newCount: Int,
    val lines: List<DiffLine>,
    val decision: HunkDecision = HunkDecision.PENDING,
    val comments: List<DiffComment> = emptyList()
)

@Serializable
data class FileDiff(
    val filePath: String,
    val previousPath: String? = null,
    val hunks: List<DiffHunk>
)

@Serializable
data class CodeDiff(
    val repository: String,
    val baseCommitSha: String,
    val files: List<FileDiff>
)

@Serializable
data class DeviceActionStep(
    val stepIndex: Int,
    val timestampMs: Long,
    val displayId: Int,
    val packageName: String,
    val actionName: String,
    val intent: String,
    val pixelX: Int? = null,
    val pixelY: Int? = null,
    val endPixelX: Int? = null,
    val endPixelY: Int? = null,
    val riskTier: ActionRiskTier,
    val screenshotPath: String? = null,
    val succeeded: Boolean,
    val note: String? = null
)

@Serializable
data class DeviceActionTrace(
    val missionId: String,
    val backend: ActuatorBackend,
    val virtualDisplaySessionId: String? = null,
    val replayVideoPath: String? = null,
    val steps: List<DeviceActionStep>
)

@Serializable
data class CommandLog(
    val command: String,
    val workingDirectory: String,
    val exitCode: Int,
    val stdout: String,
    val stderr: String,
    val durationMs: Long
)

@Serializable
data class Walkthrough(
    val title: String,
    val summary: String,
    val verificationChecks: List<String>,
    val screenshotPaths: List<String> = emptyList(),
    val apkPath: String? = null
)

@Serializable
enum class CheckpointKind {
    GIT_SNAPSHOT,
    SETTINGS_BACKUP,
    FILE_BACKUP
}

@Serializable
data class MissionCheckpoint(
    val id: String,
    val missionId: String,
    val kind: CheckpointKind,
    val label: String,
    val reference: String,
    val metadataJson: String = "{}",
    val createdAtMs: Long,
    val rolledBack: Boolean = false
)
