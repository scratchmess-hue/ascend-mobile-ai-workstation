package com.antigravity.omni.core.model

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

@Serializable
data class SandboxEnvelope(
    val protocolVersion: String = "1.0",
    val id: String,
    val correlationId: String? = null,
    val timestampMs: Long,
    val kind: String,
    val payload: JsonObject = JsonObject(emptyMap())
)

@Serializable
data class McpJsonRpcRequest(
    val jsonrpc: String = "2.0",
    val id: String? = null,
    val method: String,
    val params: JsonObject? = null
)

@Serializable
data class McpJsonRpcError(
    val code: Int,
    val message: String,
    val data: JsonElement? = null
)

@Serializable
data class McpJsonRpcResponse(
    val jsonrpc: String = "2.0",
    val id: String? = null,
    val result: JsonElement? = null,
    val error: McpJsonRpcError? = null
)

@Serializable
data class McpToolDescriptor(
    val name: String,
    val description: String,
    val riskTier: ActionRiskTier,
    val inputSchema: JsonObject
)

@Serializable
enum class A2UIAccent {
    CYAN,
    AMBER,
    EMERALD,
    VIOLET,
    CORAL
}

@Serializable
enum class A2UIComponentType {
    COLUMN,
    ROW,
    GLASS_CARD,
    TEXT,
    BADGE,
    ACTION_PREVIEW,
    HOLD_TO_CONFIRM,
    BIOMETRIC_GATE,
    CHIP_PICKER,
    TEXT_INPUT,
    TOGGLE,
    DIFF_SUMMARY,
    PROGRESS_RING,
    BUTTON
}

@Serializable
data class A2UIComponent(
    val id: String,
    val type: A2UIComponentType,
    val label: String? = null,
    val value: String? = null,
    val actionId: String? = null,
    val riskTier: ActionRiskTier? = null,
    val options: List<String> = emptyList(),
    val children: List<A2UIComponent> = emptyList()
)

@Serializable
data class A2UISurface(
    val surfaceId: String,
    val version: Int = 1,
    val title: String? = null,
    val accent: A2UIAccent = A2UIAccent.CYAN,
    val root: A2UIComponent
)
