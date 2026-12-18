package com.antigravity.omni.core.model

import kotlinx.serialization.Serializable

@Serializable
enum class MissionKind {
    CODING,
    DEVICE_TAKEOVER,
    HYBRID
}

@Serializable
enum class MissionStatus {
    QUEUED,
    PLANNING,
    RUNNING,
    AWAITING_APPROVAL,
    PAUSED,
    HALTED_BY_KILL_SWITCH,
    COMPLETED,
    FAILED
}

@Serializable
enum class ExecutionSurface {
    GHOST_VIRTUAL_DISPLAY,
    ACTIVE_PHYSICAL_SCREEN,
    REMOTE_CLOUD_SANDBOX,
    LOCAL_ON_DEVICE_RUNTIME
}

@Serializable
enum class ModelTier(val defaultModelId: String) {
    FAST_MOBILE_CONTROL("gemini-4-hydrogen"),
    DEEP_REASONING("gemini-4-carbon"),
    BALANCED_FRONTIER("gemini-4-neon"),
    FLASH_LITE_LOOP("gemini-3.5-flash-lite"),
    LIVE_VOICE_SCREEN("gemini-4-live"),
    ON_DEVICE_NANO("gemini-nano-4-local"),
    CUSTOM_EXTERNAL("custom")
}

@Serializable
enum class LlmProvider {
    GEMINI_INTERACTIONS,
    GEMINI_LIVE,
    MLKIT_NANO_LOCAL,
    ANTHROPIC,
    OPENAI_COMPATIBLE,
    OLLAMA_LOCAL
}

@Serializable
data class ModelEndpointConfig(
    val provider: LlmProvider = LlmProvider.GEMINI_INTERACTIONS,
    val tier: ModelTier = ModelTier.FAST_MOBILE_CONTROL,
    val modelId: String = tier.defaultModelId,
    val baseUrl: String = "https://generativelanguage.googleapis.com",
    val secretKeyAlias: String = "gemini_api_key",
    val temperature: Float = 0.2f,
    val maxSteps: Int = 40
)

@Serializable
data class Mission(
    val id: String,
    val title: String,
    val prompt: String,
    val kind: MissionKind,
    val status: MissionStatus = MissionStatus.QUEUED,
    val surface: ExecutionSurface = ExecutionSurface.GHOST_VIRTUAL_DISPLAY,
    val displaySessionId: String? = null,
    val repoPath: String? = null,
    val targetPackage: String? = null,
    val currentIntent: String = "Initializing mission...",
    val progressFraction: Float = 0f,
    val stepCount: Int = 0,
    val maxSteps: Int = 40,
    val modelConfig: ModelEndpointConfig = ModelEndpointConfig(),
    val createdAtMs: Long,
    val updatedAtMs: Long,
    val lastError: String? = null
)

@Serializable
enum class TurnRole {
    USER,
    AGENT,
    TOOL_RESULT,
    SYSTEM,
    SAFETY_GATE
}

@Serializable
data class AgentTurn(
    val id: String,
    val missionId: String,
    val sequence: Int,
    val role: TurnRole,
    val content: String,
    val intent: String? = null,
    val toolName: String? = null,
    val toolArgumentsJson: String? = null,
    val toolResultJson: String? = null,
    val safetyDecision: SafetyDecision? = null,
    val safetyAcknowledged: Boolean = false,
    val a2uiSurface: A2UISurface? = null,
    val createdAtMs: Long
)
