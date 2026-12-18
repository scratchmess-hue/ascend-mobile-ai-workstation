package com.antigravity.omni.core.brain

import com.antigravity.omni.core.model.LlmProvider
import com.antigravity.omni.core.model.ModelEndpointConfig
import com.antigravity.omni.core.model.ModelTier
import com.antigravity.omni.core.security.SecretVault
import io.ktor.client.HttpClient
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

data class LlmCompletionRequest(
    val systemPrompt: String,
    val userPrompt: String,
    val config: ModelEndpointConfig
)

data class LlmCompletionResponse(
    val modelId: String,
    val provider: LlmProvider,
    val text: String
)

/**
 * Pluggable multi-provider LLM router supporting:
 * - Gemini 4 Interactions API (`gemini-4-hydrogen`, `gemini-4-carbon`, `gemini-4-neon`, `gemini-3.5-flash-lite`)
 * - Anthropic Messages API (`POST /v1/messages`)
 * - OpenAI-compatible & Local Ollama endpoints (`POST /v1/chat/completions`)
 */
class MultiProviderLlmRouter(
    private val httpClient: HttpClient,
    private val secretVault: SecretVault,
    private val localNanoEngine: OnDeviceNanoReflexEngine? = null
) {
    private val json = Json { ignoreUnknownKeys = true }

    fun selectTierConfig(taskComplexity: String, preferOffline: Boolean = false): ModelEndpointConfig {
        if (preferOffline && localNanoEngine != null) {
            return ModelEndpointConfig(
                provider = LlmProvider.MLKIT_NANO_LOCAL,
                tier = ModelTier.ON_DEVICE_NANO,
                modelId = ModelTier.ON_DEVICE_NANO.defaultModelId
            )
        }
        return when (taskComplexity.lowercase()) {
            "coding", "deep", "multi_app", "architecture" -> ModelEndpointConfig(
                provider = LlmProvider.GEMINI_INTERACTIONS,
                tier = ModelTier.DEEP_REASONING,
                modelId = ModelTier.DEEP_REASONING.defaultModelId
            )
            "loop", "triage", "high_frequency" -> ModelEndpointConfig(
                provider = LlmProvider.GEMINI_INTERACTIONS,
                tier = ModelTier.FLASH_LITE_LOOP,
                modelId = ModelTier.FLASH_LITE_LOOP.defaultModelId
            )
            else -> ModelEndpointConfig(
                provider = LlmProvider.GEMINI_INTERACTIONS,
                tier = ModelTier.FAST_MOBILE_CONTROL,
                modelId = ModelTier.FAST_MOBILE_CONTROL.defaultModelId
            )
        }
    }

    suspend fun complete(request: LlmCompletionRequest): LlmCompletionResponse {
        val cfg = request.config
        return when (cfg.provider) {
            LlmProvider.MLKIT_NANO_LOCAL -> {
                val localText = localNanoEngine?.generateLocal(request.userPrompt)
                    ?: error("On-device Gemini Nano unavailable and no cloud fallback specified.")
                LlmCompletionResponse(cfg.modelId, cfg.provider, localText)
            }
            LlmProvider.GEMINI_INTERACTIONS, LlmProvider.GEMINI_LIVE -> completeGeminiInteractions(request)
            LlmProvider.ANTHROPIC -> completeAnthropic(request)
            LlmProvider.OPENAI_COMPATIBLE, LlmProvider.OLLAMA_LOCAL -> completeOpenAiCompatible(request)
        }
    }

    private suspend fun completeGeminiInteractions(req: LlmCompletionRequest): LlmCompletionResponse {
        val apiKey = secretVault.getSecret(req.config.secretKeyAlias)
            ?: error("Missing secret '${req.config.secretKeyAlias}' in Keystore vault")

        val payload = buildJsonObject {
            put("model", req.config.modelId)
            put("system_instruction", req.systemPrompt)
            put("input", req.userPrompt)
        }

        val resp = httpClient.post("${req.config.baseUrl.trimEnd('/')}/v1/interactions") {
            contentType(ContentType.Application.Json)
            header("x-goog-api-key", apiKey)
            setBody(payload.toString())
        }
        val body = resp.bodyAsText()
        if (resp.status.value !in 200..299) {
            error("Gemini Interactions HTTP ${resp.status.value}: ${body.take(300)}")
        }
        val parsed = GeminiComputerUseClient.parseInteractionsResponse(body, json)
        return LlmCompletionResponse(req.config.modelId, req.config.provider, parsed.outputText.orEmpty())
    }

    private suspend fun completeAnthropic(req: LlmCompletionRequest): LlmCompletionResponse {
        val apiKey = secretVault.getSecret(req.config.secretKeyAlias)
            ?: error("Missing Anthropic key '${req.config.secretKeyAlias}' in Keystore vault")

        val payload = buildJsonObject {
            put("model", req.config.modelId)
            put("max_tokens", 4096)
            put("system", req.systemPrompt)
            put("messages", buildJsonArray {
                add(buildJsonObject {
                    put("role", "user")
                    put("content", req.userPrompt)
                })
            })
        }

        val resp = httpClient.post("${req.config.baseUrl.trimEnd('/')}/v1/messages") {
            contentType(ContentType.Application.Json)
            header("x-api-key", apiKey)
            header("anthropic-version", "2023-06-01")
            setBody(payload.toString())
        }
        val body = resp.bodyAsText()
        if (resp.status.value !in 200..299) {
            error("Anthropic HTTP ${resp.status.value}: ${body.take(300)}")
        }
        val root = json.parseToJsonElement(body).jsonObject
        val text = root["content"]?.jsonArray
            ?.mapNotNull { it.jsonObject["text"]?.jsonPrimitive?.content }
            ?.joinToString("\n")
            .orEmpty()
        return LlmCompletionResponse(req.config.modelId, LlmProvider.ANTHROPIC, text)
    }

    private suspend fun completeOpenAiCompatible(req: LlmCompletionRequest): LlmCompletionResponse {
        val apiKey = secretVault.getSecret(req.config.secretKeyAlias)
        val payload = buildJsonObject {
            put("model", req.config.modelId)
            put("temperature", req.config.temperature)
            put("messages", buildJsonArray {
                add(buildJsonObject {
                    put("role", "system")
                    put("content", req.systemPrompt)
                })
                add(buildJsonObject {
                    put("role", "user")
                    put("content", req.userPrompt)
                })
            })
        }

        val resp = httpClient.post("${req.config.baseUrl.trimEnd('/')}/v1/chat/completions") {
            contentType(ContentType.Application.Json)
            if (!apiKey.isNullOrBlank()) {
                header("Authorization", "Bearer $apiKey")
            }
            setBody(payload.toString())
        }
        val body = resp.bodyAsText()
        if (resp.status.value !in 200..299) {
            error("OpenAI/Ollama HTTP ${resp.status.value}: ${body.take(300)}")
        }
        val root = json.parseToJsonElement(body).jsonObject
        val text = root["choices"]?.jsonArray?.firstOrNull()
            ?.jsonObject?.get("message")?.jsonObject?.get("content")?.jsonPrimitive?.content
            .orEmpty()
        return LlmCompletionResponse(req.config.modelId, req.config.provider, text)
    }
}
