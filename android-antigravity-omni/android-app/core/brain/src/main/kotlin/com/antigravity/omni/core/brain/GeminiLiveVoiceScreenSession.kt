package com.antigravity.omni.core.brain

import com.antigravity.omni.core.security.SecretVault
import io.ktor.client.HttpClient
import io.ktor.client.plugins.websocket.DefaultClientWebSocketSession
import io.ktor.client.plugins.websocket.webSocketSession
import io.ktor.websocket.Frame
import io.ktor.websocket.close
import io.ktor.websocket.readText
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.util.Base64

sealed interface LiveSessionEvent {
    data class AudioOutputChunk(val pcm24kBytes: ByteArray) : LiveSessionEvent
    data class InputTranscript(val text: String) : LiveSessionEvent
    data class OutputTranscript(val text: String) : LiveSessionEvent
    data class ToolCallRequested(val callId: String, val name: String, val args: JsonObject) : LiveSessionEvent
    data class InteractionStatusChanged(val status: String) : LiveSessionEvent
    data object Interrupted : LiveSessionEvent
    data class Error(val message: String) : LiveSessionEvent
}

/**
 * Gemini 4 Live (`gemini-4-live`) bidirectional voice + live screen frame streaming client
 * over WebSockets (`v1beta` BidiGenerateContent).
 *
 * - Input audio: 16kHz 16-bit mono PCM (`audio/pcm;rate=16000`) via `realtimeInput.audio`
 * - Input screen frames: JPEG via `realtimeInput.video` with Proactive Video enabled
 * - Output audio: 24kHz 16-bit mono PCM + live transcripts + interruption barge-in handling
 * - Non-blocking async function calling (`behavior: "NON_BLOCKING"`) for mid-execution steering
 */
