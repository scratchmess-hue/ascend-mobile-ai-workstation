package com.antigravity.omni.core.brain

import com.antigravity.omni.core.devicecontrol.DeviceActuator
import com.antigravity.omni.core.devicecontrol.DeviceGlobalAction
import com.antigravity.omni.core.devicecontrol.accessibility.SemanticTreeSerializer
import com.antigravity.omni.core.model.ApprovalRequest
import com.antigravity.omni.core.model.ApprovalResolution
import com.antigravity.omni.core.model.CoordinateDenormalizer
import com.antigravity.omni.core.model.DeviceActionStep
import com.antigravity.omni.core.model.GateRequirement
import com.antigravity.omni.core.model.MobileActionCall
import com.antigravity.omni.core.model.MobileActionResult
import com.antigravity.omni.core.model.ModelEndpointConfig
import com.antigravity.omni.core.security.ActionClassificationInput
import com.antigravity.omni.core.security.ActionRiskClassifier
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.LocalReflexRedactor
import com.antigravity.omni.core.security.PiiSecretRedactor
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.UUID

data class MobileLoopOutcome(
    val completed: Boolean,
    val haltedByKillSwitch: Boolean = false,
    val blockedByPromptInjection: Boolean = false,
    val finalSummary: String,
    val steps: List<DeviceActionStep>
)

/**
 * Continuous observe -> reason -> act -> verify loop for Gemini Computer Use (`environment: "mobile"`).
 *
 * - Denormalizes 0..1000 coordinates to exact physical or virtual display pixel dimensions.
 * - Streams live `intent` updates to the HUD overlay and Orbit mission cards.
 * - Strictly enforces Gemini `safety_decision` + 4-Tier ActionRiskClassifier via ApprovalGateCoordinator.
 * - Sends `safety_acknowledgement: true` in `function_result` only after explicit user confirmation.
 * - Checks HardwareKillSwitch before and after every step (<50ms abort).
 */
