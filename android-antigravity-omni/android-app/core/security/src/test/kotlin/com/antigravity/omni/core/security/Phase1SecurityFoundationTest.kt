package com.antigravity.omni.core.security

import com.antigravity.omni.core.model.ActionRiskTier
import com.antigravity.omni.core.model.ApprovalRequest
import com.antigravity.omni.core.model.ApprovalResolution
import com.antigravity.omni.core.model.GateRequirement
import com.antigravity.omni.core.model.KillSwitchTrigger
import com.antigravity.omni.core.model.SafetyDecision
import com.antigravity.omni.core.model.SafetyDecisionType
import com.antigravity.omni.core.model.SecurityPolicyConfig
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNotEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class Phase1SecurityFoundationTest {

    @Test
    fun `sensitive app shield blocks banking, 2FA, password managers, and FLAG_SECURE windows`() {
        val shield = SensitiveAppShield()
        assertTrue(shield.isPackageBlocked("com.x8bit.bitwarden"))
        assertTrue(shield.isPackageBlocked("com.google.android.apps.authenticator2"))
        assertTrue(shield.isPackageBlocked("com.acme.mobilebanking"))
        assertFalse(shield.isPackageBlocked("com.whatsapp"))
        assertTrue(shield.isWindowBlocked("com.whatsapp", isFlagSecure = true))
    }

    @Test
    fun `risk classifier enforces 4-tier policy and Gemini safety_decision reconciliation`() {
        val shield = SensitiveAppShield()
        val classifier = ActionRiskClassifier(shield)

        // TIER_0_OBSERVE -> AUTO_ALLOW
        val observe = classifier.classify(
            ActionClassificationInput(actionName = "take_screenshot", targetPackage = "com.whatsapp")
        )
        assertEquals(ActionRiskTier.TIER_0_OBSERVE, observe.tier)
        assertEquals(GateRequirement.AUTO_ALLOW, observe.gate)

        // TIER_1_LOW_RISK -> AUTO_ALLOW when configured
        val tap = classifier.classify(
            ActionClassificationInput(actionName = "click", intent = "Open settings tab", targetPackage = "com.whatsapp")
        )
        assertEquals(ActionRiskTier.TIER_1_LOW_RISK, tap.tier)
        assertEquals(GateRequirement.AUTO_ALLOW, tap.gate)

        // TIER_1 escalated by Gemini safety_decision require_confirmation -> HOLD_TO_CONFIRM + ack required
        val geminiGated = classifier.classify(
            ActionClassificationInput(
                actionName = "click",
                intent = "Confirm checkbox",
                targetPackage = "com.example.shop",
                geminiSafetyDecision = SafetyDecision(
                    decision = SafetyDecisionType.REQUIRE_CONFIRMATION,
                    explanation = "Submitting external action"
                )
            )
        )
        assertEquals(ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, geminiGated.tier)
        assertEquals(GateRequirement.HOLD_TO_CONFIRM_OR_NOTIFICATION, geminiGated.gate)
        assertTrue(geminiGated.requiresSafetyAcknowledgement)

        // TIER_2_EXTERNAL_OR_MUTATING -> HOLD_TO_CONFIRM_OR_NOTIFICATION
        val reply = classifier.classify(
            ActionClassificationInput(actionName = "notification_reply", intent = "Reply to Sam")
        )
        assertEquals(ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, reply.tier)
        assertEquals(GateRequirement.HOLD_TO_CONFIRM_OR_NOTIFICATION, reply.gate)

        // TIER_3_CRITICAL -> HARD_BLOCKED by default, BIOMETRIC_PROMPT_REQUIRED when explicitly enabled
        val paymentBlocked = classifier.classify(
            ActionClassificationInput(actionName = "click", intent = "Tap Pay Now button", targetElementText = "Pay Now")
        )
        assertEquals(ActionRiskTier.TIER_3_CRITICAL, paymentBlocked.tier)
        assertEquals(GateRequirement.HARD_BLOCKED, paymentBlocked.gate)

        val paymentBiometric = classifier.classify(
            ActionClassificationInput(actionName = "click", intent = "Tap Pay Now button", targetElementText = "Pay Now"),
            policy = SecurityPolicyConfig(allowCriticalWithBiometric = true)
        )
        assertEquals(ActionRiskTier.TIER_3_CRITICAL, paymentBiometric.tier)
        assertEquals(GateRequirement.BIOMETRIC_PROMPT_REQUIRED, paymentBiometric.gate)

        // Destructive git force push -> TIER_3_CRITICAL
        val forcePush = classifier.classify(
            ActionClassificationInput(actionName = "shell_exec", arguments = mapOf("command" to "git push origin main --force"))
        )
        assertEquals(ActionRiskTier.TIER_3_CRITICAL, forcePush.tier)
        assertEquals(GateRequirement.HARD_BLOCKED, forcePush.gate)
    }

    @Test
    fun `pii secret redactor masks API keys, passwords, OTPs, and Luhn-valid cards with single-turn exemption`() {
        val redactor = PiiSecretRedactor()
        val raw = "Using EXAMPLE_API_KEY_PLACEHOLDER_0000PQRSTUV with password=SuperSecret99, OTP code is 482910, card 4532 0151 1283 0366"
        val res = redactor.redact(raw)

        assertTrue(res.hadSensitiveData)
        assertFalse(res.redactedText.contains("AIzaSyD1234567890"))
        assertFalse(res.redactedText.contains("SuperSecret99"))
        assertFalse(res.redactedText.contains("482910"))
        assertFalse(res.redactedText.contains("4532 0151 1283 0366"))
        assertTrue(res.redactedText.contains("[REDACTED_GOOGLE_API_KEY]"))
        assertTrue(res.redactedText.contains("[REDACTED_OTP]"))
        assertTrue(res.redactedText.contains("[REDACTED_CARD]"))

        // Single-turn exemption works exactly once
        redactor.grantSingleTurnExemption("mission-42", ttlMs = 10_000L)
        val exempted = redactor.redact("OTP code is 482910", missionId = "mission-42")
        assertEquals("OTP code is 482910", exempted.redactedText)
        val afterConsumed = redactor.redact("OTP code is 482910", missionId = "mission-42")
        assertTrue(afterConsumed.redactedText.contains("[REDACTED_OTP]"))
    }

    @Test
    fun `aes secret vault encrypts, retrieves, lists, and deletes secrets`() {
        val vault = InMemoryAesSecretVault()
        vault.putSecret("gemini_api_key", "AIzaTestSecretValue123456")
        assertEquals("AIzaTestSecretValue123456", vault.getSecret("gemini_api_key"))
        assertTrue("gemini_api_key" in vault.listAliases())
        vault.deleteSecret("gemini_api_key")
        assertEquals(null, vault.getSecret("gemini_api_key"))
    }

    @Test
    fun `hardware kill switch triggers synchronously on volume-down double-press and long-hold`() {
        var now = 1_000L
        val killSwitch = HardwareKillSwitch(doublePressWindowMs = 450L, longHoldThresholdMs = 750L) { now }
        var hookFired = false
        var triggerSeen: KillSwitchTrigger? = null
        killSwitch.registerAbortHook { ev ->
            hookFired = true
            triggerSeen = ev.trigger
        }

        // First press does not halt
        assertFalse(killSwitch.onVolumeDownEvent(isKeyDown = true, repeatCount = 0))
        assertFalse(killSwitch.onVolumeDownEvent(isKeyDown = false))
        assertFalse(killSwitch.isHaltedNow())

        // Second press 200ms later triggers immediate halt
        now += 200L
        assertTrue(killSwitch.onVolumeDownEvent(isKeyDown = true, repeatCount = 0))
        assertTrue(killSwitch.isHaltedNow())
        assertTrue(hookFired)
        assertEquals(KillSwitchTrigger.VOLUME_DOWN_DOUBLE_PRESS, triggerSeen)

        // Reset and test long-hold
        killSwitch.reset()
        hookFired = false
        now += 1_000L
        assertFalse(killSwitch.onVolumeDownEvent(isKeyDown = true, repeatCount = 0))
        now += 800L
        assertTrue(killSwitch.onVolumeDownEvent(isKeyDown = true, repeatCount = 3))
        assertEquals(KillSwitchTrigger.VOLUME_DOWN_LONG_HOLD, triggerSeen)
    }

    @Test
    fun `approval coordinator enforces biometric prompt on tier 3 critical actions`() = runBlocking {
        var biometricInvoked = false
        val coordinator = ApprovalGateCoordinator(
            biometricAuthenticator = object : BiometricAuthenticator {
                override suspend fun authenticate(title: String, subtitle: String, negativeButtonText: String): Boolean {
                    biometricInvoked = true
                    return true
                }
            }
        )
        val shield = SensitiveAppShield()
        val classifier = ActionRiskClassifier(shield)
        val assessment = classifier.classify(
            ActionClassificationInput(actionName = "click", intent = "Confirm payment", targetElementText = "Pay Now"),
            policy = SecurityPolicyConfig(allowCriticalWithBiometric = true)
        )
        val req = ApprovalRequest(
            id = "req-1",
            missionId = "m-1",
            actionName = "click",
            intent = "Confirm payment",
            riskAssessment = assessment,
            createdAtMs = 100L
        )

        val deferred = async { coordinator.awaitApproval(req, timeoutMs = 5_000L) }
        while (coordinator.pendingRequests.value.isEmpty()) {
            kotlinx.coroutines.delay(5)
        }
        assertTrue(coordinator.resolve("req-1", ApprovalResolution.APPROVED))
        val decision = deferred.await()
        assertTrue(biometricInvoked)
        assertEquals(ApprovalResolution.APPROVED_WITH_BIOMETRIC, decision.resolution)
        assertNotEquals(ApprovalResolution.DENIED, decision.resolution)
    }
}
