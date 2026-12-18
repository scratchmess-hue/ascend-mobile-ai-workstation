package com.antigravity.omni.feature.platform.widget

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider

data class OmniWidgetSnapshot(
    val runningAgents: Int = 0,
    val pendingArtifacts: Int = 0,
    val activeIntent: String = "All agents standing by",
    val ghostDisplayActive: Boolean = false
)

object OmniWidgetStateHolder {
    @Volatile
    var snapshot: OmniWidgetSnapshot = OmniWidgetSnapshot()
}

/**
 * Jetpack Glance 2x2 Compact Home Screen Widget showing live agent count & active status glow.
 */
class OmniCompactWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val snap = OmniWidgetStateHolder.snapshot
        provideContent { CompactWidgetContent(snap) }
    }
}

@Composable
private fun CompactWidgetContent(snap: OmniWidgetSnapshot) {
    Column(
        modifier = GlanceModifier
            .fillMaxSize()
            .background(Color(0xFF0B0D12))
            .padding(14.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(
            text = "OMNI ORBIT",
            style = TextStyle(color = ColorProvider(Color(0xFF00E5FF)), fontSize = 11.sp, fontWeight = FontWeight.Bold)
        )
        Spacer(GlanceModifier.height(6.dp))
        Text(
            text = "${snap.runningAgents} Active",
            style = TextStyle(color = ColorProvider(Color(0xFFF3F6FC)), fontSize = 20.sp, fontWeight = FontWeight.Bold)
        )
        Text(
            text = "${snap.pendingArtifacts} Pending Review",
            style = TextStyle(color = ColorProvider(Color(0xFFFFB300)), fontSize = 12.sp)
        )
    }
}

/**
 * Jetpack Glance 4x2 Expanded Mission Control Home Screen Widget with live intent ticker & Ghost status.
 */
class OmniMissionControlWidget : GlanceAppWidget() {
    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val snap = OmniWidgetStateHolder.snapshot
        provideContent { ExpandedWidgetContent(snap) }
    }
}

@Composable
private fun ExpandedWidgetContent(snap: OmniWidgetSnapshot) {
    Column(
        modifier = GlanceModifier
            .fillMaxSize()
            .background(Color(0xFF0B0D12))
            .padding(16.dp)
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = "ANTIGRAVITY OMNI",
                style = TextStyle(color = ColorProvider(Color(0xFF00E5FF)), fontSize = 12.sp, fontWeight = FontWeight.Bold)
            )
            Spacer(GlanceModifier.padding(horizontal = 8.dp))
            Text(
                text = if (snap.ghostDisplayActive) "GHOST DISPLAY LIVE" else "STANDBY",
                style = TextStyle(color = ColorProvider(Color(0xFFA855F7)), fontSize = 11.sp, fontWeight = FontWeight.Bold)
            )
        }
        Spacer(GlanceModifier.height(8.dp))
        Text(
            text = snap.activeIntent,
            style = TextStyle(color = ColorProvider(Color(0xFFF3F6FC)), fontSize = 14.sp)
        )
        Spacer(GlanceModifier.height(8.dp))
        Text(
            text = "Running: ${snap.runningAgents}  •  Pending Artifacts: ${snap.pendingArtifacts}",
            style = TextStyle(color = ColorProvider(Color(0xFFA0AEC0)), fontSize = 12.sp)
        )
    }
}

class OmniCompactWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = OmniCompactWidget()
}

class OmniMissionControlWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = OmniMissionControlWidget()
}
