package com.antigravity.omni.core.security

import com.antigravity.omni.core.model.RedactionMatch
import com.antigravity.omni.core.model.RedactionResult
import java.util.concurrent.atomic.AtomicReference

/**
 * Optional hook for on-device ML Kit Gemini Nano 4 reflex redaction (wired in Phase 3).
 */
fun interface LocalReflexRedactor {
    suspend fun redactAdditionalPii(text: String): String
}

/**
 * Single-turn explicit exemption allowing a user-approved payload to bypass redaction once.
 */
data class SingleTurnExemption(
    val missionId: String,
    val expiresAtMs: Long
)

/**
 * Deterministic PII & Secret Redactor with Luhn-validated payment card detection,
 * API key/JWT/PEM secret masking, password/token key-value masking, and contextual OTP masking.
 */
class PiiSecretRedactor(
    private val clockMs: () -> Long = { System.currentTimeMillis() }
) {
    private val pendingExemption = AtomicReference<SingleTurnExemption?>(null)

    fun grantSingleTurnExemption(missionId: String, ttlMs: Long = 30_000L) {
        pendingExemption.set(SingleTurnExemption(missionId, clockMs() + ttlMs))
    }

    fun consumeExemptionIfValid(missionId: String?): Boolean {
        if (missionId == null) return false
        val current = pendingExemption.get() ?: return false
        if (current.missionId == missionId && clockMs() <= current.expiresAtMs) {
            return pendingExemption.compareAndSet(current, null)
        }
        return false
    }

    fun redact(text: String, missionId: String? = null): RedactionResult {
        if (text.isEmpty()) return RedactionResult(text, emptyList())
        if (consumeExemptionIfValid(missionId)) {
            return RedactionResult(text, emptyList())
        }

        val candidates = mutableListOf<RedactionMatch>()

        // 1. PEM private keys
        PEM_PRIVATE_KEY_REGEX.findAll(text).forEach { m ->
            candidates += RedactionMatch("PRIVATE_KEY", m.range.first, m.range.last + 1, "[REDACTED_PRIVATE_KEY]")
        }

        // 2. Cloud & AI API keys / tokens
        for ((category, regex) in API_KEY_PATTERNS) {
            regex.findAll(text).forEach { m ->
                candidates += RedactionMatch(category, m.range.first, m.range.last + 1, "[REDACTED_$category]")
            }
        }

        // 3. Key=value / JSON secrets & passwords (preserve key name, redact value)
        SECRET_ASSIGNMENT_REGEX.findAll(text).forEach { m ->
            val valueGroup = m.groups[2] ?: return@forEach
            if (valueGroup.value.length >= 4 && !valueGroup.value.startsWith("[REDACTED")) {
                candidates += RedactionMatch(
                    category = "SECRET_VALUE",
                    startIndex = valueGroup.range.first,
                    endIndex = valueGroup.range.last + 1,
                    replacement = "[REDACTED_SECRET]"
                )
            }
        }

        // 4. Contextual OTP / 2FA verification codes
        OTP_CONTEXT_REGEX.findAll(text).forEach { m ->
            val codeGroup = m.groups[2] ?: return@forEach
            candidates += RedactionMatch(
                category = "OTP_CODE",
                startIndex = codeGroup.range.first,
                endIndex = codeGroup.range.last + 1,
                replacement = "[REDACTED_OTP]"
            )
        }

        // 5. Luhn-validated payment card numbers (13-19 digits with optional spaces/dashes)
        CARD_CANDIDATE_REGEX.findAll(text).forEach { m ->
            val digitsOnly = m.value.filter { it.isDigit() }
            if (digitsOnly.length in 13..19 && passesLuhn(digitsOnly)) {
                candidates += RedactionMatch(
                    category = "PAYMENT_CARD",
                    startIndex = m.range.first,
                    endIndex = m.range.last + 1,
                    replacement = "[REDACTED_CARD]"
                )
            }
        }

        // 6. US SSN
        SSN_REGEX.findAll(text).forEach { m ->
            candidates += RedactionMatch("SSN", m.range.first, m.range.last + 1, "[REDACTED_SSN]")
        }

        if (candidates.isEmpty()) {
            return RedactionResult(text, emptyList())
        }

        // Resolve overlapping spans deterministically (earliest start, longest span wins)
        val sorted = candidates.sortedWith(compareBy<RedactionMatch> { it.startIndex }.thenByDescending { it.endIndex })
        val merged = mutableListOf<RedactionMatch>()
        var lastEnd = -1
        for (match in sorted) {
            if (match.startIndex >= lastEnd) {
                merged += match
                lastEnd = match.endIndex
            }
        }

        val out = StringBuilder(text.length)
        var cursor = 0
        for (match in merged) {
            out.append(text, cursor, match.startIndex)
            out.append(match.replacement)
            cursor = match.endIndex
        }
        out.append(text, cursor, text.length)

        return RedactionResult(out.toString(), merged)
    }

    suspend fun redactWithLocalReflex(
        text: String,
        missionId: String? = null,
        localReflex: LocalReflexRedactor? = null
    ): RedactionResult {
        val deterministic = redact(text, missionId)
        if (localReflex == null || deterministic.redactedText.isBlank()) return deterministic
        val refined = runCatching { localReflex.redactAdditionalPii(deterministic.redactedText) }
            .getOrDefault(deterministic.redactedText)
        return if (refined == deterministic.redactedText) {
            deterministic
        } else {
            deterministic.copy(
                redactedText = refined,
                matches = deterministic.matches + RedactionMatch(
                    category = "LOCAL_NANO_PII",
                    startIndex = 0,
                    endIndex = refined.length,
                    replacement = "[NANO_REDACTED]"
                )
            )
        }
    }

    companion object {
        private val PEM_PRIVATE_KEY_REGEX = Regex(
            """-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"""
        )

        private val API_KEY_PATTERNS: List<Pair<String, Regex>> = listOf(
            "GOOGLE_API_KEY" to Regex("""\bAIza[0-9A-Za-z\-_]{35}\b"""),
            "ANTHROPIC_KEY" to Regex("""\bsk-ant-[0-9A-Za-z\-_]{20,}\b"""),
            "OPENAI_KEY" to Regex("""\bsk-(?:proj-)?[0-9A-Za-z\-_]{20,}\b"""),
            "GITHUB_TOKEN" to Regex("""\b(?:ghp|gho|ghu|ghs|ghr)_[0-9A-Za-z]{20,}\b|\bgithub_pat_[0-9A-Za-z_]{20,}\b"""),
            "AWS_ACCESS_KEY" to Regex("""\bAKIA[0-9A-Z]{16}\b"""),
            "SLACK_TOKEN" to Regex("""\bxox[baprs]-[0-9A-Za-z\-]{10,}\b"""),
            "JWT_TOKEN" to Regex("""\beyJ[A-Za-z0-9\-_]{10,}\.[A-Za-z0-9\-_]{10,}\.[A-Za-z0-9\-_]{10,}\b""")
        )

        private val SECRET_ASSIGNMENT_REGEX = Regex(
            """(?i)\b(password|passwd|pwd|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|auth[_-]?token|secret)\b\s*["']?\s*[:=]\s*["']?([^\s"',;}{]{4,})"""
        )

        private val OTP_CONTEXT_REGEX = Regex(
            """(?i)\b(otp|one[- ]time(?: pass)?code|verification code|security code|2fa code|auth(?:entication)? code|login code|pin code)\b[^0-9]{0,20}\b(\d{4,8})\b"""
        )

        private val CARD_CANDIDATE_REGEX = Regex("""(?<!\d)(?:\d[ -]?){13,19}(?!\d)""")

        private val SSN_REGEX = Regex("""\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b""")

        fun passesLuhn(digits: String): Boolean {
            if (digits.length !in 13..19 || !digits.all { it.isDigit() }) return false
            var sum = 0
            var doubleDigit = false
            for (i in digits.length - 1 downTo 0) {
                var d = digits[i] - '0'
                if (doubleDigit) {
                    d *= 2
                    if (d > 9) d -= 9
                }
                sum += d
                doubleDigit = !doubleDigit
            }
            return sum % 10 == 0
        }
    }
}
