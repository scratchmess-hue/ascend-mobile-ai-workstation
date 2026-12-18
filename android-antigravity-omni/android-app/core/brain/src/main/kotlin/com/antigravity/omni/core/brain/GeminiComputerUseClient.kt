package com.antigravity.omni.core.brain

import com.antigravity.omni.core.model.ComputerUseEnvironment
import com.antigravity.omni.core.model.ComputerUseToolConfig
import com.antigravity.omni.core.model.MobileActionArguments
import com.antigravity.omni.core.model.MobileActionCall
import com.antigravity.omni.core.model.MobileActionResult
import com.antigravity.omni.core.model.ModelEndpointConfig
import com.antigravity.omni.core.model.SafetyDecision
import com.antigravity.omni.core.model.SafetyDecisionType
import com.antigravity.omni.core.security.SecretVault
import io.ktor.client.HttpClient
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.contentType
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

data class ComputerUseTurnResponse(
    val interactionId: String,
    val outputText: String?,
    val actionCalls: List<MobileActionCall>,
    val promptInjectionBlocked: Boolean = false
)

interface ComputerUseTransport {
    suspend fun requestNextStep(
        config: ModelEndpointConfig,
        goalPrompt: String,
        previousInteractionId: String?,
        screenshotBase64: String?,
        screenshotMimeType: String,
        semanticTree: String,
        lastActionResults: List<MobileActionResult>
    ): ComputerUseTurnResponse
}

/**
 * Production Gemini Interactions API (`POST /v1/interactions`) client configured for
 * `computer_use` (`environment: "mobile"`, `enable_prompt_injection_detection: true`).
 */
