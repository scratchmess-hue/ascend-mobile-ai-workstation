package com.antigravity.omni.core.agent

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.antigravity.omni.core.brain.ComputerUseMobileLoop
import com.antigravity.omni.core.brain.MultiProviderLlmRouter
import com.antigravity.omni.core.database.OmniRepository
import com.antigravity.omni.core.devicecontrol.TieredDeviceActuatorRouter
import com.antigravity.omni.core.devicecontrol.shizuku.VirtualDisplaySessionManager
import com.antigravity.omni.core.model.MissionStatus
import com.antigravity.omni.core.runtime.LocalJGitWorkspaceRuntime
import com.antigravity.omni.core.runtime.RemoteSandboxClient
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import kotlinx.coroutines.flow.first
import java.util.concurrent.atomic.AtomicReference
import javax.inject.Singleton

/**
 * WorkManager worker ensuring interrupted RUNNING/QUEUED missions resume cleanly
 * across process restarts or transient background reclamation.
 */
class MissionResumptionWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val orchestrator = orchestratorRef.get() ?: return Result.success()
        val missions = orchestrator.observeMissions().first()
        val resumable = missions.filter {
            it.status == MissionStatus.QUEUED || it.status == MissionStatus.RUNNING
        }
        for (mission in resumable) {
            orchestrator.resumeMission(mission.id)
        }
        return Result.success()
    }

    companion object {
        private val orchestratorRef = AtomicReference<UnifiedMissionOrchestrator?>(null)
        fun bindOrchestrator(orchestrator: UnifiedMissionOrchestrator) {
            orchestratorRef.set(orchestrator)
        }
    }
}

@Module
@InstallIn(SingletonComponent::class)
object AgentModule {

    @Provides
    @Singleton
    fun provideArtifactEngine(repository: OmniRepository): ArtifactEngine = ArtifactEngine(repository)

    @Provides
    @Singleton
    fun provideCheckpointRollbackManager(
        repository: OmniRepository,
        remoteSandbox: RemoteSandboxClient,
        localRuntime: LocalJGitWorkspaceRuntime,
        actuatorRouter: TieredDeviceActuatorRouter
    ): CheckpointRollbackManager = CheckpointRollbackManager(
        repository = repository,
        codingRuntimeProvider = { if (remoteSandbox.isConnected()) remoteSandbox else localRuntime },
        actuatorProvider = { actuatorRouter.resolveBestActuator() }
    )

    @Provides
    @Singleton
    fun provideUnifiedMissionOrchestrator(
        repository: OmniRepository,
        artifactEngine: ArtifactEngine,
        checkpointManager: CheckpointRollbackManager,
        actuatorRouter: TieredDeviceActuatorRouter,
        computerUseLoop: ComputerUseMobileLoop,
        llmRouter: MultiProviderLlmRouter,
        localRuntime: LocalJGitWorkspaceRuntime,
        remoteSandbox: RemoteSandboxClient,
        virtualDisplays: VirtualDisplaySessionManager,
        approvalGate: ApprovalGateCoordinator,
        killSwitch: HardwareKillSwitch
    ): UnifiedMissionOrchestrator = UnifiedMissionOrchestrator(
        repository = repository,
        artifactEngine = artifactEngine,
        checkpointManager = checkpointManager,
        actuatorRouter = actuatorRouter,
        computerUseLoop = computerUseLoop,
        llmRouter = llmRouter,
        localCodingRuntime = localRuntime,
        remoteSandboxClient = remoteSandbox,
        virtualDisplays = virtualDisplays,
        approvalGate = approvalGate,
        killSwitch = killSwitch
    ).also { MissionResumptionWorker.bindOrchestrator(it) }
}
