package com.antigravity.omni.core.runtime

import com.antigravity.omni.core.devicecontrol.DeviceToolRegistry
import com.antigravity.omni.core.model.DeviceToolCall
import com.antigravity.omni.core.model.McpJsonRpcError
import com.antigravity.omni.core.model.McpJsonRpcRequest
import com.antigravity.omni.core.model.McpJsonRpcResponse
import com.antigravity.omni.core.security.SecretVault
import io.ktor.client.HttpClient
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.contentType
import io.ktor.server.cio.CIO
import io.ktor.server.engine.EmbeddedServer
import io.ktor.server.engine.embeddedServer
import io.ktor.server.request.receiveText
import io.ktor.server.response.respondText
import io.ktor.server.routing.get
import io.ktor.server.routing.post
import io.ktor.server.routing.routing
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.security.MessageDigest
import java.util.UUID

/**
 * Native MCP Client consuming Streamable HTTP/SSE MCP servers and daemon-hosted stdio MCP servers.
 */
class OmniMcpClient(
    private val httpClient: HttpClient,
    private val sandboxClient: RemoteSandboxClient? = null
) {
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    suspend fun callStreamableHttp(
        serverUrl: String,
        method: String,
        params: JsonObject? = null,
        bearerToken: String? = null
    ): McpJsonRpcResponse {
        val req = McpJsonRpcRequest(
            id = "mcp-${UUID.randomUUID().toString().take(8)}",
            method = method,
            params = params
        )
        val resp = httpClient.post(serverUrl) {
            contentType(ContentType.Application.Json)
            header("Accept", "application/json, text/event-stream")
            if (!bearerToken.isNullOrBlank()) {
                header(HttpHeaders.Authorization, "Bearer $bearerToken")
            }
            setBody(json.encodeToString(req))
        }
        val body = resp.bodyAsText()
        // Support both plain JSON and SSE `data: {...}` frames
        val jsonPayload = if (body.trimStart().startsWith("data:")) {
            body.lineSequence()
                .firstOrNull { it.startsWith("data:") }
                ?.removePrefix("data:")
                ?.trim()
                .orEmpty()
        } else {
            body
        }
        return json.decodeFromString(jsonPayload)
    }

    suspend fun callDaemonStdio(
        serverId: String,
        method: String,
        params: JsonObject? = null,
        command: String? = null
    ): McpJsonRpcResponse {
        val client = sandboxClient ?: error("RemoteSandboxClient required for daemon stdio MCP")
        val reqObj = buildJsonObject {
            put("jsonrpc", "2.0")
            put("id", "mcp-${UUID.randomUUID().toString().take(8)}")
            put("method", method)
            if (params != null) put("params", params)
        }
        val raw = client.bridgeMcpStdio(serverId, reqObj, command)
        return json.decodeFromString(raw)
    }
}

/**
 * Authenticated Android Device MCP Server ("Phone-MCP"):
 * Exposes DeviceToolRegistry (all 22 Android tools) over Streamable HTTP JSON-RPC 2.0
 * so external desktop Antigravity, Claude, or Gemini clients can inspect and control the phone securely.
 */
