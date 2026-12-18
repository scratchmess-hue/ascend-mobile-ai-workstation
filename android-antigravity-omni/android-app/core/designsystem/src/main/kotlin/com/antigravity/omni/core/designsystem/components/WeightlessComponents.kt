package com.antigravity.omni.core.designsystem.components

import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.antigravity.omni.core.designsystem.theme.OmniColors
import kotlinx.coroutines.delay

@Composable
fun GlassCard(
    modifier: Modifier = Modifier,
    glowColor: Color = OmniColors.GlowCyan,
    content: @Composable ColumnScope.() -> Unit
) {
    val shape = RoundedCornerShape(24.dp)
    Column(
        modifier = modifier
            .clip(shape)
            .background(OmniColors.GlassSurface)
            .border(
                width = 1.2.dp,
                brush = Brush.linearGradient(
                    listOf(glowColor.copy(alpha = 0.65f), OmniColors.GlassHairline)
                ),
                shape = shape
            )
            .padding(16.dp),
        content = content
    )
}

@Composable
fun StatusPillBadge(
    label: String,
    accent: Color,
    modifier: Modifier = Modifier
) {
    Box(
        modifier = modifier
            .clip(CircleShape)
            .background(accent.copy(alpha = 0.16f))
            .border(1.dp, accent.copy(alpha = 0.55f), CircleShape)
            .padding(horizontal = 10.dp, vertical = 4.dp)
    ) {
        Text(
            text = label,
            color = accent,
            fontSize = 11.sp,
            fontWeight = FontWeight.SemiBold
        )
    }
}

/**
 * Tactile Hold-to-Confirm Pill for TIER_2_EXTERNAL_OR_MUTATING & Gemini `safety_decision` confirmations.
 */
@Composable
fun HoldToConfirmPill(
    label: String,
    holdDurationMs: Long = 900L,
    accent: Color = OmniColors.GlowAmber,
    onConfirmed: () -> Unit,
    modifier: Modifier = Modifier
) {
    val haptics = LocalHapticFeedback.current
    var holding by remember { mutableStateOf(false) }
    var progress by remember { mutableFloatStateOf(0f) }
    val animatedProgress by animateFloatAsState(
        targetValue = progress,
        animationSpec = spring(stiffness = Spring.StiffnessMediumLow),
        label = "hold_progress"
    )

    LaunchedEffect(holding) {
        if (holding) {
            val stepMs = 30L
            var elapsed = 0L
            while (holding && elapsed < holdDurationMs) {
                delay(stepMs)
                elapsed += stepMs
                progress = (elapsed.toFloat() / holdDurationMs).coerceIn(0f, 1f)
            }
            if (holding && progress >= 1f) {
                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                onConfirmed()
            }
        } else {
            progress = 0f
        }
    }

    Column(
        modifier = modifier
            .clip(RoundedCornerShape(18.dp))
            .background(accent.copy(alpha = 0.18f))
            .border(1.dp, accent.copy(alpha = 0.7f), RoundedCornerShape(18.dp))
            .pointerInput(Unit) {
                detectTapGestures(
                    onPress = {
                        holding = true
                        tryAwaitRelease()
                        holding = false
                    }
                )
            }
            .padding(horizontal = 16.dp, vertical = 12.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Text(
            text = if (holding) "Holding to Authorize..." else label,
            color = OmniColors.TextPrimary,
            fontSize = 13.sp,
            fontWeight = FontWeight.Bold
        )
        Spacer(Modifier.height(6.dp))
        LinearProgressIndicator(
            progress = { animatedProgress },
            modifier = Modifier
                .fillMaxWidth()
                .height(4.dp)
                .clip(CircleShape),
            color = accent,
            trackColor = OmniColors.Obsidian
        )
    }
}

enum class OmniTab(val title: String) {
    ORBIT("Orbit"),
    ARTIFACTS("Artifacts"),
    LIVE("Live")
}

@Composable
fun FloatingBottomPillDock(
    selectedTab: OmniTab,
    pendingArtifactCount: Int,
    onTabSelected: (OmniTab) -> Unit,
    modifier: Modifier = Modifier
) {
    Surface(
        modifier = modifier
            .clip(CircleShape)
            .border(1.dp, OmniColors.GlassHairline, CircleShape),
        color = OmniColors.GlassElevated,
        shape = CircleShape
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            for (tab in OmniTab.entries) {
                val active = tab == selectedTab
                val bg = if (active) OmniColors.GlowCyan.copy(alpha = 0.22f) else Color.Transparent
                val fg = if (active) OmniColors.GlowCyan else OmniColors.TextSecondary
                val badge = if (tab == OmniTab.ARTIFACTS && pendingArtifactCount > 0) " ($pendingArtifactCount)" else ""
                Box(
                    modifier = Modifier
                        .clip(CircleShape)
                        .background(bg)
                        .clickable { onTabSelected(tab) }
                        .padding(horizontal = 16.dp, vertical = 10.dp)
                ) {
                    Text(
                        text = tab.title + badge,
                        color = fg,
                        fontSize = 13.sp,
                        fontWeight = if (active) FontWeight.Bold else FontWeight.Medium
                    )
                }
            }
        }
    }
}

@Composable
fun PersistentOmniCapsule(
    draft: String,
    onDraftChange: (String) -> Unit,
    liveVoiceActive: Boolean,
    onSubmitPrompt: (String) -> Unit,
    onToggleLiveVoice: () -> Unit,
    onInsertChip: (String) -> Unit,
    onCaptureScreenOrCamera: () -> Unit,
    modifier: Modifier = Modifier
) {
    GlassCard(
        modifier = modifier.fillMaxWidth(),
        glowColor = if (liveVoiceActive) OmniColors.GlowViolet else OmniColors.GlowCyan
    ) {
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            listOf("@app", "@repo", "/workflow").forEach { chip ->
                StatusPillBadge(
                    label = chip,
                    accent = OmniColors.GlowCyan,
                    modifier = Modifier.clickable { onInsertChip("$chip ") }
                )
            }
            Spacer(Modifier.weight(1f))
            StatusPillBadge(
                label = if (liveVoiceActive) "LIVE ON" else "Live Voice",
                accent = if (liveVoiceActive) OmniColors.GlowViolet else OmniColors.TextSecondary,
                modifier = Modifier.clickable { onToggleLiveVoice() }
            )
        }
        Spacer(Modifier.height(10.dp))
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            OutlinedTextField(
                value = draft,
                onValueChange = onDraftChange,
                placeholder = { Text("Command agents, fix code, or automate any app...", color = OmniColors.TextSecondary, fontSize = 13.sp) },
                modifier = Modifier.weight(1f),
                singleLine = true
            )
            Spacer(Modifier.width(8.dp))
            StatusPillBadge(
                label = "Cam",
                accent = OmniColors.GlowEmerald,
                modifier = Modifier.clickable { onCaptureScreenOrCamera() }
            )
            Spacer(Modifier.width(6.dp))
            StatusPillBadge(
                label = "Run",
                accent = OmniColors.GlowCyan,
                modifier = Modifier.clickable {
                    if (draft.isNotBlank()) {
                        onSubmitPrompt(draft.trim())
                    }
                }
            )
        }
    }
}