class ComputerUseMobileLoop(
    private val transport: ComputerUseTransport,
    private val riskClassifier: ActionRiskClassifier,
    private val approvalGate: ApprovalGateCoordinator,
    private val killSwitch: HardwareKillSwitch,
    private val redactor: PiiSecretRedactor,
    private val localReflexRedactor: LocalReflexRedactor? = null
) {
    private val _liveIntent = MutableStateFlow("Idle")
    val liveIntent: StateFlow<String> = _liveIntent.asStateFlow()

    suspend fun runMissionLoop(
        missionId: String,
        goalPrompt: String,
        actuator: DeviceActuator,
        displayId: Int,
        modelConfig: ModelEndpointConfig,
        onStepRecorded: suspend (DeviceActionStep) -> Unit = {}
    ): MobileLoopOutcome {
        val recordedSteps = mutableListOf<DeviceActionStep>()
        var previousInteractionId: String? = null
        var pendingResults: List<MobileActionResult> = emptyList()
        var stepCounter = 0

        while (stepCounter < modelConfig.maxSteps) {
            if (killSwitch.isHaltedNow()) {
                _liveIntent.value = "Halted by hardware kill-switch"
                return MobileLoopOutcome(
                    completed = false,
                    haltedByKillSwitch = true,
                    finalSummary = "Mission halted immediately by hardware emergency kill-switch.",
                    steps = recordedSteps
                )
            }

            // 1. OBSERVE
            _liveIntent.value = "Observing display #$displayId..."
            val observation = actuator.observe(displayId = displayId, includeSetOfMark = true)
            if (observation.blockedReason != null) {
                return MobileLoopOutcome(
                    completed = false,
                    finalSummary = "Paused: ${observation.blockedReason}",
                    steps = recordedSteps
                )
            }

            val redactedTree = redactor.redactWithLocalReflex(
                text = observation.serializedTree,
                missionId = missionId,
                localReflex = localReflexRedactor
            ).redactedText

            val widthPx = observation.frame?.widthPx ?: observation.tree?.screenWidthPx ?: 1080
            val heightPx = observation.frame?.heightPx ?: observation.tree?.screenHeightPx ?: 2400

            // 2. REASON
            val turn = transport.requestNextStep(
                config = modelConfig,
                goalPrompt = goalPrompt,
                previousInteractionId = previousInteractionId,
                screenshotBase64 = observation.frame?.jpegBase64,
                screenshotMimeType = observation.frame?.mimeType ?: "image/jpeg",
                semanticTree = redactedTree,
                lastActionResults = pendingResults
            )
            previousInteractionId = turn.interactionId.ifBlank { previousInteractionId }

            if (turn.promptInjectionBlocked) {
                _liveIntent.value = "Blocked suspected prompt injection"
                return MobileLoopOutcome(
                    completed = false,
                    blockedByPromptInjection = true,
                    finalSummary = "Execution halted: Gemini prompt injection detector flagged adversarial UI content.",
                    steps = recordedSteps
                )
            }

            if (turn.actionCalls.isEmpty()) {
                val summary = turn.outputText ?: "Mobile task completed."
                _liveIntent.value = summary
                return MobileLoopOutcome(
                    completed = true,
                    finalSummary = summary,
                    steps = recordedSteps
                )
            }

            // 3. ACT + VERIFY each returned action call
            val resultsThisTurn = mutableListOf<MobileActionResult>()
            for (call in turn.actionCalls) {
                if (killSwitch.isHaltedNow()) {
                    return MobileLoopOutcome(
                        completed = false,
                        haltedByKillSwitch = true,
                        finalSummary = "Halted mid-turn by kill-switch.",
                        steps = recordedSteps
                    )
                }

                stepCounter++
                val stepIntent = call.arguments.intent.ifBlank { "Executing ${call.name}" }
                _liveIntent.value = stepIntent

                // Evaluate 4-tier policy + Gemini safety_decision
                val assessment = riskClassifier.classify(
                    ActionClassificationInput(
                        actionName = call.name,
                        intent = stepIntent,
                        targetPackage = observation.tree?.packageName ?: call.arguments.appName,
                        arguments = buildMap {
                            call.arguments.appName?.let { put("app_name", it) }
                            call.arguments.text?.let { put("text", it) }
                            call.arguments.key?.let { put("key", it) }
                        },
                        isFlagSecure = observation.tree?.isSecureWindow == true,
                        geminiSafetyDecision = call.arguments.safetyDecision
                    )
                )

                var safetyAck = false
                if (assessment.gate != GateRequirement.AUTO_ALLOW) {
                    _liveIntent.value = "Awaiting confirmation: $stepIntent"
                    val request = ApprovalRequest(
                        id = "cu-${UUID.randomUUID().toString().take(8)}",
                        missionId = missionId,
                        actionName = call.name,
                        intent = stepIntent,
                        targetPackage = observation.tree?.packageName ?: call.arguments.appName,
                        riskAssessment = assessment,
                        geminiSafetyExplanation = call.arguments.safetyDecision?.explanation,
                        createdAtMs = System.currentTimeMillis()
                    )
                    val decision = approvalGate.awaitApproval(request)
                    val approved = decision.resolution == ApprovalResolution.APPROVED ||
                        decision.resolution == ApprovalResolution.APPROVED_WITH_BIOMETRIC

                    if (!approved) {
                        val deniedStep = DeviceActionStep(
                            stepIndex = stepCounter,
                            timestampMs = System.currentTimeMillis(),
                            displayId = displayId,
                            packageName = observation.tree?.packageName.orEmpty(),
                            actionName = call.name,
                            intent = stepIntent,
                            riskTier = assessment.tier,
                            succeeded = false,
                            note = "Denied: ${decision.resolution}"
                        )
                        recordedSteps += deniedStep
                        onStepRecorded(deniedStep)
                        resultsThisTurn += MobileActionResult(
                            callId = call.id,
                            status = if (decision.resolution == ApprovalResolution.HALTED) "halted" else "denied",
                            safetyAcknowledgement = false,
                            message = "User declined action: ${decision.feedback.orEmpty()}"
                        )
                        if (decision.resolution == ApprovalResolution.HALTED) {
                            return MobileLoopOutcome(false, haltedByKillSwitch = true, finalSummary = "Halted by user.", steps = recordedSteps)
                        }
                        continue
                    }
                    safetyAck = assessment.requiresSafetyAcknowledgement
                }

                // Execute action with exact denormalized pixel coordinates
                val execOutcome = executeMobileAction(
                    call = call,
                    actuator = actuator,
                    displayId = displayId,
                    widthPx = widthPx,
                    heightPx = heightPx,
                    tree = observation.tree
                )

                val recorded = DeviceActionStep(
                    stepIndex = stepCounter,
                    timestampMs = System.currentTimeMillis(),
                    displayId = displayId,
                    packageName = observation.tree?.packageName.orEmpty(),
                    actionName = call.name,
                    intent = stepIntent,
                    pixelX = execOutcome.pixelX,
                    pixelY = execOutcome.pixelY,
                    endPixelX = execOutcome.endPixelX,
                    endPixelY = execOutcome.endPixelY,
                    riskTier = assessment.tier,
                    succeeded = execOutcome.succeeded,
                    note = execOutcome.message
                )
                recordedSteps += recorded
                onStepRecorded(recorded)

                resultsThisTurn += MobileActionResult(
                    callId = call.id,
                    status = if (execOutcome.succeeded) "ok" else "error",
                    safetyAcknowledgement = safetyAck,
                    message = execOutcome.message
                )
            }
            pendingResults = resultsThisTurn
        }

        return MobileLoopOutcome(
            completed = false,
            finalSummary = "Reached max step budget (${modelConfig.maxSteps}).",
            steps = recordedSteps
        )
    }

    private data class ActionExecOutcome(
        val succeeded: Boolean,
        val message: String,
        val pixelX: Int? = null,
        val pixelY: Int? = null,
        val endPixelX: Int? = null,
        val endPixelY: Int? = null
    )

    private suspend fun executeMobileAction(
        call: MobileActionCall,
        actuator: DeviceActuator,
        displayId: Int,
        widthPx: Int,
        heightPx: Int,
        tree: com.antigravity.omni.core.model.SemanticUiTree?
    ): ActionExecOutcome {
        val args = call.arguments
        return when (call.name.lowercase()) {
            "open_app" -> {
                val app = args.appName ?: return ActionExecOutcome(false, "Missing app_name")
                val ok = actuator.launchApp(app, displayId)
                ActionExecOutcome(ok, if (ok) "Opened $app" else "Could not launch $app")
            }

            "list_apps" -> {
                val apps = actuator.listInstalledApps()
                val summary = apps.take(80).joinToString(", ") { "${it.label} (${it.packageName})" }
                ActionExecOutcome(true, summary)
            }

            "click" -> {
                val pt = resolveCoordinates(args.x, args.y, args.elementId, widthPx, heightPx, tree)
                    ?: return ActionExecOutcome(false, "Missing x/y or element_id for click")
                val ok = actuator.tap(pt.first, pt.second, displayId)
                ActionExecOutcome(ok, if (ok) "Tapped (${pt.first}, ${pt.second})" else "Tap failed", pt.first, pt.second)
            }

            "long_press" -> {
                val pt = resolveCoordinates(args.x, args.y, args.elementId, widthPx, heightPx, tree)
                    ?: return ActionExecOutcome(false, "Missing coordinates for long_press")
                val durMs = ((args.seconds ?: 2).coerceIn(1, 10)) * 1000L
                val ok = actuator.longPress(pt.first, pt.second, durMs, displayId)
                ActionExecOutcome(ok, if (ok) "Long-pressed (${pt.first}, ${pt.second})" else "Long-press failed", pt.first, pt.second)
            }

            "drag_and_drop" -> {
                val sx = args.startX ?: return ActionExecOutcome(false, "Missing start_x")
                val sy = args.startY ?: return ActionExecOutcome(false, "Missing start_y")
                val ex = args.endX ?: return ActionExecOutcome(false, "Missing end_x")
                val ey = args.endY ?: return ActionExecOutcome(false, "Missing end_y")
                val startPt = CoordinateDenormalizer.denormalize(sx, sy, widthPx, heightPx)
                val endPt = CoordinateDenormalizer.denormalize(ex, ey, widthPx, heightPx)
                val ok = actuator.swipe(startPt.x, startPt.y, endPt.x, endPt.y, 380L, displayId)
                ActionExecOutcome(
                    ok,
                    if (ok) "Dragged (${startPt.x},${startPt.y})->(${endPt.x},${endPt.y})" else "Drag failed",
                    startPt.x, startPt.y, endPt.x, endPt.y
                )
            }

            "type" -> {
                val txt = args.text ?: return ActionExecOutcome(false, "Missing text")
                val ok = actuator.typeText(txt, args.pressEnter, displayId)
                ActionExecOutcome(ok, if (ok) "Typed ${txt.length} chars" else "Type failed")
            }

            "press_key" -> {
                val key = args.key ?: return ActionExecOutcome(false, "Missing key")
                val ok = actuator.pressKey(key, displayId)
                ActionExecOutcome(ok, if (ok) "Pressed $key" else "Key press failed")
            }

            "go_back" -> {
                val ok = actuator.performGlobalAction(DeviceGlobalAction.BACK, displayId)
                ActionExecOutcome(ok, if (ok) "Navigated back" else "Back failed")
            }

            "wait" -> {
                val sec = (args.seconds ?: 1).coerceIn(1, 15)
                delay(sec * 1000L)
                ActionExecOutcome(true, "Waited ${sec}s")
            }

            "take_screenshot" -> {
                ActionExecOutcome(true, "Captured updated frame")
            }

            else -> ActionExecOutcome(false, "Unsupported mobile action: ${call.name}")
        }
    }

    private fun resolveCoordinates(
        normX: Int?,
        normY: Int?,
        elementId: Int?,
        widthPx: Int,
        heightPx: Int,
        tree: com.antigravity.omni.core.model.SemanticUiTree?
    ): Pair<Int, Int>? {
        if (normX != null && normY != null) {
            val pt = CoordinateDenormalizer.denormalize(normX, normY, widthPx, heightPx)
            return pt.x to pt.y
        }
        if (elementId != null && tree != null) {
            val node = SemanticTreeSerializer.findNodeById(tree, elementId) ?: return null
            return node.bounds.centerX to node.bounds.centerY
        }
        return null
    }
}
