package com.antigravity.omni.core.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.math.roundToInt

@Serializable
enum class ComputerUseEnvironment {
    @SerialName("mobile")
    MOBILE,
    @SerialName("browser")
    BROWSER,
    @SerialName("desktop")
    DESKTOP
}

@Serializable
data class ComputerUseToolConfig(
    val type: String = "computer_use",
    val environment: ComputerUseEnvironment = ComputerUseEnvironment.MOBILE,
    @SerialName("enable_prompt_injection_detection")
    val enablePromptInjectionDetection: Boolean = true,
    @SerialName("excluded_predefined_functions")
    val excludedPredefinedFunctions: List<String> = emptyList()
)

@Serializable
enum class SafetyDecisionType {
    @SerialName("allowed")
    ALLOWED,
    @SerialName("require_confirmation")
    REQUIRE_CONFIRMATION,
    @SerialName("requires_confirmation")
    REQUIRES_CONFIRMATION,
    @SerialName("block")
    BLOCK;

    fun requiresUserGate(): Boolean =
        this == REQUIRE_CONFIRMATION || this == REQUIRES_CONFIRMATION

    fun isHardBlocked(): Boolean = this == BLOCK
}

@Serializable
data class SafetyDecision(
    val decision: SafetyDecisionType,
    val explanation: String = ""
)

@Serializable
data class MobileActionArguments(
    val intent: String = "",
    val x: Int? = null,
    val y: Int? = null,
    @SerialName("start_x")
    val startX: Int? = null,
    @SerialName("start_y")
    val startY: Int? = null,
    @SerialName("end_x")
    val endX: Int? = null,
    @SerialName("end_y")
    val endY: Int? = null,
    @SerialName("app_name")
    val appName: String? = null,
    val text: String? = null,
    @SerialName("press_enter")
    val pressEnter: Boolean = false,
    val seconds: Int? = null,
    val key: String? = null,
    @SerialName("element_id")
    val elementId: Int? = null,
    @SerialName("safety_decision")
    val safetyDecision: SafetyDecision? = null
)

@Serializable
data class MobileActionCall(
    val id: String,
    val name: String,
    val arguments: MobileActionArguments
)

@Serializable
data class MobileActionResult(
    @SerialName("call_id")
    val callId: String,
    val status: String,
    @SerialName("safety_acknowledgement")
    val safetyAcknowledgement: Boolean = false,
    @SerialName("screenshot_base64")
    val screenshotBase64: String? = null,
    @SerialName("semantic_tree")
    val semanticTree: String? = null,
    val message: String? = null
)

@Serializable
data class PixelPoint(
    val x: Int,
    val y: Int
)

/**
 * Denormalizes Gemini Computer Use 0..1000 grid coordinates into exact physical or
 * virtual display pixel coordinates, clamping strictly within valid display bounds.
 */
object CoordinateDenormalizer {
    const val GRID_MAX: Int = 1000

    fun denormalizeX(normalizedX: Int, displayWidthPx: Int): Int {
        require(displayWidthPx > 0) { "displayWidthPx must be > 0, got $displayWidthPx" }
        val clamped = normalizedX.coerceIn(0, GRID_MAX)
        val scaled = ((clamped.toDouble() / GRID_MAX.toDouble()) * displayWidthPx).roundToInt()
        return scaled.coerceIn(0, displayWidthPx - 1)
    }

    fun denormalizeY(normalizedY: Int, displayHeightPx: Int): Int {
        require(displayHeightPx > 0) { "displayHeightPx must be > 0, got $displayHeightPx" }
        val clamped = normalizedY.coerceIn(0, GRID_MAX)
        val scaled = ((clamped.toDouble() / GRID_MAX.toDouble()) * displayHeightPx).roundToInt()
        return scaled.coerceIn(0, displayHeightPx - 1)
    }

    fun denormalize(
        normalizedX: Int,
        normalizedY: Int,
        displayWidthPx: Int,
        displayHeightPx: Int
    ): PixelPoint = PixelPoint(
        x = denormalizeX(normalizedX, displayWidthPx),
        y = denormalizeY(normalizedY, displayHeightPx)
    )

    fun normalize(
        pixelX: Int,
        pixelY: Int,
        displayWidthPx: Int,
        displayHeightPx: Int
    ): PixelPoint {
        require(displayWidthPx > 0 && displayHeightPx > 0) {
            "Display dimensions must be positive"
        }
        val nx = ((pixelX.coerceIn(0, displayWidthPx - 1).toDouble() / displayWidthPx) * GRID_MAX)
            .roundToInt()
            .coerceIn(0, GRID_MAX)
        val ny = ((pixelY.coerceIn(0, displayHeightPx - 1).toDouble() / displayHeightPx) * GRID_MAX)
            .roundToInt()
            .coerceIn(0, GRID_MAX)
        return PixelPoint(nx, ny)
    }
}