class PhoneMcpServer(
    private val deviceTools: DeviceToolRegistry,
    private val secretVault: SecretVault,
    private val tokenAlias: String = "phone_mcp_bearer_token"
) {
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }
    private var server: EmbeddedServer<*, *>? = null

    fun start(host: String = "127.0.0.1", port: Int = 8788) {
        if (server != null) return
        val embedded = embeddedServer(CIO, host = host, port = port) {
            routing {
                get("/health") {
                    call.respondText(
                        """{"status":"ok","service":"antigravity-phone-mcp","tools":${deviceTools.listDescriptors().size}}""",
                        ContentType.Application.Json
                    )
                }
                post("/mcp") {
                    val expected = secretVault.getSecret(tokenAlias)
                    val authHeader = call.request.headers[HttpHeaders.Authorization].orEmpty()
                    val provided = authHeader.removePrefix("Bearer ").trim()
                    if (expected.isNullOrBlank() || !constantTimeEquals(expected, provided)) {
                        call.respondText(
                            json.encodeToString(
                                McpJsonRpcResponse(
                                    error = McpJsonRpcError(-32001, "Unauthorized Phone-MCP bearer token")
                                )
                            ),
                            ContentType.Application.Json,
                            HttpStatusCode.Unauthorized
                        )
                        return@post
                    }

                    val body = call.receiveText()
                    val response = handleJsonRpc(body)
                    call.respondText(
                        json.encodeToString(response),
                        ContentType.Application.Json,
                        HttpStatusCode.OK
                    )
                }
            }
        }
        embedded.start(wait = false)
        server = embedded
    }

    fun stop() {
        server?.stop(gracePeriodMillis = 200L, timeoutMillis = 1000L)
        server = null
    }

    suspend fun handleJsonRpc(rawJson: String): McpJsonRpcResponse {
        val req = runCatching { json.decodeFromString<McpJsonRpcRequest>(rawJson) }.getOrElse {
            return McpJsonRpcResponse(error = McpJsonRpcError(-32700, "Parse error: ${it.message}"))
        }
        return when (req.method) {
            "initialize" -> McpJsonRpcResponse(
                id = req.id,
                result = buildJsonObject {
                    put("protocolVersion", "2025-06-18")
                    put("serverInfo", buildJsonObject {
                        put("name", "android-antigravity-omni-phone-mcp")
                        put("version", "1.0.0")
                    })
                    put("capabilities", buildJsonObject {
                        put("tools", buildJsonObject { put("listChanged", false) })
                    })
                }
            )

            "ping" -> McpJsonRpcResponse(id = req.id, result = buildJsonObject { put("pong", true) })

            "tools/list" -> McpJsonRpcResponse(
                id = req.id,
                result = buildJsonObject {
                    put("tools", buildJsonArray {
                        for (desc in deviceTools.listDescriptors()) {
                            add(buildJsonObject {
                                put("name", desc.name)
                                put("description", desc.description)
                                put("riskTier", desc.riskTier.name)
                                put("inputSchema", desc.inputSchema)
                            })
                        }
                    })
                }
            )

            "tools/call" -> {
                val params = req.params ?: return McpJsonRpcResponse(
                    id = req.id,
                    error = McpJsonRpcError(-32602, "Missing params for tools/call")
                )
                val toolName = params["name"]?.jsonPrimitive?.content ?: return McpJsonRpcResponse(
                    id = req.id,
                    error = McpJsonRpcError(-32602, "Missing tool name")
                )
                val argsMap = params["arguments"]?.jsonObject
                    ?.mapValues { (_, v) -> v.jsonPrimitive.content }
                    .orEmpty()
                val displayId = argsMap["display_id"]?.toIntOrNull()
                val intent = argsMap["intent"] ?: "External MCP call: $toolName"

                val result = deviceTools.invoke(
                    call = DeviceToolCall(
                        callId = req.id ?: "mcp-call",
                        toolName = toolName,
                        arguments = argsMap,
                        displayId = displayId,
                        intent = intent
                    ),
                    missionId = "external-mcp"
                )
                McpJsonRpcResponse(
                    id = req.id,
                    result = buildJsonObject {
                        put("isError", !result.success)
                        put("content", buildJsonArray {
                            add(buildJsonObject {
                                put("type", "text")
                                put("text", if (result.success) result.output else (result.error ?: "Tool failed"))
                            })
                        })
                    }
                )
            }

            else -> McpJsonRpcResponse(
                id = req.id,
                error = McpJsonRpcError(-32601, "Method not found: ${req.method}")
            )
        }
    }

    companion object {
        fun constantTimeEquals(a: String, b: String): Boolean =
            MessageDigest.isEqual(a.toByteArray(Charsets.UTF_8), b.toByteArray(Charsets.UTF_8))
    }
}
