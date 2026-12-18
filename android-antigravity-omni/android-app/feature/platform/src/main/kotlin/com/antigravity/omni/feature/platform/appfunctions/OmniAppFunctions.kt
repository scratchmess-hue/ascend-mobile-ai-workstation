package com.antigravity.omni.feature.platform.appfunctions

import android.app.Service
import android.content.Intent
import android.os.IBinder
import androidx.appfunctions.AppFunctionDeniedException
import androidx.appfunctions.AppFunctionElementNotFoundException
import androidx.appfunctions.AppFunctionInvalidArgumentException
import androidx.appfunctions.AppFunctionPermissionRequiredException
import androidx.appfunctions.AppFunctionSerializable
import androidx.appfunctions.service.AppFunction
import com.antigravity.omni.core.database.OmniRepository
import com.antigravity.omni.core.model.ArtifactStatus
import com.antigravity.omni.core.model.ExecutionSurface
import com.antigravity.omni.core.model.Mission
import com.antigravity.omni.core.model.MissionKind
import com.antigravity.omni.core.model.MissionStatus
import com.antigravity.omni.core.model.ModelEndpointConfig
import com.antigravity.omni.core.model.ModelTier
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.SensitiveAppShield
import kotlinx.coroutines.flow.first
import java.util.UUID

@AppFunctionSerializable(isDescribedByKDoc = true)
data class MissionDispatchResponse(
    val missionId: String,
    val status: String,
    val surface: String,
    val summary: String
)

@AppFunctionSerializable(isDescribedByKDoc = true)
data class ArtifactDecisionResponse(
    val artifactId: String,
    val newStatus: String,
    val summary: String
)

@AppFunctionSerializable(isDescribedByKDoc = true)
data class ActiveAgentsSummaryResponse(
    val runningCount: Int,
    val awaitingApprovalCount: Int,
    val pendingArtifactsCount: Int,
    val killSwitchActive: Boolean,
    val summaryLines: List<String>
)

/**
 * Callback bridge allowing Phase 5's UnifiedMissionOrchestrator to execute missions launched
 * externally by the OS Gemini Assistant via Android 16+ AppFunctions (Android MCP).
 */
interface AppFunctionMissionDispatcher {
    suspend fun onMissionQueued(mission: Mission)
}

/**
 * Outbound System Gemini Bridge exposing Antigravity Omni's core capabilities via
 * Android 16+ `@AppFunction` annotations (with KSP schema generation and AppFunctionException error mapping).
 */
