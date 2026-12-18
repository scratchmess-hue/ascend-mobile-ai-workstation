package com.antigravity.omni

import android.content.Intent
import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Scaffold
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.unit.dp
import androidx.fragment.app.FragmentActivity
import com.antigravity.omni.core.agent.ArtifactEngine
import com.antigravity.omni.core.agent.UnifiedMissionOrchestrator
import com.antigravity.omni.core.brain.ComputerUseMobileLoop
import com.antigravity.omni.core.designsystem.components.FloatingBottomPillDock
import com.antigravity.omni.core.designsystem.components.OmniTab
import com.antigravity.omni.core.designsystem.components.PersistentOmniCapsule
import com.antigravity.omni.core.designsystem.hud.FloatingHudBridge
import com.antigravity.omni.core.designsystem.theme.AntigravityOmniTheme
import com.antigravity.omni.core.designsystem.theme.OmniColors
import com.antigravity.omni.core.devicecontrol.TieredDeviceActuatorRouter
import com.antigravity.omni.core.devicecontrol.shizuku.VirtualDisplaySessionManager
import com.antigravity.omni.core.model.ApprovalResolution
import com.antigravity.omni.core.model.CoordinateDenormalizer
import com.antigravity.omni.core.model.ExecutionSurface
import com.antigravity.omni.core.model.KillSwitchTrigger
import com.antigravity.omni.core.model.MissionKind
import com.antigravity.omni.core.model.PixelPoint
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.feature.artifacts.ArtifactsScreen
import com.antigravity.omni.feature.orbit.OrbitScreen
import com.antigravity.omni.feature.platform.assistant.OmniVoiceInteractionSession
import com.antigravity.omni.feature.platform.notifications.NotificationActionBridge
import com.antigravity.omni.feature.preview.LiveViewportScreen
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.launch
import javax.inject.Inject

/**
 * Adaptive MainActivity supporting:
 * - Phone thumb-first 3-tab dock (Orbit / Artifacts / Live) + Persistent Omni-Capsule
 * - Foldable / Tablet / DeX dual-pane layout morphing (>= 840dp width)
 * - OS Share Sheet (ACTION_SEND) ingestion & Digital Assistant (ACTION_ASSIST) entry
 */
@AndroidEntryPoint
class MainActivity : FragmentActivity() {

    @Inject lateinit var orchestrator: UnifiedMissionOrchestrator
    @Inject lateinit var artifactEngine: ArtifactEngine
    @Inject lateinit var approvalGate: ApprovalGateCoordinator
    @Inject lateinit var killSwitch: HardwareKillSwitch
    @Inject lateinit var actuatorRouter: TieredDeviceActuatorRouter
    @Inject lateinit var virtualDisplays: VirtualDisplaySessionManager
    @Inject lateinit var computerUseLoop: ComputerUseMobileLoop

    private val sharedIncomingPrompt = mutableStateOf("")
    private val launchVoiceImmediately = mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleIncomingIntent(intent)

        FloatingHudBridge.bind(killSwitch) {
            killSwitch.triggerHalt(KillSwitchTrigger.FLOATING_HUD_HALT_PILL, "User took over control")
        }
        NotificationActionBridge.bind(approvalGate, killSwitch) { inlinePrompt ->
            sharedIncomingPrompt.value = inlinePrompt
        }

