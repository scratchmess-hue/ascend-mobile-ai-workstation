package com.antigravity.omni.feature.orbit

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.antigravity.omni.core.designsystem.components.GlassCard
import com.antigravity.omni.core.designsystem.components.HoldToConfirmPill
import com.antigravity.omni.core.designsystem.components.StatusPillBadge
import com.antigravity.omni.core.designsystem.theme.OmniColors
import com.antigravity.omni.core.designsystem.theme.statusGlowColor
import com.antigravity.omni.core.model.ApprovalRequest
import com.antigravity.omni.core.model.ExecutionSurface
import com.antigravity.omni.core.model.GateRequirement
import com.antigravity.omni.core.model.Mission
import com.antigravity.omni.core.model.MissionStatus

/**
 * Orbit (Mission Control):
 * Parallel floating cards for Coding Agents and Live Device-Control Agents with live intent ticker,
 * progress ring, surface mode badge (Ghost Display / Active Screen / Cloud Sandbox), and inline approval gates.
 */
@Composable
fun OrbitScreen(
    missions: List<Mission>,
    pendingApprovals: List<ApprovalRequest>,
    killSwitchHalted: Boolean,
    onPauseMission: (String) -> Unit,
    onResumeMission: (String) -> Unit,
    onRollbackMission: (String) -> Unit,
    onApproveRequest: (String) -> Unit,
    onDenyRequest: (String) -> Unit,
    onHaltAll: () -> Unit,
    onResetKillSwitch: () -> Unit,
    modifier: Modifier = Modifier
) {
    LazyColumn(
        modifier = modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        item {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = 12.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column {
                    Text("Orbit Mission Control", color = OmniColors.TextPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
                    Text("${missions.size} mission(s) tracked", color = OmniColors.TextSecondary, fontSize = 12.sp)
                }
                if (killSwitchHalted) {
                    StatusPillBadge(
                        label = "HALTED • TAP RESET",
                        accent = OmniColors.GlowCoral,
                        modifier = Modifier.clickable { onResetKillSwitch() }
                    )
                } else {
                    StatusPillBadge(
                        label = "HALT ALL",
                        accent = OmniColors.GlowCoral,
                        modifier = Modifier.clickable { onHaltAll() }
                    )
                }
            }
        }

        items(pendingApprovals, key = { it.id }) { req ->
            GlassCard(glowColor = OmniColors.GlowAmber, modifier = Modifier.fillMaxWidth()) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Text("Safety Gate: ${req.actionName}", color = OmniColors.GlowAmber, fontSize = 14.sp, fontWeight = FontWeight.Bold)
                    StatusPillBadge(label = req.riskAssessment.tier.name, accent = OmniColors.GlowAmber)
                }
                Spacer(Modifier.height(6.dp))
                Text(req.intent, color = OmniColors.TextPrimary, fontSize = 13.sp)
                if (!req.geminiSafetyExplanation.isNullOrBlank()) {
                    Spacer(Modifier.height(4.dp))
                    Text(req.geminiSafetyExplanation.orEmpty(), color = OmniColors.TextSecondary, fontSize = 12.sp)
                }
                Spacer(Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    HoldToConfirmPill(
                        label = if (req.riskAssessment.gate == GateRequirement.BIOMETRIC_PROMPT_REQUIRED) {
                            "Hold for Biometric Unlock"
                        } else {
                            "Hold to Confirm Action"
                        },
                        accent = OmniColors.GlowAmber,
                        onConfirmed = { onApproveRequest(req.id) },
                        modifier = Modifier.weight(1f)
                    )
                    StatusPillBadge(
                        label = "Deny",
                        accent = OmniColors.GlowCoral,
                        modifier = Modifier.clickable { onDenyRequest(req.id) }
                    )
                }
            }
        }

        items(missions, key = { it.id }) { mission ->
            val glow = statusGlowColor(mission.status, mission.surface)
            val surfaceLabel = when (mission.surface) {
                ExecutionSurface.GHOST_VIRTUAL_DISPLAY -> "Ghost Display ${mission.displaySessionId ?: "#1"}"
                ExecutionSurface.ACTIVE_PHYSICAL_SCREEN -> "Active Screen"
                ExecutionSurface.REMOTE_CLOUD_SANDBOX -> "Cloud Sandbox"
                ExecutionSurface.LOCAL_ON_DEVICE_RUNTIME -> "Local JGit"
            }

            GlassCard(glowColor = glow, modifier = Modifier.fillMaxWidth()) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(mission.title, color = OmniColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                        Spacer(Modifier.height(4.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            StatusPillBadge(label = surfaceLabel, accent = glow)
                            StatusPillBadge(label = mission.kind.name, accent = OmniColors.GlowCyan)
                        }
                    }
                    CircularProgressIndicator(
                        progress = { mission.progressFraction.coerceIn(0.05f, 1f) },
                        modifier = Modifier.size(34.dp),
                        color = glow,
                        strokeWidth = 3.dp
                    )
                }
                Spacer(Modifier.height(10.dp))
                Text(
                    text = "Intent: ${mission.currentIntent}",
                    color = OmniColors.TextSecondary,
                    fontSize = 12.sp
                )
                Spacer(Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (mission.status == MissionStatus.RUNNING || mission.status == MissionStatus.PLANNING) {
                        StatusPillBadge(
                            label = "Pause",
                            accent = OmniColors.GlowAmber,
                            modifier = Modifier.clickable { onPauseMission(mission.id) }
                        )
                    } else if (mission.status == MissionStatus.PAUSED || mission.status == MissionStatus.HALTED_BY_KILL_SWITCH) {
                        StatusPillBadge(
                            label = "Resume",
                            accent = OmniColors.GlowEmerald,
                            modifier = Modifier.clickable { onResumeMission(mission.id) }
                        )
                    }
                    StatusPillBadge(
                        label = "Rollback",
                        accent = OmniColors.GlowViolet,
                        modifier = Modifier.clickable { onRollbackMission(mission.id) }
                    )
                }
            }
        }

        item { Spacer(Modifier.height(120.dp)) }
    }
}