class OmniAppFunctions(
    private val repository: OmniRepository,
    private val sensitiveAppShield: SensitiveAppShield,
    private val killSwitch: HardwareKillSwitch,
    private val dispatcher: AppFunctionMissionDispatcher? = null
) {
    /**
     * Launches an autonomous software engineering mission in Antigravity Omni.
     */
    @AppFunction(isEnabled = true, isDescribedByKDoc = true)
    suspend fun launchCodingMission(
        prompt: String,
        repoPath: String = "",
        modelTier: String = "DEEP_REASONING"
    ): MissionDispatchResponse {
        val cleanPrompt = prompt.trim()
        if (cleanPrompt.isEmpty()) {
            throw AppFunctionInvalidArgumentException("Coding mission prompt must not be empty.")
        }
        if (killSwitch.isHaltedNow()) {
            throw AppFunctionDeniedException("Hardware emergency kill-switch is active; reset before dispatching.")
        }

        val tier = runCatching { ModelTier.valueOf(modelTier.uppercase()) }
            .getOrDefault(ModelTier.DEEP_REASONING)
        val now = System.currentTimeMillis()
        val mission = Mission(
            id = "m-code-${UUID.randomUUID().toString().take(8)}",
            title = cleanPrompt.take(54),
            prompt = cleanPrompt,
            kind = MissionKind.CODING,
            status = MissionStatus.QUEUED,
            surface = ExecutionSurface.REMOTE_CLOUD_SANDBOX,
            repoPath = repoPath.ifBlank { null },
            currentIntent = "Queued via Android AppFunctions (System Gemini)",
            modelConfig = ModelEndpointConfig(tier = tier, modelId = tier.defaultModelId),
            createdAtMs = now,
            updatedAtMs = now
        )
        repository.upsertMission(mission)
        dispatcher?.onMissionQueued(mission)
        return MissionDispatchResponse(
            missionId = mission.id,
            status = mission.status.name,
            surface = mission.surface.name,
            summary = "Queued coding mission '${mission.title}' on ${tier.defaultModelId}."
        )
    }

    /**
     * Launches a full-device autonomous UI automation mission on Ghost Virtual Display or Active Screen.
     */
    @AppFunction(isEnabled = true, isDescribedByKDoc = true)
    suspend fun runDeviceAutomation(
        goal: String,
        targetApp: String = "",
        useGhostDisplay: Boolean = true
    ): MissionDispatchResponse {
        val cleanGoal = goal.trim()
        if (cleanGoal.isEmpty()) {
            throw AppFunctionInvalidArgumentException("Device automation goal must not be empty.")
        }
        if (killSwitch.isHaltedNow()) {
            throw AppFunctionDeniedException("Hardware emergency kill-switch is active.")
        }
        if (targetApp.isNotBlank() && sensitiveAppShield.isPackageBlocked(targetApp)) {
            throw AppFunctionPermissionRequiredException(
                "Target app '$targetApp' is protected by Sensitive App Shield and requires in-app biometric unlock."
            )
        }

        val now = System.currentTimeMillis()
        val surface = if (useGhostDisplay) {
            ExecutionSurface.GHOST_VIRTUAL_DISPLAY
        } else {
            ExecutionSurface.ACTIVE_PHYSICAL_SCREEN
        }
        val mission = Mission(
            id = "m-dev-${UUID.randomUUID().toString().take(8)}",
            title = cleanGoal.take(54),
            prompt = cleanGoal,
            kind = MissionKind.DEVICE_TAKEOVER,
            status = MissionStatus.QUEUED,
            surface = surface,
            targetPackage = targetApp.ifBlank { null },
            currentIntent = "Queued device takeover via System Gemini",
            modelConfig = ModelEndpointConfig(
                tier = ModelTier.FAST_MOBILE_CONTROL,
                modelId = ModelTier.FAST_MOBILE_CONTROL.defaultModelId
            ),
            createdAtMs = now,
            updatedAtMs = now
        )
        repository.upsertMission(mission)
        dispatcher?.onMissionQueued(mission)
        return MissionDispatchResponse(
            missionId = mission.id,
            status = mission.status.name,
            surface = surface.name,
            summary = "Queued device automation '${mission.title}' (${surface.name})."
        )
    }

    /**
     * Approves or requests revisions on a pending Artifact (Plan, CodeDiff, or DeviceActionTrace).
     */
    @AppFunction(isEnabled = true, isDescribedByKDoc = true)
    suspend fun approvePendingArtifact(
        artifactId: String,
        approved: Boolean = true,
        feedback: String = ""
    ): ArtifactDecisionResponse {
        if (artifactId.isBlank()) {
            throw AppFunctionInvalidArgumentException("artifactId is required.")
        }
        val existing = repository.getArtifact(artifactId)
            ?: throw AppFunctionElementNotFoundException("Artifact '$artifactId' was not found.")

        val nextStatus = if (approved) ArtifactStatus.APPROVED else ArtifactStatus.REVISION_REQUESTED
        repository.updateArtifactReview(
            id = artifactId,
            status = nextStatus,
            feedback = feedback.ifBlank { null }
        )
        return ArtifactDecisionResponse(
            artifactId = existing.id,
            newStatus = nextStatus.name,
            summary = "Artifact '${existing.title}' marked ${nextStatus.name}."
        )
    }

    /**
     * Summarizes all running/waiting Antigravity Omni agents and pending review artifacts.
     */
    @AppFunction(isEnabled = true, isDescribedByKDoc = true)
    suspend fun summarizeActiveAgents(): ActiveAgentsSummaryResponse {
        val missions = repository.observeMissions().first()
        val pendingArtifacts = repository.observePendingArtifacts().first()
        val running = missions.filter { it.status == MissionStatus.RUNNING || it.status == MissionStatus.PLANNING }
        val waiting = missions.filter { it.status == MissionStatus.AWAITING_APPROVAL }
        val lines = (running + waiting).map { m ->
            "[${m.status.name}] ${m.title} (${m.surface.name}): ${m.currentIntent}"
        }
        return ActiveAgentsSummaryResponse(
            runningCount = running.size,
            awaitingApprovalCount = waiting.size,
            pendingArtifactsCount = pendingArtifacts.size,
            killSwitchActive = killSwitch.isHaltedNow(),
            summaryLines = lines
        )
    }
}

/**
 * Android manifest service entry point hosting OmniAppFunctions for Android 16+ System Gemini MCP.
 */
class OmniAppFunctionService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null
}
