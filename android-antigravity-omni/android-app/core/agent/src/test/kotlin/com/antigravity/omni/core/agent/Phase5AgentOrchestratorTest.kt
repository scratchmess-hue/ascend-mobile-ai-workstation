package com.antigravity.omni.core.agent

import com.antigravity.omni.core.brain.ComputerUseMobileLoop
import com.antigravity.omni.core.brain.ComputerUseTransport
import com.antigravity.omni.core.brain.ComputerUseTurnResponse
import com.antigravity.omni.core.brain.MultiProviderLlmRouter
import com.antigravity.omni.core.database.InMemoryOmniRepository
import com.antigravity.omni.core.devicecontrol.DeviceActuator
import com.antigravity.omni.core.devicecontrol.DeviceGlobalAction
import com.antigravity.omni.core.devicecontrol.DeviceObservation
import com.antigravity.omni.core.devicecontrol.ShellExecutionResult
import com.antigravity.omni.core.devicecontrol.TieredDeviceActuatorRouter
import com.antigravity.omni.core.model.ActuatorBackend
import com.antigravity.omni.core.model.ArtifactStatus
import com.antigravity.omni.core.model.ArtifactType
import com.antigravity.omni.core.model.CodeDiff
import com.antigravity.omni.core.model.DiffHunk
import com.antigravity.omni.core.model.DiffLine
import com.antigravity.omni.core.model.DiffLineKind
import com.antigravity.omni.core.model.FileDiff
import com.antigravity.omni.core.model.HunkDecision
import com.antigravity.omni.core.model.InstalledAppInfo
import com.antigravity.omni.core.model.KillSwitchTrigger
import com.antigravity.omni.core.model.MissionKind
import com.antigravity.omni.core.model.MissionStatus
import com.antigravity.omni.core.model.MobileActionArguments
import com.antigravity.omni.core.model.MobileActionCall
import com.antigravity.omni.core.model.MobileActionResult
import com.antigravity.omni.core.model.ModelEndpointConfig
import com.antigravity.omni.core.runtime.LocalJGitWorkspaceRuntime
import com.antigravity.omni.core.security.ActionRiskClassifier
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.InMemoryAesSecretVault
import com.antigravity.omni.core.security.PiiSecretRedactor
import com.antigravity.omni.core.security.SensitiveAppShield
import io.ktor.client.HttpClient
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import java.nio.file.Files

class Phase5AgentOrchestratorTest {

    private class StubActuator : DeviceActuator {
        override val backend = ActuatorBackend.SHIZUKU_VIRTUAL_DISPLAY
        var cancelled = false
        override fun isAvailable() = true
        override suspend fun observe(displayId: Int, includeSetOfMark: Boolean) =
            DeviceObservation(backend, displayId, null, "DISPLAY=$displayId PKG=com.demo", null)
        override suspend fun tap(x: Int, y: Int, displayId: Int) = true
        override suspend fun doubleTap(x: Int, y: Int, displayId: Int) = true
        override suspend fun longPress(x: Int, y: Int, durationMs: Long, displayId: Int) = true
        override suspend fun swipe(startX: Int, startY: Int, endX: Int, endY: Int, durationMs: Long, displayId: Int) = true
        override suspend fun typeText(text: String, pressEnter: Boolean, displayId: Int) = true
        override suspend fun pressKey(keyNameOrCode: String, displayId: Int) = true
        override suspend fun performGlobalAction(action: DeviceGlobalAction, displayId: Int) = true
        override suspend fun launchApp(packageOrName: String, displayId: Int) = true
        override suspend fun forceStopApp(packageName: String) = true
        override suspend fun installApk(apkPath: String, launchPackageAfter: String?, displayId: Int) = ShellExecutionResult(0, "ok", "")
        override suspend fun toggleSetting(namespace: String, key: String, value: String) = ShellExecutionResult(0, "ok", "")
        override suspend fun readLogcat(lines: Int, filterSpec: String?) = ""
        override suspend fun listInstalledApps() = emptyList<InstalledAppInfo>()
        override fun cancelActiveGestures() { cancelled = true }
    }

    @Test
    fun `artifact engine supports hunk decisions, line comments, and review transitions`() = runBlocking {
        val repo = InMemoryOmniRepository()
        val engine = ArtifactEngine(repo)
        val diff = CodeDiff(
            repository = "omni-demo",
            baseCommitSha = "deadbeef",
            files = listOf(
                FileDiff(
                    filePath = "Main.kt",
                    hunks = listOf(
                        DiffHunk(
                            id = "hunk-1",
                            header = "@@ -1,1 +1,1 @@",
                            oldStart = 1, oldCount = 1, newStart = 1, newCount = 1,
                            lines = listOf(DiffLine(DiffLineKind.ADDED, null, 1, "println(\"ok\")"))
                        )
                    )
                )
            )
        )
        val art = engine.publishCodeDiff("m-1", "Demo Diff", diff)
        val updated = engine.updateHunkDecision(art.id, "Main.kt", "hunk-1", HunkDecision.ACCEPTED)
        assertEquals(HunkDecision.ACCEPTED, updated?.files?.first()?.hunks?.first()?.decision)

        val commented = engine.addLineComment(art.id, "Main.kt", "hunk-1", 1, "dev", "Looks clean")
        assertEquals(1, commented?.files?.first()?.hunks?.first()?.comments?.size)

        engine.reviewArtifact(art.id, approved = true, feedback = "LGTM")
        assertEquals(ArtifactStatus.APPROVED, repo.getArtifact(art.id)?.status)
    }

