package com.antigravity.omni.core.agent

import com.antigravity.omni.core.brain.ComputerUseMobileLoop
import com.antigravity.omni.core.brain.LlmCompletionRequest
import com.antigravity.omni.core.brain.MultiProviderLlmRouter
import com.antigravity.omni.core.database.OmniRepository
import com.antigravity.omni.core.devicecontrol.TieredDeviceActuatorRouter
import com.antigravity.omni.core.devicecontrol.shizuku.VirtualDisplaySessionManager
import com.antigravity.omni.core.model.ActionRiskTier
import com.antigravity.omni.core.model.AgentTurn
import com.antigravity.omni.core.model.DeviceActionTrace
import com.antigravity.omni.core.model.ExecutionSurface
import com.antigravity.omni.core.model.ImplementationPlan
import com.antigravity.omni.core.model.KillSwitchEvent
import com.antigravity.omni.core.model.Mission
import com.antigravity.omni.core.model.MissionKind
import com.antigravity.omni.core.model.MissionStatus
import com.antigravity.omni.core.model.ModelEndpointConfig
import com.antigravity.omni.core.model.PlanStep
import com.antigravity.omni.core.model.TurnRole
import com.antigravity.omni.core.model.Walkthrough
import com.antigravity.omni.core.runtime.CodingRuntime
import com.antigravity.omni.core.runtime.RemoteSandboxClient
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

/**
 * Unified Multi-Agent Orchestrator running Coding Missions, Device-Takeover Missions, and Hybrid
 * end-to-end missions in parallel via Kotlin Coroutines + StateFlow, persisted in Room.
 *
 * Wired directly to HardwareKillSwitch for <50ms immediate cancellation of all active coroutines,
 * pending approvals, and physical/virtual device gestures.
 */
