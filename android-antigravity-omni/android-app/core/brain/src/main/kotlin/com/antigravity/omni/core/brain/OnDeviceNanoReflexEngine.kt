package com.antigravity.omni.core.brain

import com.antigravity.omni.core.model.DeviceNotification
import com.antigravity.omni.core.security.LocalReflexRedactor
import com.antigravity.omni.core.security.PiiSecretRedactor
import com.google.mlkit.genai.common.FeatureStatus
import com.google.mlkit.genai.prompt.Generation
import com.google.mlkit.genai.prompt.GenerativeModel

enum class NotificationPriority {
    URGENT,
    ACTIONABLE,
    FYI,
    NOISE
}

data class NotificationTriageResult(
    val notificationKey: String,
    val priority: NotificationPriority,
    val summary: String,
    val suggestedReply: String? = null,
    val handledLocally: Boolean
)

data class StructuredVoiceNote(
    val title: String,
    val actionItems: List<String>,
    val targetAppHint: String?,
    val handledLocally: Boolean
)

data class LocalIntentRoute(
    val targetPackageHint: String?,
    val actionHint: String,
    val confidence: Float,
    val handledLocally: Boolean
)

/**
 * On-Device Private Reflex Layer backed by ML Kit GenAI Prompt API (Gemini Nano 4 / AICore),
 * with deterministic zero-latency local fallback on devices without AICore support.
 */
class OnDeviceNanoReflexEngine(
    private val deterministicRedactor: PiiSecretRedactor,
    private val modelFactory: () -> GenerativeModel? = { runCatching { Generation.getClient() }.getOrNull() }
) : LocalReflexRedactor {

    suspend fun isNanoAvailable(): Boolean {
        val client = modelFactory() ?: return false
        return runCatching {
            val status = client.checkStatus()
            status == FeatureStatus.AVAILABLE
        }.getOrDefault(false)
    }

    suspend fun generateLocal(prompt: String): String? {
        val client = modelFactory() ?: return null
        return runCatching {
            val status = client.checkStatus()
            if (status != FeatureStatus.AVAILABLE) return null
            val response = client.generateContent(prompt)
            response.candidates.firstOrNull()?.text?.trim()
        }.getOrNull()
    }

    override suspend fun redactAdditionalPii(text: String): String {
        val baseline = deterministicRedactor.redact(text).redactedText
        if (baseline.length > 2_000) return baseline
        val nanoOut = generateLocal(
            "Replace any remaining personal emails, street addresses, or private account numbers " +
                "with [REDACTED_PII] and return only the redacted text:\n$baseline"
        )
        return nanoOut?.takeIf { it.isNotBlank() } ?: baseline
    }

    suspend fun triageNotification(notification: DeviceNotification): NotificationTriageResult {
        val safeText = deterministicRedactor.redact("${notification.title}: ${notification.text}").redactedText
        val nano = generateLocal(
            "Classify this Android notification as URGENT, ACTIONABLE, FYI, or NOISE on line 1, " +
                "and a 10-word summary on line 2:\n$safeText"
        )
        if (!nano.isNullOrBlank()) {
            val lines = nano.lines().filter { it.isNotBlank() }
            val prio = runCatching { NotificationPriority.valueOf(lines.first().trim().uppercase()) }
                .getOrDefault(NotificationPriority.FYI)
            val summary = lines.getOrNull(1)?.trim() ?: safeText.take(80)
            return NotificationTriageResult(notification.key, prio, summary, handledLocally = true)
        }

        // Deterministic offline reflex fallback
        val lower = safeText.lowercase()
        val priority = when {
            listOf("urgent", "crash", "prod down", "alert", "asap", "emergency").any { lower.contains(it) } ->
                NotificationPriority.URGENT
            notification.canInlineReply || listOf("?", "please", "send", "review", "apk").any { lower.contains(it) } ->
                NotificationPriority.ACTIONABLE
            listOf("promo", "sale", "discount", "newsletter").any { lower.contains(it) } ->
                NotificationPriority.NOISE
            else -> NotificationPriority.FYI
        }
        return NotificationTriageResult(
            notificationKey = notification.key,
            priority = priority,
            summary = "${notification.appLabel}: ${safeText.take(90)}",
            suggestedReply = if (notification.canInlineReply && priority == NotificationPriority.ACTIONABLE) {
                "On it — I'll follow up shortly."
            } else null,
            handledLocally = true
        )
    }

    suspend fun structureVoiceNote(transcript: String): StructuredVoiceNote {
        val safe = deterministicRedactor.redact(transcript).redactedText
        val nano = generateLocal(
            "Extract a short title on line 1 and bullet action items on subsequent lines from:\n$safe"
        )
        if (!nano.isNullOrBlank()) {
            val lines = nano.lines().map { it.trim() }.filter { it.isNotBlank() }
            val title = lines.firstOrNull() ?: "Voice Note"
            val items = lines.drop(1).map { it.removePrefix("-").removePrefix("*").trim() }.filter { it.isNotBlank() }
            return StructuredVoiceNote(title, items.ifEmpty { listOf(safe) }, detectAppHint(safe), handledLocally = true)
        }

        val sentences = safe.split(Regex("[.!?\\n]+")).map { it.trim() }.filter { it.isNotEmpty() }
        return StructuredVoiceNote(
            title = sentences.firstOrNull()?.take(48) ?: "Voice Note",
            actionItems = sentences.ifEmpty { listOf(safe) },
            targetAppHint = detectAppHint(safe),
            handledLocally = true
        )
    }

    fun routeSimpleIntent(utterance: String): LocalIntentRoute {
        val lower = utterance.lowercase()
        val appHint = detectAppHint(lower)
        val action = when {
            lower.contains("reply") || lower.contains("text ") || lower.contains("message") -> "messaging_reply"
            lower.contains("fix") || lower.contains("commit") || lower.contains("build") || lower.contains("apk") -> "coding_mission"
            lower.contains("wifi") || lower.contains("bluetooth") || lower.contains("dnd") -> "settings_toggle"
            lower.contains("open ") || lower.contains("launch ") -> "app_launch"
            else -> "general_agent"
        }
        val confidence = if (appHint != null || action != "general_agent") 0.85f else 0.4f
        return LocalIntentRoute(appHint, action, confidence, handledLocally = true)
    }

    private fun detectAppHint(text: String): String? {
        val lower = text.lowercase()
        return when {
            lower.contains("whatsapp") -> "com.whatsapp"
            lower.contains("telegram") -> "org.telegram.messenger"
            lower.contains("slack") -> "com.Slack"
            lower.contains("gmail") || lower.contains("email") -> "com.google.android.gm"
            lower.contains("chrome") || lower.contains("browser") -> "com.android.chrome"
            lower.contains("settings") -> "com.android.settings"
            else -> null
        }
    }
}
