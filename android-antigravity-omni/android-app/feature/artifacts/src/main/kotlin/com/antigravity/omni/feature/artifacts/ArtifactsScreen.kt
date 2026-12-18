package com.antigravity.omni.feature.artifacts

import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.antigravity.omni.core.designsystem.components.GlassCard
import com.antigravity.omni.core.designsystem.components.StatusPillBadge
import com.antigravity.omni.core.designsystem.theme.OmniColors
import com.antigravity.omni.core.model.ArtifactRecord
import com.antigravity.omni.core.model.ArtifactStatus
import com.antigravity.omni.core.model.ArtifactType
import com.antigravity.omni.core.model.CodeDiff
import com.antigravity.omni.core.model.DeviceActionTrace
import com.antigravity.omni.core.model.DiffLineKind
import com.antigravity.omni.core.model.HunkDecision
import kotlinx.serialization.json.Json
import kotlin.math.roundToInt

private val artifactJson = Json { ignoreUnknownKeys = true }

/**
 * Artifacts Review Inbox:
 * Swipe right = Approve, Swipe left = Request Revision with inline comment.
 * Renders typed Plans, CodeDiffs (with per-hunk Accept/Reject), DeviceActionTraces (step replay),
 * CommandLogs, and Walkthroughs.
 */
@Composable
fun ArtifactsScreen(
    artifacts: List<ArtifactRecord>,
    onApprove: (artifactId: String) -> Unit,
    onRequestRevision: (artifactId: String, feedback: String) -> Unit,
    onHunkDecision: (artifactId: String, filePath: String, hunkId: String, decision: HunkDecision) -> Unit,
    modifier: Modifier = Modifier
) {
    LazyColumn(
        modifier = modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        item {
            Column(modifier = Modifier.padding(top = 12.dp)) {
                Text("Artifact Review Inbox", color = OmniColors.TextPrimary, fontSize = 22.sp, fontWeight = FontWeight.Bold)
                Text("Swipe right to approve • Swipe left to request revision", color = OmniColors.TextSecondary, fontSize = 12.sp)
            }
        }

        items(artifacts, key = { it.id }) { artifact ->
            var dragOffsetX by remember(artifact.id) { mutableFloatStateOf(0f) }
            var commentDraft by remember(artifact.id) { mutableStateOf("") }

            val glow = when (artifact.status) {
                ArtifactStatus.APPROVED -> OmniColors.GlowEmerald
                ArtifactStatus.REVISION_REQUESTED, ArtifactStatus.REJECTED -> OmniColors.GlowCoral
                else -> OmniColors.GlowAmber
            }

            GlassCard(
                glowColor = glow,
                modifier = Modifier
                    .fillMaxWidth()
                    .offset { IntOffset(dragOffsetX.roundToInt(), 0) }
                    .pointerInput(artifact.id) {
                        detectHorizontalDragGestures(
                            onDragEnd = {
                                when {
                                    dragOffsetX > 180f -> onApprove(artifact.id)
                                    dragOffsetX < -180f -> onRequestRevision(
                                        artifact.id,
                                        commentDraft.ifBlank { "Please revise and re-verify." }
                                    )
                                }
                                dragOffsetX = 0f
                            },
                            onHorizontalDrag = { _, dragAmount ->
                                dragOffsetX = (dragOffsetX + dragAmount).coerceIn(-260f, 260f)
                            }
                        )
                    }
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    StatusPillBadge(label = artifact.type.name, accent = OmniColors.GlowCyan)
                    StatusPillBadge(label = "v${artifact.version} • ${artifact.status.name}", accent = glow)
                }
                Spacer(Modifier.height(8.dp))
                Text(artifact.title, color = OmniColors.TextPrimary, fontSize = 15.sp, fontWeight = FontWeight.Bold)
                Text(artifact.summary, color = OmniColors.TextSecondary, fontSize = 12.sp)
                Spacer(Modifier.height(8.dp))

                when (artifact.type) {
                    ArtifactType.CODE_DIFF -> {
                        val diff = runCatching { artifactJson.decodeFromString<CodeDiff>(artifact.payloadJson) }.getOrNull()
                        diff?.files?.forEach { file ->
                            Text(file.filePath, color = OmniColors.GlowCyan, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                            file.hunks.forEach { hunk ->
                                Text(hunk.header, color = OmniColors.TextSecondary, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                                hunk.lines.take(8).forEach { dl ->
                                    val c = when (dl.kind) {
                                        DiffLineKind.ADDED -> OmniColors.GlowEmerald
                                        DiffLineKind.REMOVED -> OmniColors.GlowCoral
                                        DiffLineKind.CONTEXT -> OmniColors.TextSecondary
                                    }
                                    val prefix = when (dl.kind) {
                                        DiffLineKind.ADDED -> "+"
                                        DiffLineKind.REMOVED -> "-"
                                        DiffLineKind.CONTEXT -> " "
                                    }
                                    Text("$prefix ${dl.text}", color = c, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                                }
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    StatusPillBadge(
                                        label = "Accept Hunk",
                                        accent = OmniColors.GlowEmerald,
                                        modifier = Modifier.clickable {
                                            onHunkDecision(artifact.id, file.filePath, hunk.id, HunkDecision.ACCEPTED)
                                        }
                                    )
                                    StatusPillBadge(
                                        label = "Reject Hunk",
                                        accent = OmniColors.GlowCoral,
                                        modifier = Modifier.clickable {
                                            onHunkDecision(artifact.id, file.filePath, hunk.id, HunkDecision.REJECTED)
                                        }
                                    )
                                }
                            }
                        }
                    }

                    ArtifactType.DEVICE_ACTION_TRACE -> {
                        val trace = runCatching { artifactJson.decodeFromString<DeviceActionTrace>(artifact.payloadJson) }.getOrNull()
                        trace?.steps?.take(6)?.forEach { step ->
                            val marker = if (step.pixelX != null && step.pixelY != null) " @(${step.pixelX},${step.pixelY})" else ""
                            Text(
                                text = "#${step.stepIndex} [${step.actionName}]$marker — ${step.intent}",
                                color = if (step.succeeded) OmniColors.TextPrimary else OmniColors.GlowCoral,
                                fontSize = 12.sp
                            )
                        }
                    }

                    else -> {
                        Text(artifact.payloadJson.take(260), color = OmniColors.TextSecondary, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                    }
                }

                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = commentDraft,
                    onValueChange = { commentDraft = it },
                    placeholder = { Text("Inline revision note or voice transcript...", fontSize = 12.sp) },
                    modifier = Modifier.fillMaxWidth(),
                    singleLine = true
                )
                Spacer(Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    StatusPillBadge(
                        label = "Approve",
                        accent = OmniColors.GlowEmerald,
                        modifier = Modifier.clickable { onApprove(artifact.id) }
                    )
                    StatusPillBadge(
                        label = "Revise",
                        accent = OmniColors.GlowAmber,
                        modifier = Modifier.clickable {
                            onRequestRevision(artifact.id, commentDraft.ifBlank { "Needs revision" })
                            commentDraft = ""
                        }
                    )
                }
            }
        }

        item { Spacer(Modifier.height(120.dp)) }
    }
}
