package com.antigravity.omni.core.brain

import com.antigravity.omni.core.devicecontrol.DeviceActuator
import com.antigravity.omni.core.devicecontrol.DeviceGlobalAction
import com.antigravity.omni.core.devicecontrol.DeviceObservation
import com.antigravity.omni.core.devicecontrol.ShellExecutionResult
import com.antigravity.omni.core.model.ActuatorBackend
import com.antigravity.omni.core.model.ApprovalResolution
import com.antigravity.omni.core.model.DeviceNotification
import com.antigravity.omni.core.model.InstalledAppInfo
import com.antigravity.omni.core.model.MobileActionArguments
import com.antigravity.omni.core.model.MobileActionCall
import com.antigravity.omni.core.model.MobileActionResult
import com.antigravity.omni.core.model.ModelEndpointConfig
import com.antigravity.omni.core.model.SafetyDecision
import com.antigravity.omni.core.model.SafetyDecisionType
import com.antigravity.omni.core.model.ScreenFrame
import com.antigravity.omni.core.model.SemanticUiTree
import com.antigravity.omni.core.security.ActionRiskClassifier
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.PiiSecretRedactor
import com.antigravity.omni.core.security.SensitiveAppShield
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class Phase3BrainTest {

    private class RecordingActuator : DeviceActuator {
        override val backend: ActuatorBackend = ActuatorBackend.SHIZUKU_VIRTUAL_DISPLAY
        val taps = mutableListOf<Pair<Int, Int>>()
        override fun isAvailable(): Boolean = true
        override suspend fun observe(displayId: Int, includeSetOfMark: Boolean): DeviceObservation =
            DeviceObservation(
                backend = backend,
                displayId = displayId,
                tree = SemanticUiTree(displayId, "com.example.shop", "Checkout", false, 1080, 2400, 1L, emptyList()),
                serializedTree = "DISPLAY=$displayId PKG=com.example.shop SIZE=1080x2400\n[1] Button text=\"Submit\"",
                frame = ScreenFrame(displayId, 1080, 2400, "image/jpeg", "AAAA", 0, 1L)
            )
        override suspend fun tap(x: Int, y: Int, displayId: Int): Boolean {
            taps += x to y
            return true
        }
        override suspend fun doubleTap(x: Int, y: Int, displayId: Int): Boolean = true
        override suspend fun longPress(x: Int, y: Int, durationMs: Long, displayId: Int): Boolean = true
        override suspend fun swipe(startX: Int, startY: Int, endX: Int, endY: Int, durationMs: Long, displayId: Int): Boolean = true
        override suspend fun typeText(text: String, pressEnter: Boolean, displayId: Int): Boolean = true
        override suspend fun pressKey(keyNameOrCode: String, displayId: Int): Boolean = true
        override suspend fun performGlobalAction(action: DeviceGlobalAction, displayId: Int): Boolean = true
        override suspend fun launchApp(packageOrName: String, displayId: Int): Boolean = true
        override suspend fun forceStopApp(packageName: String): Boolean = true
        override suspend fun installApk(apkPath: String, launchPackageAfter: String?, displayId: Int): ShellExecutionResult = ShellExecutionResult(0, "", "")
        override suspend fun toggleSetting(namespace: String, key: String, value: String): ShellExecutionResult = ShellExecutionResult(0, "", "")
        override suspend fun readLogcat(lines: Int, filterSpec: String?): String = ""
        override suspend fun listInstalledApps(): List<InstalledAppInfo> = emptyList()
        override fun cancelActiveGestures() {}
    }

    @Test
    fun `gemini interactions payload sets environment mobile and enable_prompt_injection_detection true`() {
        val payload = GeminiComputerUseClient.buildInteractionsPayload(
            modelId = "gemini-4-hydrogen",
            goalPrompt = "Open settings",
            previousInteractionId = null,
            screenshotBase64 = "ZmFrZQ==",
            screenshotMimeType = "image/jpeg",
            semanticTree = "DISPLAY=2 PKG=com.android.settings",
            lastActionResults = emptyList()
        ).toString()

        assertTrue(payload.contains("\"type\":\"computer_use\""))
        assertTrue(payload.contains("\"environment\":\"mobile\""))
        assertTrue(payload.contains("\"enable_prompt_injection_detection\":true"))
    }

    @Test
    fun `computer use mobile loop denormalizes coordinates, enforces safety_decision, and sends safety_acknowledgement`() = runBlocking {
        val recordedResults = mutableListOf<MobileActionResult>()
        var turnNum = 0
        val fakeTransport = object : ComputerUseTransport {
            override suspend fun requestNextStep(
                config: ModelEndpointConfig,
                goalPrompt: String,
                previousInteractionId: String?,
                screenshotBase64: String?,
                screenshotMimeType: String,
                semanticTree: String,
                lastActionResults: List<MobileActionResult>
            ): ComputerUseTurnResponse {
                recordedResults.addAll(lastActionResults)
                turnNum++
                return if (turnNum == 1) {
                    ComputerUseTurnResponse(
                        interactionId = "int-1",
                        outputText = null,
                        actionCalls = listOf(
                            MobileActionCall(
                                id = "call-1",
                                name = "click",
                                arguments = MobileActionArguments(
                                    intent = "Tap submit checkbox",
                                    x = 500,
                                    y = 250,
                                    safetyDecision = SafetyDecision(
                                        decision = SafetyDecisionType.REQUIRE_CONFIRMATION,
                                        explanation = "Action submits external request"
                                    )
                                )
                            )
                        )
                    )
                } else {
                    ComputerUseTurnResponse(
                        interactionId = "int-2",
                        outputText = "Done!",
                        actionCalls = emptyList()
                    )
                }
            }
        }

        val shield = SensitiveAppShield()
        val approvalGate = ApprovalGateCoordinator()
        val loop = ComputerUseMobileLoop(
            transport = fakeTransport,
            riskClassifier = ActionRiskClassifier(shield),
            approvalGate = approvalGate,
            killSwitch = HardwareKillSwitch(),
            redactor = PiiSecretRedactor()
        )
        val actuator = RecordingActuator()

        val loopJob = async {
            loop.runMissionLoop(
                missionId = "m-loop",
                goalPrompt = "Submit form",
                actuator = actuator,
                displayId = 2,
                modelConfig = ModelEndpointConfig()
            )
        }

        // Wait until safety_decision pauses loop and emits approval request
        while (approvalGate.pendingRequests.value.isEmpty()) {
            delay(5)
        }
        val pending = approvalGate.pendingRequests.value.first()
        assertTrue(pending.riskAssessment.requiresSafetyAcknowledgement)
        approvalGate.resolve(pending.id, ApprovalResolution.APPROVED)

        val outcome = loopJob.await()
        assertTrue(outcome.completed)
        assertEquals(listOf(540 to 600), actuator.taps)
        assertEquals(1, recordedResults.size)
        assertTrue(recordedResults.first().safetyAcknowledgement)
    }

    @Test
    fun `gemini live session builds compliant setup and realtimeInput frames without deprecated media key`() {
        val setup = GeminiLiveVoiceScreenSession.buildSetupFrame("gemini-4-live", "Help me", "Kore").toString()
        assertTrue(setup.contains("models/gemini-4-live"))
        assertTrue(setup.contains("\"proactiveVideo\":true"))
        assertTrue(setup.contains("\"behavior\":\"NON_BLOCKING\""))

        val audioMsg = GeminiLiveVoiceScreenSession.buildAudioRealtimeInput("AAAA").toString()
        assertTrue(audioMsg.contains("\"audio/pcm;rate=16000\""))
        assertFalse(audioMsg.contains("\"media\""))

        val videoMsg = GeminiLiveVoiceScreenSession.buildVideoRealtimeInput("BBBB").toString()
        assertTrue(videoMsg.contains("\"video\""))
        assertTrue(videoMsg.contains("\"image/jpeg\""))
    }

    @Test
    fun `on-device nano reflex engine falls back gracefully offline for notification triage and intent routing`() = runBlocking {
        val engine = OnDeviceNanoReflexEngine(
            deterministicRedactor = PiiSecretRedactor(),
            modelFactory = { null } // Simulate device without AICore Nano
        )
        assertFalse(engine.isNanoAvailable())

        val urgent = engine.triageNotification(
            DeviceNotification("k1", "com.Slack", "Slack", "Prod Alert", "Checkout crash ASAP!", 100L, true)
        )
        assertEquals(NotificationPriority.URGENT, urgent.priority)
        assertTrue(urgent.handledLocally)

        val route = engine.routeSimpleIntent("Reply to Sam on WhatsApp with the APK link")
        assertEquals("com.whatsapp", route.targetPackageHint)
        assertEquals("messaging_reply", route.actionHint)
    }
}
