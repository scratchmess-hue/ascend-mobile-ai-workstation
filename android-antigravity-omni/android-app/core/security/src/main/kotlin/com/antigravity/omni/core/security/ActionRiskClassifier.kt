package com.antigravity.omni.core.security

import com.antigravity.omni.core.model.ActionRiskTier
import com.antigravity.omni.core.model.GateRequirement
import com.antigravity.omni.core.model.RiskAssessment
import com.antigravity.omni.core.model.SafetyDecision
import com.antigravity.omni.core.model.SecurityPolicyConfig

data class ActionClassificationInput(
    val actionName: String,
    val intent: String = "",
    val targetPackage: String? = null,
    val targetElementText: String? = null,
    val arguments: Map<String, String> = emptyMap(),
    val isFlagSecure: Boolean = false,
    val geminiSafetyDecision: SafetyDecision? = null
)

/**
 * 4-Tier Action Risk Policy Engine:
 * - TIER_0_OBSERVE: Read-only observation -> AUTO_ALLOW (unless shielded).
 * - TIER_1_LOW_RISK: UI navigation, workspace edits, unit tests -> configurable AUTO_ALLOW.
 * - TIER_2_EXTERNAL_OR_MUTATING: Messaging, settings, APK install, shell -> HOLD_TO_CONFIRM_OR_NOTIFICATION.
 * - TIER_3_CRITICAL: Banking, payments, password managers, destructive ops, force-push -> HARD_BLOCKED unless biometric-unlocked.
 *
 * Strictly reconciles Gemini Computer Use `safety_decision` payloads so model confirmation requests
 * are never downgraded to auto-allow.
 */