class GeminiLiveVoiceScreenSession(
    private val httpClient: HttpClient,
    private val secretVault: SecretVault,
    private val modelId: String = "gemini-4-live"
) {
    private val json = Json { ignoreUnknownKeys = true }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    @Volatile
    private var wsSession: DefaultClientWebSocketSession? = null
    private var readerJob: Job? = null

    private val _connected = MutableStateFlow(false)
    val connected: StateFlow<Boolean> = _connected.asStateFlow()

    private val _events = MutableSharedFlow<LiveSessionEvent>(extraBufferCapacity = 64)
    val events: SharedFlow<LiveSessionEvent> = _events.asSharedFlow()

    suspend fun connect(
        secretKeyAlias: String = "gemini_api_key",
        systemInstruction: String = DEFAULT_LIVE_SYSTEM_PROMPT,
        voiceName: String = "Kore"
    ) {
        val apiKey = secretVault.getSecret(secretKeyAlias)
            ?: error("Missing Gemini API key in vault ('$secretKeyAlias')")
        val url = "wss://generativelanguage.googleapis.com/ws/" +
            "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key=$apiKey"

        val session = httpClient.webSocketSession(urlString = url)
        wsSession = session
        _connected.value = true

        val setupJson = buildSetupFrame(modelId, systemInstruction, voiceName)
        session.send(Frame.Text(setupJson.toString()))

        readerJob?.cancel()
        readerJob = scope.launch {
            try {
                for (frame in session.incoming) {
                    if (!isActive) break
                    if (frame is Frame.Text) {
                        handleServerJson(frame.readText())
                    }
                }
            } catch (t: Throwable) {
                _events.tryEmit(LiveSessionEvent.Error(t.message ?: "Live WebSocket closed"))
            } finally {
                _connected.value = false
            }
        }
    }

    suspend fun sendPcm16kAudioChunk(pcm16kBytes: ByteArray) {
        val b64 = Base64.getEncoder().encodeToString(pcm16kBytes)
        val msg = buildAudioRealtimeInput(b64)
        wsSession?.send(Frame.Text(msg.toString()))
    }

    suspend fun sendScreenJpegFrame(jpegBase64: String) {
        val msg = buildVideoRealtimeInput(jpegBase64)
        wsSession?.send(Frame.Text(msg.toString()))
    }

    suspend fun sendSteeringText(text: String) {
        val msg = buildTextRealtimeInput(text)
        wsSession?.send(Frame.Text(msg.toString()))
    }

    suspend fun sendToolResponse(callId: String, name: String, responseJson: JsonObject) {
        val payload = buildJsonObject {
            put("toolResponse", buildJsonObject {
                put("functionResponses", buildJsonArray {
                    add(buildJsonObject {
                        put("id", callId)
                        put("name", name)
                        put("response", responseJson)
                    })
                })
            })
        }
        wsSession?.send(Frame.Text(payload.toString()))
    }

    suspend fun disconnect() {
        readerJob?.cancel()
        runCatching { wsSession?.close() }
        wsSession = null
        _connected.value = false
    }

    internal fun handleServerJson(raw: String) {
        val root = runCatching { json.parseToJsonElement(raw).jsonObject }.getOrNull() ?: return

        root["serverContent"]?.jsonObject?.let { content ->
            if (content["interrupted"]?.jsonPrimitive?.booleanOrNull == true) {
                _events.tryEmit(LiveSessionEvent.Interrupted)
            }
            content["interactionStatus"]?.jsonPrimitive?.content?.let { status ->
                _events.tryEmit(LiveSessionEvent.InteractionStatusChanged(status))
            }
            content["inputTranscription"]?.jsonObject?.get("text")?.jsonPrimitive?.content?.let { txt ->
                if (txt.isNotBlank()) _events.tryEmit(LiveSessionEvent.InputTranscript(txt))
            }
            content["outputTranscription"]?.jsonObject?.get("text")?.jsonPrimitive?.content?.let { txt ->
                if (txt.isNotBlank()) _events.tryEmit(LiveSessionEvent.OutputTranscript(txt))
            }
            content["modelTurn"]?.jsonObject?.get("parts")?.jsonArray?.forEach { partEl ->
                val part = partEl.jsonObject
                part["inlineData"]?.jsonObject?.get("data")?.jsonPrimitive?.content?.let { b64 ->
                    runCatching { Base64.getDecoder().decode(b64) }.getOrNull()?.let { bytes ->
                        _events.tryEmit(LiveSessionEvent.AudioOutputChunk(bytes))
                    }
                }
                part["text"]?.jsonPrimitive?.content?.let { txt ->
                    if (txt.isNotBlank()) _events.tryEmit(LiveSessionEvent.OutputTranscript(txt))
                }
            }
        }

        root["toolCall"]?.jsonObject?.get("functionCalls")?.jsonArray?.forEach { fcEl ->
            val fc = fcEl.jsonObject
            val id = fc["id"]?.jsonPrimitive?.content.orEmpty()
            val name = fc["name"]?.jsonPrimitive?.content.orEmpty()
            val args = fc["args"]?.jsonObject ?: JsonObject(emptyMap())
            _events.tryEmit(LiveSessionEvent.ToolCallRequested(id, name, args))
        }
    }

    companion object {
        fun buildSetupFrame(
            modelId: String,
            systemInstruction: String,
            voiceName: String
        ): JsonObject = buildJsonObject {
            put("setup", buildJsonObject {
                put("model", "models/$modelId")
                put("generationConfig", buildJsonObject {
                    put("responseModalities", buildJsonArray { add(kotlinx.serialization.json.JsonPrimitive("AUDIO")) })
                    put("speechConfig", buildJsonObject {
                        put("voiceConfig", buildJsonObject {
                            put("prebuiltVoiceConfig", buildJsonObject {
                                put("voiceName", voiceName)
                            })
                        })
                    })
                    put("thinkingConfig", buildJsonObject {
                        put("thinkingLevel", "low")
                    })
                })
                put("proactivity", buildJsonObject {
                    put("proactiveVideo", true)
                })
                put("systemInstruction", buildJsonObject {
                    put("parts", buildJsonArray {
                        add(buildJsonObject { put("text", systemInstruction) })
                    })
                })
                put("tools", buildJsonArray {
                    add(buildJsonObject {
                        put("functionDeclarations", buildJsonArray {
                            add(buildJsonObject {
                                put("name", "dispatch_omni_mission")
                                put("description", "Dispatch or steer an autonomous Android coding or device-control mission.")
                                put("behavior", "NON_BLOCKING")
                                put("parameters", buildJsonObject {
                                    put("type", "object")
                                    put("properties", buildJsonObject {
                                        put("prompt", buildJsonObject { put("type", "string") })
                                        put("mode", buildJsonObject { put("type", "string") })
                                    })
                                    put("required", buildJsonArray { add(kotlinx.serialization.json.JsonPrimitive("prompt")) })
                                })
                            })
                        })
                    })
                })
            })
        }

        fun buildAudioRealtimeInput(pcm16kBase64: String): JsonObject = buildJsonObject {
            put("realtimeInput", buildJsonObject {
                put("audio", buildJsonObject {
                    put("mimeType", "audio/pcm;rate=16000")
                    put("data", pcm16kBase64)
                })
            })
        }

        fun buildVideoRealtimeInput(jpegBase64: String): JsonObject = buildJsonObject {
            put("realtimeInput", buildJsonObject {
                put("video", buildJsonObject {
                    put("mimeType", "image/jpeg")
                    put("data", jpegBase64)
                })
            })
        }

        fun buildTextRealtimeInput(text: String): JsonObject = buildJsonObject {
            put("realtimeInput", buildJsonObject {
                put("text", text)
            })
        }

        private const val DEFAULT_LIVE_SYSTEM_PROMPT =
            "You are Android Antigravity Omni Live. Watch the user's screen frames, converse concisely, " +
                "and invoke dispatch_omni_mission to execute coding fixes or Android device automations."
    }
}
