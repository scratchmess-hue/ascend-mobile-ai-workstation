package com.antigravity.omni.core.model

import kotlinx.serialization.Serializable

@Serializable
enum class ActionRiskTier(val level: Int) {
    TIER_0_OBSERVE(0),
    TIER_1_LOW_RISK(1),
    TIER_2_EXTERNAL_OR_MUTATING(2),
    TIER_3_CRITICAL(3)
}

@Serializable
enum class GateRequirement {
    AUTO_ALLOW,
    HOLD_TO_CONFIRM_OR_NOTIFICATION,
    BIOMETRIC_PROMPT_REQUIRED,
    HARD_BLOCKED
}

@Serializable
data class RiskAssessment(
    val tier: ActionRiskTier,
    val gate: GateRequirement,
    val reasons: List<String>,
    val sensitivePackageBlocked: Boolean = false,
    val requiresSafetyAcknowledgement: Boolean = false
)

@Serializable
data class SecurityPolicyConfig(
    val autoApproveTier1: Boolean = true,
    val allowCriticalWithBiometric: Boolean = false,
    val blockFlagSecureWindows: Boolean = true,
    val redactPiiBeforeCloudUpload: Boolean = true,
    val hardwareKillSwitchEnabled: Boolean = true,
    val customBlockedPackages: Set<String> = emptySet(),
    val explicitlyAllowedPackages: Set<String> = emptySet()
)

@Serializable
data class ApprovalRequest(
    val id: String,
    val missionId: String,
    val actionName: String,
    val intent: String,
    val targetPackage: String? = null,
    val riskAssessment: RiskAssessment,
    val geminiSafetyExplanation: String? = null,
    val createdAtMs: Long
)

@Serializable
enum class ApprovalResolution {
    APPROVED,
    APPROVED_WITH_BIOMETRIC,
    DENIED,
    TIMED_OUT,
    HALTED
}

@Serializable
data class ApprovalDecision(
    val requestId: String,
    val resolution: ApprovalResolution,
    val feedback: String? = null,
    val resolvedAtMs: Long
)

@Serializable
data class RedactionMatch(
    val category: String,
    val startIndex: Int,
    val endIndex: Int,
    val replacement: String
)

@Serializable
data class RedactionResult(
    val redactedText: String,
    val matches: List<RedactionMatch>
) {
    val hadSensitiveData: Boolean get() = matches.isNotEmpty()
}

@Serializable
enum class KillSwitchTrigger {
    VOLUME_DOWN_DOUBLE_PRESS,
    VOLUME_DOWN_LONG_HOLD,
    FLOATING_HUD_HALT_PILL,
    NOTIFICATION_HALT_ACTION,
    PROGRAMMATIC_SAFETY_ABORT
}

@Serializable
data class KillSwitchEvent(
    val trigger: KillSwitchTrigger,
    val timestampMs: Long,
    val latencyTargetMs: Long = 50L,
    val note: String = ""
)