class ActionRiskClassifier(
    private val sensitiveAppShield: SensitiveAppShield
) {
    fun classify(
        input: ActionClassificationInput,
        policy: SecurityPolicyConfig = sensitiveAppShield.currentPolicy()
    ): RiskAssessment {
        val reasons = mutableListOf<String>()
        val action = input.actionName.trim().lowercase()
        val combinedText = buildString {
            append(input.intent).append(' ')
            append(input.targetElementText.orEmpty()).append(' ')
            input.arguments.values.forEach { append(it).append(' ') }
        }.lowercase()

        // 1. Check Gemini hard-block first
        if (input.geminiSafetyDecision?.decision?.isHardBlocked() == true) {
            reasons += "Gemini safety_decision returned BLOCK: ${input.geminiSafetyDecision.explanation}"
            return RiskAssessment(
                tier = ActionRiskTier.TIER_3_CRITICAL,
                gate = GateRequirement.HARD_BLOCKED,
                reasons = reasons,
                sensitivePackageBlocked = false,
                requiresSafetyAcknowledgement = false
            )
        }

        // 2. Check Sensitive App Shield & FLAG_SECURE
        val shieldReason = sensitiveAppShield.blockReason(input.targetPackage, input.isFlagSecure)
        if (shieldReason != null) {
            reasons += shieldReason
            val gate = if (policy.allowCriticalWithBiometric && !input.isFlagSecure) {
                GateRequirement.BIOMETRIC_PROMPT_REQUIRED
            } else {
                GateRequirement.HARD_BLOCKED
            }
            return RiskAssessment(
                tier = ActionRiskTier.TIER_3_CRITICAL,
                gate = gate,
                reasons = reasons,
                sensitivePackageBlocked = true,
                requiresSafetyAcknowledgement = input.geminiSafetyDecision?.decision?.requiresUserGate() == true
            )
        }

        // 3. Determine base tier from action name and semantic payload
        var tier = classifyActionBaseTier(action)

        // Escalate for destructive / financial / critical patterns
        val criticalHit = CRITICAL_KEYWORDS.firstOrNull { keyword -> combinedText.contains(keyword) }
        if (criticalHit != null) {
            tier = ActionRiskTier.TIER_3_CRITICAL
            reasons += "Matched critical risk keyword: '$criticalHit'"
        }

        // Escalate shell/git commands that force-push or wipe data
        val commandArg = (input.arguments["command"] ?: input.arguments["cmd"] ?: "").lowercase()
        if (commandArg.isNotBlank()) {
            val destructiveCmd = DESTRUCTIVE_COMMAND_PATTERNS.firstOrNull { it.containsMatchIn(commandArg) }
            if (destructiveCmd != null) {
                tier = ActionRiskTier.TIER_3_CRITICAL
                reasons += "Destructive command detected: ${destructiveCmd.pattern}"
            } else if (tier.level < ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING.level) {
                tier = ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING
                reasons += "Shell command execution requires explicit confirmation."
            }
        }

        // Escalate external send/publish UI clicks
        if (tier.level < ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING.level &&
            action in UI_INTERACTION_ACTIONS &&
            EXTERNAL_SEND_KEYWORDS.any { combinedText.contains(it) }
        ) {
            tier = ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING
            reasons += "External communication or publish action detected."
        }

        // 4. Reconcile Gemini safety_decision.requires_confirmation
        val geminiRequiresConfirm = input.geminiSafetyDecision?.decision?.requiresUserGate() == true
        if (geminiRequiresConfirm) {
            if (tier.level < ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING.level) {
                tier = ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING
            }
            reasons += "Gemini safety_decision requires confirmation: ${input.geminiSafetyDecision?.explanation.orEmpty()}"
        }

        if (reasons.isEmpty()) {
            reasons += "Classified '$action' as ${tier.name}."
        }

        // 5. Map tier + policy -> GateRequirement
        val gate = when (tier) {
            ActionRiskTier.TIER_0_OBSERVE -> GateRequirement.AUTO_ALLOW
            ActionRiskTier.TIER_1_LOW_RISK -> {
                if (policy.autoApproveTier1 && !geminiRequiresConfirm) {
                    GateRequirement.AUTO_ALLOW
                } else {
                    GateRequirement.HOLD_TO_CONFIRM_OR_NOTIFICATION
                }
            }
            ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING -> GateRequirement.HOLD_TO_CONFIRM_OR_NOTIFICATION
            ActionRiskTier.TIER_3_CRITICAL -> {
                if (policy.allowCriticalWithBiometric) {
                    GateRequirement.BIOMETRIC_PROMPT_REQUIRED
                } else {
                    GateRequirement.HARD_BLOCKED
                }
            }
        }

        return RiskAssessment(
            tier = tier,
            gate = gate,
            reasons = reasons,
            sensitivePackageBlocked = false,
            requiresSafetyAcknowledgement = geminiRequiresConfirm
        )
    }

    private fun classifyActionBaseTier(action: String): ActionRiskTier = when (action) {
        in TIER_0_ACTIONS -> ActionRiskTier.TIER_0_OBSERVE
        in TIER_1_ACTIONS -> ActionRiskTier.TIER_1_LOW_RISK
        in TIER_2_ACTIONS -> ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING
        in TIER_3_ACTIONS -> ActionRiskTier.TIER_3_CRITICAL
        else -> ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING
    }

    companion object {
        private val TIER_0_ACTIONS = setOf(
            "ui_observe_tree_and_frame",
            "take_screenshot",
            "list_apps",
            "app_list_installed",
            "notification_list",
            "device_contacts_search",
            "fs_read",
            "fs_list",
            "fs_search_ripgrep",
            "git_status",
            "git_diff",
            "wait",
            "ui_wait_for_element",
            "rf_signal_snapshot",
            "sensor_snapshot"
        )

        private val TIER_1_ACTIONS = setOf(
            "open_app",
            "app_launch",
            "click",
            "ui_tap",
            "ui_tap_text",
            "long_press",
            "ui_long_press",
            "drag_and_drop",
            "ui_swipe",
            "scroll",
            "type",
            "ui_type",
            "ui_type_into",
            "press_key",
            "ui_press_key",
            "go_back",
            "device_open_url",
            "device_clipboard_get_set",
            "fs_write",
            "fs_patch",
            "run_unit_tests",
            "git_checkpoint",
            "raw_packet_capture",
            "hardware_sensor_actuate"
        )

        private val TIER_2_ACTIONS = setOf(
            "notification_reply",
            "notification_dismiss",
            "app_force_stop",
            "apk_install_and_launch",
            "device_send_intent",
            "device_settings_toggle",
            "device_file_read_write",
            "device_calendar_create_query",
            "device_sms_call_draft",
            "shell_exec",
            "git_commit",
            "git_push"
        )

        private val TIER_3_ACTIONS = setOf(
            "app_uninstall",
            "device_factory_reset",
            "payment_confirm",
            "delete_account",
            "git_push_force"
        )

        private val UI_INTERACTION_ACTIONS = setOf("click", "ui_tap", "long_press", "ui_long_press", "press_key")

        private val EXTERNAL_SEND_KEYWORDS = listOf(
            "send message",
            "tap send",
            "click send",
            "send email",
            "publish",
            "post publicly",
            "submit form",
            "reply to"
        )

        private val CRITICAL_KEYWORDS = listOf(
            "pay now",
            "confirm payment",
            "complete purchase",
            "place order",
            "checkout",
            "wire transfer",
            "send money",
            "transfer funds",
            "delete account",
            "permanently delete",
            "erase all",
            "factory reset",
            "git push --force",
            "git push -f",
            "export private key",
            "seed phrase"
        )

        private val DESTRUCTIVE_COMMAND_PATTERNS = listOf(
            Regex("""rm\s+-[a-zA-Z]*r[a-zA-Z]*f"""),
            Regex("""rm\s+-[a-zA-Z]*f[a-zA-Z]*r"""),
            Regex("""git\s+push\s+.*(--force|-f)\b"""),
            Regex("""git\s+reset\s+--hard"""),
            Regex("""dd\s+if="""),
            Regex("""mkfs\."""),
            Regex("""pm\s+uninstall""")
        )
    }
}