class GeminiComputerUseClient(
    private val httpClient: HttpClient,
    private val secretVault: SecretVault,
    private val toolConfig: ComputerUseToolConfig = ComputerUseToolConfig(
        environment = ComputerUseEnvironment.MOBILE,
        enablePromptInjectionDetection = true
    )
) : ComputerUseTransport {

    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    override suspend fun requestNextStep(
        config: ModelEndpointConfig,
        goalPrompt: String,
        previousInteractionId: String?,
        screenshotBase64: String?,
        screenshotMimeType: String,
        semanticTree: String,
        lastActionResults: List<MobileActionResult>
    ): ComputerUseTurnResponse {
        val apiKey = secretVault.getSecret(config.secretKeyAlias)
            ?: error("Missing API key in Keystore vault for alias '${config.secretKeyAlias}'")

        val bodyJson = buildInteractionsPayload(
            modelId = config.modelId,
            goalPrompt = goalPrompt,
            previousInteractionId = previousInteractionId,
            screenshotBase64 = screenshotBase64,
            screenshotMimeType = screenshotMimeType,
            semanticTree = semanticTree,
            lastActionResults = lastActionResults,
            toolConfig = toolConfig
        )

        val endpoint = "${config.baseUrl.trimEnd('/')}/v1/interactions"
        val response = httpClient.post(endpoint) {
            contentType(ContentType.Application.Json)
            header("x-goog-api-key", apiKey)
            setBody(bodyJson.toString())
        }
        val rawBody = response.bodyAsText()
        if (response.status.value !in 200..299) {
            error("Gemini Interactions API error HTTP ${response.status.value}: ${rawBody.take(400)}")
        }
        return parseInteractionsResponse(rawBody, json)
    }

    companion object {
        fun buildInteractionsPayload(
            modelId: String,
            goalPrompt: String,
            previousInteractionId: String?,
            screenshotBase64: String?,
            screenshotMimeType: String,
            semanticTree: String,
            lastActionResults: List<MobileActionResult>,
            toolConfig: ComputerUseToolConfig = ComputerUseToolConfig()
        ): JsonObject = buildJsonObject {
            put("model", modelId)
            if (!previousInteractionId.isNullOrBlank()) {
                put("previous_interaction_id", previousInteractionId)
            }
            put("system_instruction", SYSTEM_INSTRUCTION)
            put("tools", buildJsonArray {
                add(buildJsonObject {
                    put("type", "computer_use")
                    put("environment", toolConfig.environment.name.lowercase())
                    put("enable_prompt_injection_detection", toolConfig.enablePromptInjectionDetection)
                    if (toolConfig.excludedPredefinedFunctions.isNotEmpty()) {
                        put("excluded_predefined_functions", buildJsonArray {
                            toolConfig.excludedPredefinedFunctions.forEach { add(JsonPrimitive(it)) }
                        })
                    }
                })
            })
            put("input", buildJsonArray {
                if (lastActionResults.isNotEmpty()) {
                    for (res in lastActionResults) {
                        add(buildJsonObject {
                            put("type", "function_result")
                            put("call_id", res.callId)
                            put("result", buildJsonObject {
                                put("status", res.status)
                                if (res.safetyAcknowledgement) {
                                    put("safety_acknowledgement", true)
                                }
                                if (!res.message.isNullOrBlank()) {
                                    put("message", res.message)
                                }
                                if (!res.semanticTree.isNullOrBlank()) {
                                    put("semantic_tree", res.semanticTree)
                                }
                            })
                        })
                    }
                }
                add(buildJsonObject {
                    put("type", "text")
                    put(
                        "text",
                        buildString {
                            if (previousInteractionId.isNullOrBlank()) {
                                append("GOAL: ").append(goalPrompt).append("\n\n")
                            }
                            append("SEMANTIC_UI_TREE:\n").append(semanticTree)
                        }
                    )
                })
                if (!screenshotBase64.isNullOrBlank()) {
                    add(buildJsonObject {
                        put("type", "image")
                        put("mime_type", screenshotMimeType)
                        put("data", screenshotBase64)
                    })
                }
            })
        }

        fun parseInteractionsResponse(rawJson: String, json: Json = Json { ignoreUnknownKeys = true }): ComputerUseTurnResponse {
            val root = json.parseToJsonElement(rawJson).jsonObject
            val id = root["id"]?.jsonPrimitive?.content.orEmpty()
            val status = root["status"]?.jsonPrimitive?.content.orEmpty()
            val blocked = status.equals("blocked", ignoreCase = true) ||
                rawJson.contains("PROMPT_INJECTION", ignoreCase = true)

            val calls = mutableListOf<MobileActionCall>()
            val texts = mutableListOf<String>()

            // Parse modern Interactions API `steps` or `outputs` array
            val entries = root["steps"]?.jsonArray ?: root["outputs"]?.jsonArray
            entries?.forEachIndexed { idx, element ->
                val obj = element.jsonObject
                val type = obj["type"]?.jsonPrimitive?.content.orEmpty()
                when (type) {
                    "function_call" -> {
                        val callId = obj["id"]?.jsonPrimitive?.content
                            ?: obj["call_id"]?.jsonPrimitive?.content
                            ?: "call-$idx"
                        val name = obj["name"]?.jsonPrimitive?.content.orEmpty()
                        val argsObj = obj["arguments"]?.jsonObject ?: JsonObject(emptyMap())
                        calls += MobileActionCall(
                            id = callId,
                            name = name,
                            arguments = parseMobileArgs(argsObj)
                        )
                    }
                    "text", "model_output" -> {
                        val txt = obj["text"]?.jsonPrimitive?.content
                        if (!txt.isNullOrBlank()) texts += txt
                        obj["parts"]?.jsonArray?.forEach { part ->
                            part.jsonObject["text"]?.jsonPrimitive?.content?.let { texts += it }
                        }
                    }
                }
            }

            return ComputerUseTurnResponse(
                interactionId = id,
                outputText = texts.joinToString("\n").takeIf { it.isNotBlank() },
                actionCalls = calls,
                promptInjectionBlocked = blocked
            )
        }

        private fun parseMobileArgs(obj: JsonObject): MobileActionArguments {
            val safetyObj = obj["safety_decision"]?.jsonObject
            val safetyDecision = safetyObj?.let { s ->
                val rawDecision = s["decision"]?.jsonPrimitive?.content?.lowercase().orEmpty()
                val type = when (rawDecision) {
                    "block" -> SafetyDecisionType.BLOCK
                    "require_confirmation" -> SafetyDecisionType.REQUIRE_CONFIRMATION
                    "requires_confirmation" -> SafetyDecisionType.REQUIRES_CONFIRMATION
                    else -> SafetyDecisionType.ALLOWED
                }
                SafetyDecision(
                    decision = type,
                    explanation = s["explanation"]?.jsonPrimitive?.content.orEmpty()
                )
            }
            return MobileActionArguments(
                intent = obj["intent"]?.jsonPrimitive?.content.orEmpty(),
                x = obj["x"].asIntOrNull(),
                y = obj["y"].asIntOrNull(),
                startX = obj["start_x"].asIntOrNull(),
                startY = obj["start_y"].asIntOrNull(),
                endX = obj["end_x"].asIntOrNull(),
                endY = obj["end_y"].asIntOrNull(),
                appName = obj["app_name"]?.jsonPrimitive?.content,
                text = obj["text"]?.jsonPrimitive?.content,
                pressEnter = obj["press_enter"]?.jsonPrimitive?.booleanOrNull ?: false,
                seconds = obj["seconds"].asIntOrNull(),
                key = obj["key"]?.jsonPrimitive?.content,
                elementId = obj["element_id"].asIntOrNull(),
                safetyDecision = safetyDecision
            )
        }

        private fun JsonElement?.asIntOrNull(): Int? =
            this?.jsonPrimitive?.intOrNull ?: this?.jsonPrimitive?.content?.toDoubleOrNull()?.toInt()

        private const val SYSTEM_INSTRUCTION =
            "You are Android Antigravity Omni operating an Android device in environment=mobile. " +
                "Always provide a concise user-facing `intent` for every UI action. " +
                "Never bypass sensitive banking, payment, or password screens without explicit confirmation."
    }
}
