package com.antigravity.omni.core.designsystem.a2ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.antigravity.omni.core.designsystem.components.GlassCard
import com.antigravity.omni.core.designsystem.components.HoldToConfirmPill
import com.antigravity.omni.core.designsystem.components.StatusPillBadge
import com.antigravity.omni.core.designsystem.theme.OmniColors
import com.antigravity.omni.core.designsystem.theme.accentColor
import com.antigravity.omni.core.model.A2UIComponent
import com.antigravity.omni.core.model.A2UIComponentType
import com.antigravity.omni.core.model.A2UISurface

/**
 * Dynamic Agent-to-UI (A2UI for Jetpack Compose) renderer turning structured agent surface JSON
 * into native Material 3 Expressive components (approval forms, pickers, biometric gates, diffs).
 */
@Composable
fun A2UISurfaceRenderer(
    surface: A2UISurface,
    onAction: (actionId: String, payload: String?) -> Unit,
    modifier: Modifier = Modifier
) {
    val accent = accentColor(surface.accent)
    GlassCard(modifier = modifier.fillMaxWidth(), glowColor = accent) {
        if (!surface.title.isNullOrBlank()) {
            Text(
                text = surface.title.orEmpty(),
                color = OmniColors.TextPrimary,
                fontSize = 15.sp,
                fontWeight = FontWeight.Bold
            )
            Spacer(Modifier.height(8.dp))
        }
        A2UINodeRenderer(
            node = surface.root,
            accentColor = accent,
            onAction = onAction
        )
    }
}

@Composable
private fun A2UINodeRenderer(
    node: A2UIComponent,
    accentColor: androidx.compose.ui.graphics.Color,
    onAction: (String, String?) -> Unit
) {
    when (node.type) {
        A2UIComponentType.COLUMN -> {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                node.children.forEach { child -> A2UINodeRenderer(child, accentColor, onAction) }
            }
        }

        A2UIComponentType.ROW -> {
            Row(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                node.children.forEach { child -> A2UINodeRenderer(child, accentColor, onAction) }
            }
        }

        A2UIComponentType.GLASS_CARD -> {
            GlassCard(glowColor = accentColor) {
                node.children.forEach { child -> A2UINodeRenderer(child, accentColor, onAction) }
            }
        }

        A2UIComponentType.TEXT -> {
            Text(
                text = node.value ?: node.label.orEmpty(),
                color = OmniColors.TextPrimary,
                fontSize = 13.sp
            )
        }

        A2UIComponentType.BADGE -> {
            StatusPillBadge(label = node.label ?: node.value.orEmpty(), accent = accentColor)
        }

        A2UIComponentType.ACTION_PREVIEW -> {
            Column(modifier = Modifier.padding(vertical = 4.dp)) {
                Text(node.label ?: "Proposed Action", color = OmniColors.TextSecondary, fontSize = 11.sp)
                Text(node.value.orEmpty(), color = OmniColors.TextPrimary, fontSize = 13.sp, fontWeight = FontWeight.Medium)
            }
        }

        A2UIComponentType.HOLD_TO_CONFIRM -> {
            HoldToConfirmPill(
                label = node.label ?: "Hold to Confirm",
                accent = OmniColors.GlowAmber,
                onConfirmed = { onAction(node.actionId ?: node.id, "confirmed") },
                modifier = Modifier.fillMaxWidth()
            )
        }

        A2UIComponentType.BIOMETRIC_GATE -> {
            Button(
                onClick = { onAction(node.actionId ?: node.id, "biometric_requested") },
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(node.label ?: "Unlock with Biometrics")
            }
        }

        A2UIComponentType.CHIP_PICKER -> {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                node.options.forEach { opt ->
                    StatusPillBadge(
                        label = opt,
                        accent = accentColor,
                        modifier = Modifier.clickable { onAction(node.actionId ?: node.id, opt) }
                    )
                }
            }
        }

        A2UIComponentType.TEXT_INPUT -> {
            var input by remember(node.id) { mutableStateOf(node.value.orEmpty()) }
            OutlinedTextField(
                value = input,
                onValueChange = {
                    input = it
                    onAction(node.actionId ?: node.id, it)
                },
                label = { Text(node.label ?: "Input") },
                modifier = Modifier.fillMaxWidth(),
                singleLine = true
            )
        }

        A2UIComponentType.TOGGLE -> {
            var checked by remember(node.id) { mutableStateOf(node.value.equals("true", ignoreCase = true)) }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(node.label.orEmpty(), color = OmniColors.TextPrimary, fontSize = 13.sp)
                Switch(
                    checked = checked,
                    onCheckedChange = {
                        checked = it
                        onAction(node.actionId ?: node.id, it.toString())
                    }
                )
            }
        }

        A2UIComponentType.DIFF_SUMMARY -> {
            Text(node.value ?: node.label.orEmpty(), color = OmniColors.GlowEmerald, fontSize = 12.sp)
        }

        A2UIComponentType.PROGRESS_RING -> {
            val pct = node.value?.toFloatOrNull()?.coerceIn(0f, 1f) ?: 0.5f
            LinearProgressIndicator(progress = { pct }, modifier = Modifier.fillMaxWidth(), color = accentColor)
        }

        A2UIComponentType.BUTTON -> {
            Button(onClick = { onAction(node.actionId ?: node.id, node.value) }) {
                Text(node.label ?: "Execute")
            }
        }
    }
}