        setContent {
            AntigravityOmniTheme {
                OmniRootShell(
                    orchestrator = orchestrator,
                    artifactEngine = artifactEngine,
                    approvalGate = approvalGate,
                    killSwitch = killSwitch,
                    actuatorRouter = actuatorRouter,
                    virtualDisplays = virtualDisplays,
                    computerUseLoop = computerUseLoop,
                    initialPrompt = sharedIncomingPrompt.value,
                    initialVoiceActive = launchVoiceImmediately.value
                )
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIncomingIntent(intent)
    }

    private fun handleIncomingIntent(intent: Intent?) {
        if (intent == null) return
        if (intent.action == Intent.ACTION_SEND && intent.type?.startsWith("text/") == true) {
            intent.getStringExtra(Intent.EXTRA_TEXT)?.let { shared ->
                sharedIncomingPrompt.value = shared
            }
        }
        if (intent.action == Intent.ACTION_ASSIST ||
            intent.getBooleanExtra(OmniVoiceInteractionSession.EXTRA_LAUNCH_LIVE_VOICE, false)
        ) {
            launchVoiceImmediately.value = true
        }
    }
}

@Composable
private fun OmniRootShell(
    orchestrator: UnifiedMissionOrchestrator,
    artifactEngine: ArtifactEngine,
    approvalGate: ApprovalGateCoordinator,
    killSwitch: HardwareKillSwitch,
    actuatorRouter: TieredDeviceActuatorRouter,
    virtualDisplays: VirtualDisplaySessionManager,
    computerUseLoop: ComputerUseMobileLoop,
    initialPrompt: String,
    initialVoiceActive: Boolean
) {
    val scope = rememberCoroutineScope()
    val missions by orchestrator.observeMissions().collectAsState(initial = emptyList())
    val artifacts by orchestrator.observeArtifacts().collectAsState(initial = emptyList())
    val pendingArtifacts by orchestrator.observePendingArtifacts().collectAsState(initial = emptyList())
    val pendingApprovals by approvalGate.pendingRequests.collectAsState()
    val halted by killSwitch.isHalted.collectAsState()
    val liveIntent by computerUseLoop.liveIntent.collectAsState()
    val sessions by virtualDisplays.sessions.collectAsState()

    val activeSessionId = sessions.firstOrNull()?.sessionId
    val activeFrameFlow = remember(activeSessionId) {
        activeSessionId?.let { virtualDisplays.observeFrames(it) }
    }
    val activeFrame = activeFrameFlow?.collectAsState()?.value

    var selectedTab by remember { mutableStateOf(OmniTab.ORBIT) }
    var promptDraft by remember(initialPrompt) { mutableStateOf(initialPrompt) }
    var voiceActive by remember(initialVoiceActive) { mutableStateOf(initialVoiceActive) }
    var lastTapMarker by remember { mutableStateOf<PixelPoint?>(null) }

    val screenWidthDp = LocalConfiguration.current.screenWidthDp
    val isDualPane = screenWidthDp >= 840

    fun submitCommand(text: String) {
        val kind = when {
            text.contains("@app", ignoreCase = true) && text.contains("@repo", ignoreCase = true) -> MissionKind.HYBRID
            text.contains("@app", ignoreCase = true) -> MissionKind.DEVICE_TAKEOVER
            else -> MissionKind.CODING
        }
        val surface = if (kind == MissionKind.CODING) {
            ExecutionSurface.LOCAL_ON_DEVICE_RUNTIME
        } else {
            ExecutionSurface.GHOST_VIRTUAL_DISPLAY
        }
        scope.launch {
            orchestrator.launchMission(prompt = text, kind = kind, surface = surface)
        }
        promptDraft = ""
    }

    Scaffold(
        containerColor = OmniColors.Obsidian
    ) { paddingValues ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(OmniColors.Obsidian)
                .padding(paddingValues)
        ) {
            if (isDualPane) {
                // Foldable / Tablet / DeX dual-pane layout: Orbit + Active Review/Live side-by-side
                Row(modifier = Modifier.fillMaxSize()) {
                    Box(modifier = Modifier.weight(0.45f).fillMaxHeight()) {
                        OrbitScreen(
                            missions = missions,
                            pendingApprovals = pendingApprovals,
                            killSwitchHalted = halted,
                            onPauseMission = { id -> scope.launch { orchestrator.pauseMission(id) } },
                            onResumeMission = { id -> scope.launch { orchestrator.resumeMission(id) } },
                            onRollbackMission = { id -> scope.launch { orchestrator.rollbackMission(id) } },
                            onApproveRequest = { id -> approvalGate.resolve(id, ApprovalResolution.APPROVED) },
                            onDenyRequest = { id -> approvalGate.resolve(id, ApprovalResolution.DENIED) },
                            onHaltAll = { killSwitch.triggerHalt(KillSwitchTrigger.FLOATING_HUD_HALT_PILL) },
                            onResetKillSwitch = { killSwitch.reset() }
                        )
                    }
                    Box(modifier = Modifier.weight(0.55f).fillMaxHeight()) {
                        if (selectedTab == OmniTab.LIVE) {
                            LiveViewportScreen(
                                activeFrame = activeFrame,
                                lastTapMarker = lastTapMarker,
                                liveIntent = liveIntent,
                                pulseTerminalLines = listOf("I/AntigravityOmni: Ready (${actuatorRouter.activeBackend()})"),
                                focusLensFileName = "Workspace.kt",
                                focusLensCodeLines = listOf("// Focus Lens ready — open any file from Orbit or Artifacts"),
                                onManualTapViewport = { nx, ny ->
                                    val w = activeFrame?.widthPx ?: 1080
                                    val h = activeFrame?.heightPx ?: 2400
                                    val pt = CoordinateDenormalizer.denormalize(nx, ny, w, h)
                                    lastTapMarker = pt
                                    scope.launch { actuatorRouter.resolveBestActuator().tap(pt.x, pt.y, activeFrame?.displayId ?: 0) }
                                },
                                onFocusLensLineRefactor = { line, txt ->
                                    promptDraft = "Refactor line $line: $txt"
                                }
                            )
                        } else {
                            ArtifactsScreen(
                                artifacts = artifacts,
                                onApprove = { id -> scope.launch { artifactEngine.reviewArtifact(id, true) } },
                                onRequestRevision = { id, fb -> scope.launch { artifactEngine.reviewArtifact(id, false, fb) } },
                                onHunkDecision = { id, file, hunk, dec ->
                                    scope.launch { artifactEngine.updateHunkDecision(id, file, hunk, dec) }
                                }
                            )
                        }
                    }
                }
            } else {
                when (selectedTab) {
                    OmniTab.ORBIT -> OrbitScreen(
                        missions = missions,
                        pendingApprovals = pendingApprovals,
                        killSwitchHalted = halted,
                        onPauseMission = { id -> scope.launch { orchestrator.pauseMission(id) } },
                        onResumeMission = { id -> scope.launch { orchestrator.resumeMission(id) } },
                        onRollbackMission = { id -> scope.launch { orchestrator.rollbackMission(id) } },
                        onApproveRequest = { id -> approvalGate.resolve(id, ApprovalResolution.APPROVED) },
                        onDenyRequest = { id -> approvalGate.resolve(id, ApprovalResolution.DENIED) },
                        onHaltAll = { killSwitch.triggerHalt(KillSwitchTrigger.FLOATING_HUD_HALT_PILL) },
                        onResetKillSwitch = { killSwitch.reset() }
                    )

                    OmniTab.ARTIFACTS -> ArtifactsScreen(
                        artifacts = artifacts,
                        onApprove = { id -> scope.launch { artifactEngine.reviewArtifact(id, true) } },
                        onRequestRevision = { id, fb -> scope.launch { artifactEngine.reviewArtifact(id, false, fb) } },
                        onHunkDecision = { id, file, hunk, dec ->
                            scope.launch { artifactEngine.updateHunkDecision(id, file, hunk, dec) }
                        }
                    )

                    OmniTab.LIVE -> LiveViewportScreen(
                        activeFrame = activeFrame,
                        lastTapMarker = lastTapMarker,
                        liveIntent = liveIntent,
                        pulseTerminalLines = listOf("I/AntigravityOmni: Ready (${actuatorRouter.activeBackend()})"),
                        focusLensFileName = "Workspace.kt",
                        focusLensCodeLines = listOf("// Focus Lens ready — open any file from Orbit or Artifacts"),
                        onManualTapViewport = { nx, ny ->
                            val w = activeFrame?.widthPx ?: 1080
                            val h = activeFrame?.heightPx ?: 2400
                            val pt = CoordinateDenormalizer.denormalize(nx, ny, w, h)
                            lastTapMarker = pt
                            scope.launch { actuatorRouter.resolveBestActuator().tap(pt.x, pt.y, activeFrame?.displayId ?: 0) }
                        },
                        onFocusLensLineRefactor = { line, txt ->
                            promptDraft = "Refactor line $line: $txt"
                        }
                    )
                }
            }

            // Thumb-first Persistent Omni-Capsule + Floating Bottom Pill Dock
            Column(
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .padding(horizontal = 14.dp, vertical = 10.dp),
                horizontalAlignment = Alignment.CenterHorizontally
            ) {
                PersistentOmniCapsule(
                    draft = promptDraft,
                    onDraftChange = { promptDraft = it },
                    liveVoiceActive = voiceActive,
                    onSubmitPrompt = ::submitCommand,
                    onToggleLiveVoice = { voiceActive = !voiceActive },
                    onInsertChip = { chip -> promptDraft = "$promptDraft$chip" },
                    onCaptureScreenOrCamera = { selectedTab = OmniTab.LIVE }
                )
                FloatingBottomPillDock(
                    selectedTab = selectedTab,
                    pendingArtifactCount = pendingArtifacts.size,
                    onTabSelected = { selectedTab = it },
                    modifier = Modifier.padding(top = 8.dp)
                )
            }
        }
    }
}
