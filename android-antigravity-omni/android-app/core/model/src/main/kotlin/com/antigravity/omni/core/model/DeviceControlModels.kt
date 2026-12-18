package com.antigravity.omni.core.model

import kotlinx.serialization.Serializable

@Serializable
enum class ActuatorBackend {
    SHIZUKU_VIRTUAL_DISPLAY,
    SHIZUKU_PHYSICAL_DISPLAY,
    ACCESSIBILITY_STOCK_OS,
    UNAVAILABLE
}

@Serializable
data class VirtualDisplayConfig(
    val name: String = "AntigravityGhostDisplay",
    val widthPx: Int = 1080,
    val heightPx: Int = 2400,
    val densityDpi: Int = 420
)

@Serializable
data class VirtualDisplaySession(
    val sessionId: String,
    val displayId: Int,
    val missionId: String,
    val config: VirtualDisplayConfig,
    val activePackage: String? = null,
    val createdAtMs: Long,
    val isActive: Boolean = true
)

@Serializable
data class UiBounds(
    val left: Int,
    val top: Int,
    val right: Int,
    val bottom: Int
) {
    val width: Int get() = (right - left).coerceAtLeast(0)
    val height: Int get() = (bottom - top).coerceAtLeast(0)
    val centerX: Int get() = left + width / 2
    val centerY: Int get() = top + height / 2
}

@Serializable
data class SemanticNode(
    val elementId: Int,
    val className: String,
    val packageName: String = "",
    val resourceId: String? = null,
    val text: String? = null,
    val contentDescription: String? = null,
    val bounds: UiBounds,
    val clickable: Boolean = false,
    val longClickable: Boolean = false,
    val scrollable: Boolean = false,
    val editable: Boolean = false,
    val checkable: Boolean = false,
    val checked: Boolean = false,
    val focused: Boolean = false,
    val enabled: Boolean = true,
    val passwordField: Boolean = false
)

@Serializable
data class SemanticUiTree(
    val displayId: Int,
    val packageName: String,
    val windowTitle: String? = null,
    val isSecureWindow: Boolean = false,
    val screenWidthPx: Int,
    val screenHeightPx: Int,
    val capturedAtMs: Long,
    val nodes: List<SemanticNode>
)

@Serializable
data class ScreenFrame(
    val displayId: Int,
    val widthPx: Int,
    val heightPx: Int,
    val mimeType: String = "image/jpeg",
    val jpegBase64: String,
    val redactedSensitiveRegions: Int = 0,
    val capturedAtMs: Long
)

@Serializable
data class DeviceNotification(
    val key: String,
    val packageName: String,
    val appLabel: String,
    val title: String,
    val text: String,
    val postedAtMs: Long,
    val canInlineReply: Boolean,
    val replyActionLabel: String? = null,
    val category: String? = null
)

@Serializable
data class InstalledAppInfo(
    val packageName: String,
    val label: String,
    val versionName: String? = null,
    val isSystemApp: Boolean = false
)

@Serializable
data class DeviceToolCall(
    val callId: String,
    val toolName: String,
    val arguments: Map<String, String> = emptyMap(),
    val displayId: Int? = null,
    val intent: String = ""
)

@Serializable
data class DeviceToolResult(
    val callId: String,
    val toolName: String,
    val success: Boolean,
    val output: String,
    val error: String? = null,
    val frame: ScreenFrame? = null,
    val tree: SemanticUiTree? = null
)