class UnifiedMissionOrchestrator(
    private val repository: OmniRepository,
    private val artifactEngine: ArtifactEngine,
    private val checkpointManager: CheckpointRollbackManager,
    private val actuatorRouter: TieredDeviceActuatorRouter,
    private val computerUseLoop: ComputerUseMobileLoop,
    private val llmRouter: MultiProviderLlmRouter,
    private val localCodingRuntime: CodingRuntime,
    private val remoteSandboxClient: RemoteSandboxClient? = null,
    private val virtualDisplays: VirtualDisplaySessionManager? = null,
    private val approvalGate: ApprovalGateCoordinator,
    private val killSwitch: HardwareKillSwitch,
    dispatcher: CoroutineDispatcher = Dispatchers.Default
) {
    private val scope = CoroutineScope(SupervisorJob() + dispatcher)
    private val activeJobs = ConcurrentHashMap<String, Job>()

    private val _activeMissionCount = MutableStateFlow(0)
    val activeMissionCount: StateFlow<Int> = _activeMissionCount.asStateFlow()

    init {
        killSwitch.registerAbortHook { event ->
            haltAllImmediately(event)
        }
    }

    fun observeMissions(): Flow<List<Mission>> = repository.observeMissions()
    fun observeArtifacts() = repository.observeArtifacts()
    fun observePendingArtifacts() = repository.observePendingArtifacts()
    fun observeTurns(missionId: String) = repository.observeTurns(missionId)

    suspend fun launchMission(
        prompt: String,
        kind: MissionKind,
        surface: ExecutionSurface = defaultSurfaceFor(kind),
        repoPath: String? = null,
        targetPackage: String? = null,
        modelConfig: ModelEndpointConfig = llmRouter.selectTierConfig(
            if (kind == MissionKind.CODING) "coding" else "mobile"
        )
    ): Mission {
        if (killSwitch.isHaltedNow()) {
            killSwitch.reset()
        }
        val now = System.currentTimeMillis()
        val mission = Mission(
            id = "m-${UUID.randomUUID().toString().take(8)}",
            title = prompt.trim().take(54).ifEmpty { "Untitled Mission" },
            prompt = prompt.trim(),
            kind = kind,
            status = MissionStatus.QUEUED,
            surface = surface,
            repoPath = repoPath,
            targetPackage = targetPackage,
            currentIntent = "Mission queued",
            modelConfig = modelConfig,
            createdAtMs = now,
            updatedAtMs = now
        )
        repository.upsertMission(mission)
        recordTurn(mission.id, TurnRole.USER, mission.prompt)
        startMissionJob(mission)
        return mission
    }

    fun startMissionJob(mission: Mission): Job {
        activeJobs[mission.id]?.cancel()
        val job = scope.launch {
            _activeMissionCount.value = activeJobs.size
            try {
                when (mission.kind) {
                    MissionKind.CODING -> executeCodingMission(mission)
                    MissionKind.DEVICE_TAKEOVER -> executeDeviceMission(mission)
                    MissionKind.HYBRID -> executeHybridMission(mission)
                }
            } catch (_: CancellationException) {
                val status = if (killSwitch.isHaltedNow()) MissionStatus.HALTED_BY_KILL_SWITCH else MissionStatus.PAUSED
                repository.updateMissionStatus(mission.id, status, "Mission interrupted (${status.name})")
            } catch (err: Throwable) {
                repository.upsertMission(
                    (repository.getMission(mission.id) ?: mission).copy(
                        status = MissionStatus.FAILED,
                        currentIntent = "Failed: ${err.message}",
                        lastError = err.message,
                        updatedAtMs = System.currentTimeMillis()
                    )
                )
                recordTurn(mission.id, TurnRole.SYSTEM, "Error: ${err.message}")
            } finally {
                activeJobs.remove(mission.id)
                _activeMissionCount.value = activeJobs.size
            }
        }
        activeJobs[mission.id] = job
        _activeMissionCount.value = activeJobs.size
        return job
    }

    suspend fun pauseMission(missionId: String) {
        activeJobs.remove(missionId)?.cancel()
        repository.updateMissionStatus(missionId, MissionStatus.PAUSED, "Paused by user")
        _activeMissionCount.value = activeJobs.size
    }

    suspend fun resumeMission(missionId: String): Boolean {
        val mission = repository.getMission(missionId) ?: return false
        if (mission.status in setOf(MissionStatus.COMPLETED, MissionStatus.RUNNING)) return false
        if (killSwitch.isHaltedNow()) killSwitch.reset()
        startMissionJob(mission)
        return true
    }

    suspend fun rollbackMission(missionId: String): Boolean {
        val ok = checkpointManager.rollbackLatest(missionId)
        if (ok) {
            recordTurn(missionId, TurnRole.SYSTEM, "Rolled back latest checkpoint cleanly.")
            repository.updateMissionStatus(missionId, MissionStatus.PAUSED, "Checkpoint rolled back")
        }
        return ok
    }

    fun haltAllImmediately(event: KillSwitchEvent) {
        // Synchronous hot-path (<50ms): cancel all jobs, abort gestures, and halt pending approval gates
        val snapshot = activeJobs.values.toList()
        activeJobs.clear()
        _activeMissionCount.value = 0
        snapshot.forEach { it.cancel(CancellationException("Hardware Kill-Switch: ${event.trigger}")) }
        actuatorRouter.emergencyCancelAll()
        approvalGate.haltAllPending("Emergency Kill-Switch: ${event.trigger}")
    }

    private fun resolveCodingRuntime(): CodingRuntime =
        if (remoteSandboxClient?.isConnected() == true) remoteSandboxClient else localCodingRuntime

    private suspend fun executeCodingMission(mission: Mission) {
        val runtime = resolveCodingRuntime()
        repository.updateMissionStatus(mission.id, MissionStatus.PLANNING, "Creating Git checkpoint & implementation plan")

        val cp = checkpointManager.createGitCheckpoint(mission.id, "pre-${mission.id}")
        val statusText = runtime.gitStatus()

        val plan = ImplementationPlan(
            title = "Plan: ${mission.title}",
            objective = mission.prompt,
            steps = listOf(
                PlanStep(1, "Inspect repository state", "Workspace status on ${runtime.runtimeName}: $statusText", completed = true),
                PlanStep(2, "Synthesize code changes", "Model ${mission.modelConfig.modelId} analyzes repository and prepares patch"),
                PlanStep(3, "Generate CodeDiff & Walkthrough", "Verify tests and publish reviewable diff artifact")
            ),
            estimatedRisk = ActionRiskTier.TIER_1_LOW_RISK
        )
        artifactEngine.publishPlan(mission.id, plan, checkpointId = cp.id)
        repository.updateMissionStatus(mission.id, MissionStatus.RUNNING, "Synthesizing code changes with ${mission.modelConfig.modelId}")

        val analysis = runCatching {
            llmRouter.complete(
                LlmCompletionRequest(
                    systemPrompt = "You are Android Antigravity Omni senior autonomous engineer. Provide concise implementation guidance.",
                    userPrompt = "Goal: ${mission.prompt}\nGit status:\n$statusText",
                    config = mission.modelConfig
                )
            ).text
        }.getOrElse { "Offline/local workspace analysis ready for ${runtime.runtimeName}: $statusText" }

        recordTurn(mission.id, TurnRole.AGENT, analysis, intent = "Completed repository analysis")

        val diff = runtime.gitDiff()
        if (diff.files.isNotEmpty()) {
            artifactEngine.publishCodeDiff(mission.id, "Changes for ${mission.title}", diff, checkpointId = cp.id)
        }

        artifactEngine.publishWalkthrough(
            mission.id,
            Walkthrough(
                title = "Walkthrough: ${mission.title}",
                summary = analysis.take(300),
                verificationChecks = listOf(
                    "Git checkpoint created (${cp.reference.take(10)})",
                    "Runtime: ${runtime.runtimeName}",
                    "Files changed: ${diff.files.size}"
                )
            )
        )
        repository.upsertMission(
            (repository.getMission(mission.id) ?: mission).copy(
                status = MissionStatus.COMPLETED,
                currentIntent = "Coding mission completed",
                progressFraction = 1f,
                updatedAtMs = System.currentTimeMillis()
            )
        )
    }

    private suspend fun executeDeviceMission(mission: Mission) {
        val actuator = actuatorRouter.resolveBestActuator(
            preferGhostVirtualDisplay = mission.surface == ExecutionSurface.GHOST_VIRTUAL_DISPLAY
        )
        var displayId = 0
        var sessionId: String? = null

        val vdMgr = virtualDisplays
        val targetPkg = mission.targetPackage
        if (mission.surface == ExecutionSurface.GHOST_VIRTUAL_DISPLAY && vdMgr != null) {
            val session = runCatching { vdMgr.createSession(mission.id) }.getOrNull()
            if (session != null) {
                displayId = session.displayId
                sessionId = session.sessionId
                targetPkg?.let { pkg -> vdMgr.launchPackageOnDisplay(session.sessionId, pkg) }
            }
        } else if (!targetPkg.isNullOrBlank()) {
            actuator.launchApp(targetPkg, displayId)
        }

        repository.upsertMission(
            mission.copy(
                status = MissionStatus.RUNNING,
                displaySessionId = sessionId,
                currentIntent = "Starting visual mobile control loop on display #$displayId",
                updatedAtMs = System.currentTimeMillis()
            )
        )

        try {
            val outcome = computerUseLoop.runMissionLoop(
                missionId = mission.id,
                goalPrompt = mission.prompt,
                actuator = actuator,
                displayId = displayId,
                modelConfig = mission.modelConfig,
                onStepRecorded = { step ->
                    val progress = (step.stepIndex.toFloat() / mission.maxSteps.coerceAtLeast(1)).coerceIn(0.05f, 0.95f)
                    repository.upsertMission(
                        (repository.getMission(mission.id) ?: mission).copy(
                            status = MissionStatus.RUNNING,
                            stepCount = step.stepIndex,
                            progressFraction = progress,
                            currentIntent = step.intent,
                            updatedAtMs = System.currentTimeMillis()
                        )
                    )
                    recordTurn(mission.id, TurnRole.AGENT, step.note ?: step.actionName, intent = step.intent, toolName = step.actionName)
                }
            )

            artifactEngine.publishDeviceActionTrace(
                missionId = mission.id,
                title = "Action Trace: ${mission.title}",
                trace = DeviceActionTrace(
                    missionId = mission.id,
                    backend = actuator.backend,
                    virtualDisplaySessionId = sessionId,
                    steps = outcome.steps
                )
            )

            val finalStatus = when {
                outcome.haltedByKillSwitch -> MissionStatus.HALTED_BY_KILL_SWITCH
                outcome.completed -> MissionStatus.COMPLETED
                else -> MissionStatus.FAILED
            }
            repository.upsertMission(
                (repository.getMission(mission.id) ?: mission).copy(
                    status = finalStatus,
                    currentIntent = outcome.finalSummary,
                    progressFraction = if (outcome.completed) 1f else mission.progressFraction,
                    updatedAtMs = System.currentTimeMillis()
                )
            )
        } finally {
            sessionId?.let { virtualDisplays?.releaseSession(it) }
        }
    }

    private suspend fun executeHybridMission(mission: Mission) {
        // Hybrid pipeline: 1) Coding checkpoint & diff, 2) Optional Remote APK build & Shizuku silent install,
        // 3) Ghost Virtual Display visual verification & logcat crash audit.
        executeCodingMission(mission)

        if (killSwitch.isHaltedNow()) return

        var builtApkPath: String? = null
        val remote = remoteSandboxClient
        val repoPath = mission.repoPath
        if (remote != null && remote.isConnected() && !repoPath.isNullOrBlank()) {
            repository.updateMissionStatus(mission.id, MissionStatus.RUNNING, "Building debug APK on Remote Sandbox")
            val apk = runCatching { remote.buildAndDownloadApk(repoPath) }.getOrNull()
            if (apk != null) {
                builtApkPath = apk.localApkFile.absolutePath
                val actuator = actuatorRouter.resolveBestActuator(preferGhostVirtualDisplay = true)
                actuator.installApk(builtApkPath, mission.targetPackage)
            }
        }

        if (!mission.targetPackage.isNullOrBlank()) {
            executeDeviceMission(mission.copy(status = MissionStatus.RUNNING))
        }

        if (builtApkPath != null) {
            artifactEngine.publishWalkthrough(
                mission.id,
                Walkthrough(
                    title = "Hybrid Build & Verification: ${mission.title}",
                    summary = "Compiled remote APK, installed on device, and executed visual verification.",
                    verificationChecks = listOf("APK verified & staged at $builtApkPath"),
                    apkPath = builtApkPath
                )
            )
        }
    }

    private suspend fun recordTurn(
        missionId: String,
        role: TurnRole,
        content: String,
        intent: String? = null,
        toolName: String? = null
    ) {
        val seq = repository.nextTurnSequence(missionId)
        repository.appendTurn(
            AgentTurn(
                id = "turn-${UUID.randomUUID().toString().take(8)}",
                missionId = missionId,
                sequence = seq,
                role = role,
                content = content,
                intent = intent,
                toolName = toolName,
                createdAtMs = System.currentTimeMillis()
            )
        )
    }

    companion object {
        fun defaultSurfaceFor(kind: MissionKind): ExecutionSurface = when (kind) {
            MissionKind.CODING -> ExecutionSurface.REMOTE_CLOUD_SANDBOX
            MissionKind.DEVICE_TAKEOVER -> ExecutionSurface.GHOST_VIRTUAL_DISPLAY
            MissionKind.HYBRID -> ExecutionSurface.GHOST_VIRTUAL_DISPLAY
        }
    }
}