    @Test
    fun `orchestrator runs coding and device missions, publishes traces, rolls back, and honors kill switch`() = runBlocking {
        val repo = InMemoryOmniRepository()
        val wsDir = Files.createTempDirectory("omni-orch-ws").toFile()
        try {
            val localRuntime = LocalJGitWorkspaceRuntime(wsDir)
            localRuntime.writeFile("App.kt", "val x = 1\n")
            localRuntime.gitCreateCheckpoint("base")

            val actuator = StubActuator()
            val router = TieredDeviceActuatorRouter(actuator, actuator)
            val shield = SensitiveAppShield()
            val killSwitch = HardwareKillSwitch()
            val approvalGate = ApprovalGateCoordinator()
            val artifactEngine = ArtifactEngine(repo)
            val cpManager = CheckpointRollbackManager(repo, { localRuntime }, { router.resolveBestActuator() })

            var callNum = 0
            val transport = object : ComputerUseTransport {
                override suspend fun requestNextStep(
                    config: ModelEndpointConfig,
                    goalPrompt: String,
                    previousInteractionId: String?,
                    screenshotBase64: String?,
                    screenshotMimeType: String,
                    semanticTree: String,
                    lastActionResults: List<MobileActionResult>
                ): ComputerUseTurnResponse {
                    callNum++
                    return if (callNum == 1) {
                        ComputerUseTurnResponse(
                            interactionId = "i1",
                            outputText = null,
                            actionCalls = listOf(
                                MobileActionCall("c1", "click", MobileActionArguments(intent = "Open menu", x = 100, y = 200))
                            )
                        )
                    } else {
                        ComputerUseTurnResponse("i2", "Finished device verification", emptyList())
                    }
                }
            }

            val loop = ComputerUseMobileLoop(transport, ActionRiskClassifier(shield), approvalGate, killSwitch, PiiSecretRedactor())
            val llmRouter = MultiProviderLlmRouter(HttpClient(), InMemoryAesSecretVault())

            val orchestrator = UnifiedMissionOrchestrator(
                repository = repo,
                artifactEngine = artifactEngine,
                checkpointManager = cpManager,
                actuatorRouter = router,
                computerUseLoop = loop,
                llmRouter = llmRouter,
                localCodingRuntime = localRuntime,
                approvalGate = approvalGate,
                killSwitch = killSwitch
            )

            // 1. Run coding mission + verify Plan & Walkthrough artifacts + rollback
            val codeMission = orchestrator.launchMission("Fix cart bug", MissionKind.CODING)
            var waited = 0
            while (repo.getMission(codeMission.id)?.status != MissionStatus.COMPLETED && waited < 40) {
                delay(50)
                waited++
            }
            assertEquals(MissionStatus.COMPLETED, repo.getMission(codeMission.id)?.status)
            localRuntime.writeFile("App.kt", "val x = 999\n")
            assertTrue(orchestrator.rollbackMission(codeMission.id))
            assertEquals("val x = 1\n", localRuntime.readFile("App.kt"))

            // 2. Run device takeover mission + verify DeviceActionTrace published
            val devMission = orchestrator.launchMission("Verify checkout UI", MissionKind.DEVICE_TAKEOVER)
            waited = 0
            while (repo.getMission(devMission.id)?.status != MissionStatus.COMPLETED && waited < 40) {
                delay(50)
                waited++
            }
            assertEquals(MissionStatus.COMPLETED, repo.getMission(devMission.id)?.status)
            val artifacts = repo.observeArtifacts().first()
            assertTrue(artifacts.any { it.type == ArtifactType.IMPLEMENTATION_PLAN })
            assertTrue(artifacts.any { it.type == ArtifactType.DEVICE_ACTION_TRACE })

            // 3. Hardware Kill-Switch fires synchronous abort hook cleanly
            killSwitch.triggerHalt(KillSwitchTrigger.VOLUME_DOWN_DOUBLE_PRESS)
            assertTrue(actuator.cancelled)
            assertEquals(0, orchestrator.activeMissionCount.value)
        } finally {
            wsDir.deleteRecursively()
        }
    }
}
