package com.antigravity.omni.core.designsystem.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import com.antigravity.omni.core.model.A2UIAccent
import com.antigravity.omni.core.model.ExecutionSurface
import com.antigravity.omni.core.model.MissionStatus

/**
 * Weightless Tactile Design Tokens:
 * OLED Obsidian canvas (#0B0D12), detached translucent glass surfaces,
 * zero harsh borders, and ambient status glows.
 */
object OmniColors {
    val Obsidian = Color(0xFF0B0D12)
    val GlassSurface = Color(0xCC141824)
    val GlassElevated = Color(0xE61C2233)
    val GlassHairline = Color(0x28FFFFFF)
    val TextPrimary = Color(0xFFF3F6FC)
    val TextSecondary = Color(0xFFA0AEC0)

    // Ambient Status Glows
    val GlowCyan = Color(0xFF00E5FF)     // Running
    val GlowAmber = Color(0xFFFFB300)    // Awaiting Approval
    val GlowEmerald = Color(0xFF00E676)  // Verified / Completed
    val GlowViolet = Color(0xFFA855F7)   // Ghost Virtual Display active
    val GlowCoral = Color(0xFFFF5252)    // Halted / Error
}

fun statusGlowColor(status: MissionStatus, surface: ExecutionSurface): Color = when (status) {
    MissionStatus.AWAITING_APPROVAL -> OmniColors.GlowAmber
    MissionStatus.COMPLETED -> OmniColors.GlowEmerald
    MissionStatus.HALTED_BY_KILL_SWITCH, MissionStatus.FAILED -> OmniColors.GlowCoral
    MissionStatus.RUNNING, MissionStatus.PLANNING ->
        if (surface == ExecutionSurface.GHOST_VIRTUAL_DISPLAY) OmniColors.GlowViolet else OmniColors.GlowCyan
    MissionStatus.QUEUED, MissionStatus.PAUSED -> OmniColors.TextSecondary
}

fun accentColor(accent: A2UIAccent): Color = when (accent) {
    A2UIAccent.CYAN -> OmniColors.GlowCyan
    A2UIAccent.AMBER -> OmniColors.GlowAmber
    A2UIAccent.EMERALD -> OmniColors.GlowEmerald
    A2UIAccent.VIOLET -> OmniColors.GlowViolet
    A2UIAccent.CORAL -> OmniColors.GlowCoral
}

private val OmniDarkColorScheme = darkColorScheme(
    primary = OmniColors.GlowCyan,
    secondary = OmniColors.GlowViolet,
    tertiary = OmniColors.GlowEmerald,
    background = OmniColors.Obsidian,
    surface = OmniColors.GlassSurface,
    surfaceVariant = OmniColors.GlassElevated,
    error = OmniColors.GlowCoral,
    onPrimary = OmniColors.Obsidian,
    onBackground = OmniColors.TextPrimary,
    onSurface = OmniColors.TextPrimary,
    onSurfaceVariant = OmniColors.TextSecondary
)

@Composable
fun AntigravityOmniTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = OmniDarkColorScheme,
        content = content
    )
}
