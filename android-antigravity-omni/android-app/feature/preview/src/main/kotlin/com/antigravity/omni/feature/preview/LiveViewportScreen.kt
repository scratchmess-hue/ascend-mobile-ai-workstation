package com.antigravity.omni.feature.preview

import android.graphics.BitmapFactory
import android.util.Base64
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.antigravity.omni.core.designsystem.components.GlassCard
import com.antigravity.omni.core.designsystem.components.StatusPillBadge
import com.antigravity.omni.core.designsystem.theme.OmniColors
import com.antigravity.omni.core.model.PixelPoint
import com.antigravity.omni.core.model.ScreenFrame

/**
 * Live (Ghost Viewport & Pulse):
 * - Live watch-window into active Ghost Virtual Display or Playwright Browser Subagent
 * - Tap/cursor overlay markers + Tap-to-Take-Control toggle
 * - Freehand Drawing Annotation Canvas to circle bugs for Gemini Live/Computer Use
 * - Swipe-up Pulse Terminal / Logcat Drawer
 * - Focus Lens tap-to-refactor code snippet viewer
 */
@Composable
fun LiveViewportScreen(
    activeFrame: ScreenFrame?,
    lastTapMarker: PixelPoint?,
    liveIntent: String,
    pulseTerminalLines: List<String>,
    focusLensFileName: String,
    focusLensCodeLines: List<String>,
    onManualTapViewport: (normX: Int, normY: Int) -> Unit,
    onFocusLensLineRefactor: (lineNumber: Int, lineText: String) -> Unit,
    modifier: Modifier = Modifier
) {
    var takeControlEnabled by remember { mutableStateOf(false) }
    var annotationMode by remember { mutableStateOf(false) }
    var showPulseDrawer by remember { mutableStateOf(false) }
    val annotationStrokes = remember { mutableStateListOf<List<Offset>>() }
    var activeStroke by remember { mutableStateOf<List<Offset>>(emptyList()) }

    val decodedBitmap = remember(activeFrame?.capturedAtMs) {
        activeFrame?.jpegBase64?.let { b64 ->
            runCatching {
                val bytes = Base64.decode(b64, Base64.DEFAULT)
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
            }.getOrNull()
        }
    }

    Column(
        modifier = modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(top = 12.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column {
                Text("Ghost Viewport & Pulse", color = OmniColors.TextPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
                Text(liveIntent, color = OmniColors.GlowViolet, fontSize = 12.sp)
            }
            StatusPillBadge(
                label = if (takeControlEnabled) "Manual Control" else "Watching Agent",
                accent = if (takeControlEnabled) OmniColors.GlowAmber else OmniColors.GlowViolet,
                modifier = Modifier.clickable { takeControlEnabled = !takeControlEnabled }
            )
        }

        // Ghost Virtual Display / Browser Subagent Live Surface
        GlassCard(glowColor = OmniColors.GlowViolet, modifier = Modifier.fillMaxWidth()) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .aspectRatio(9f / 16f)
                    .clip(RoundedCornerShape(16.dp))
                    .background(OmniColors.Obsidian)
                    .pointerInput(takeControlEnabled, annotationMode) {
                        if (annotationMode) {
                            detectDragGestures(
                                onDragStart = { start -> activeStroke = listOf(start) },
                                onDrag = { change, _ -> activeStroke = activeStroke + change.position },
                                onDragEnd = {
                                    if (activeStroke.size > 1) annotationStrokes.add(activeStroke)
                                    activeStroke = emptyList()
                                }
                            )
                        } else if (takeControlEnabled) {
                            detectTapGestures { pos ->
                                val nx = ((pos.x / size.width.coerceAtLeast(1)) * 1000f).toInt().coerceIn(0, 1000)
                                val ny = ((pos.y / size.height.coerceAtLeast(1)) * 1000f).toInt().coerceIn(0, 1000)
                                onManualTapViewport(nx, ny)
                            }
                        }
                    },
                contentAlignment = Alignment.Center
            ) {
                if (decodedBitmap != null) {
                    Image(
                        bitmap = decodedBitmap,
                        contentDescription = "Live Virtual Display Frame",
                        modifier = Modifier.fillMaxSize(),
                        contentScale = ContentScale.Fit
                    )
                } else {
                    Text(
                        text = "Ghost Virtual Display Standby\nLaunch a Device Mission or Browser Subagent to stream live frames",
                        color = OmniColors.TextSecondary,
                        fontSize = 13.sp
                    )
                }

                // Tap/Cursor overlay + Freehand Bug Annotation strokes
                Canvas(modifier = Modifier.fillMaxSize()) {
                    if (lastTapMarker != null && activeFrame != null && activeFrame.widthPx > 0 && activeFrame.heightPx > 0) {
                        val cx = (lastTapMarker.x.toFloat() / activeFrame.widthPx) * size.width
                        val cy = (lastTapMarker.y.toFloat() / activeFrame.heightPx) * size.height
                        drawCircle(
                            color = OmniColors.GlowCyan.copy(alpha = 0.35f),
                            radius = 34f,
                            center = Offset(cx, cy)
                        )
                        drawCircle(
                            color = OmniColors.GlowCyan,
                            radius = 12f,
                            center = Offset(cx, cy),
                            style = Stroke(width = 3f)
                        )
                    }

                    val allStrokes = annotationStrokes + listOfNotNull(activeStroke.takeIf { it.size > 1 })
                    for (stroke in allStrokes) {
                        val path = Path().apply {
                            moveTo(stroke.first().x, stroke.first().y)
                            stroke.drop(1).forEach { pt -> lineTo(pt.x, pt.y) }
                        }
                        drawPath(path, color = OmniColors.GlowAmber, style = Stroke(width = 6f))
                    }
                }
            }

            Spacer(Modifier.height(10.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                StatusPillBadge(
                    label = if (annotationMode) "Annotating ON" else "Annotate Screen",
                    accent = if (annotationMode) OmniColors.GlowAmber else OmniColors.GlowCyan,
                    modifier = Modifier.clickable { annotationMode = !annotationMode }
                )
                if (annotationStrokes.isNotEmpty()) {
                    StatusPillBadge(
                        label = "Clear Ink",
                        accent = OmniColors.GlowCoral,
                        modifier = Modifier.clickable { annotationStrokes.clear() }
                    )
                }
                StatusPillBadge(
                    label = if (showPulseDrawer) "Hide Pulse Logcat" else "Open Pulse Drawer",
                    accent = OmniColors.GlowEmerald,
                    modifier = Modifier.clickable { showPulseDrawer = !showPulseDrawer }
                )
            }
        }

        // Swipe-up Pulse Terminal & Logcat Drawer
        if (showPulseDrawer) {
            GlassCard(glowColor = OmniColors.GlowEmerald, modifier = Modifier.fillMaxWidth()) {
                Text("Pulse Terminal & Logcat", color = OmniColors.GlowEmerald, fontSize = 14.sp, fontWeight = FontWeight.Bold)
                Spacer(Modifier.height(6.dp))
                pulseTerminalLines.takeLast(14).forEach { line ->
                    Text(line, color = OmniColors.TextPrimary, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                }
            }
        }

        // Focus Lens: Tap-to-Refactor Code Viewer
        if (focusLensCodeLines.isNotEmpty()) {
            GlassCard(glowColor = OmniColors.GlowCyan, modifier = Modifier.fillMaxWidth()) {
                Text("Focus Lens • $focusLensFileName (Tap line to refactor)", color = OmniColors.GlowCyan, fontSize = 13.sp, fontWeight = FontWeight.Bold)
                Spacer(Modifier.height(6.dp))
                focusLensCodeLines.forEachIndexed { idx, line ->
                    Text(
                        text = "${idx + 1} | $line",
                        color = OmniColors.TextPrimary,
                        fontSize = 11.sp,
                        fontFamily = FontFamily.Monospace,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { onFocusLensLineRefactor(idx + 1, line) }
                            .padding(vertical = 2.dp)
                    )
                }
            }
        }

        Spacer(Modifier.height(120.dp))
    }
}
