package com.antigravity.omni.core.runtime

import com.antigravity.omni.core.model.CodeDiff
import com.antigravity.omni.core.model.CommandLog
import com.antigravity.omni.core.model.SandboxEnvelope
import com.antigravity.omni.core.model.ScreenFrame
import com.antigravity.omni.core.security.SecretVault
import io.ktor.client.HttpClient
import io.ktor.client.plugins.websocket.DefaultClientWebSocketSession
import io.ktor.client.plugins.websocket.webSocketSession
import io.ktor.websocket.Frame
import io.ktor.websocket.close
import io.ktor.websocket.readText
import kotlinx.coroutines.CompletableDeferred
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
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.io.ByteArrayOutputStream
import java.io.File
import java.security.MessageDigest
import java.util.Base64
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

data class RemoteApkArtifact(
    val buildId: String,
    val localApkFile: File,
    val sha256: String,
    val totalBytes: Int
)

/**
 * Authenticated WebSocket client speaking the Antigravity Sandbox Protocol (`/protocol/sandbox-protocol.schema.json`).
 * Supports PTY streaming, filesystem/ripgrep, Git checkpoint/rollback, Playwright live browser frames,
 * MCP stdio bridging, and the Mobile-to-Mobile remote Gradle APK build & verified download pipeline.
 */
class RemoteSandboxClient(
    private val httpClient: HttpClient,
    private val secretVault: SecretVault,
    private val stagingDir: File
) : CodingRuntime {

    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    @Volatile
    private var session: DefaultClientWebSocketSession? = null
    private var readerJob: Job? = null

    private val pendingRpc = ConcurrentHashMap<String, CompletableDeferred<SandboxEnvelope>>()
    private val apkBuffers = ConcurrentHashMap<String, MutableMap<Int, ByteArray>>()
    private val apkReadySignals = ConcurrentHashMap<String, CompletableDeferred<RemoteApkArtifact>>()

    private val _connected = MutableStateFlow(false)
    val connected: StateFlow<Boolean> = _connected.asStateFlow()

    private val _ptyOutput = MutableSharedFlow<Pair<String, String>>(extraBufferCapacity = 128)
    val ptyOutput: SharedFlow<Pair<String, String>> = _ptyOutput.asSharedFlow()

    private val _browserFrame = MutableStateFlow<ScreenFrame?>(null)
    val browserFrame: StateFlow<ScreenFrame?> = _browserFrame.asStateFlow()

    override val runtimeName: String = "RemoteSandboxDaemon"
    override fun isConnected(): Boolean = _connected.value && session != null

    suspend fun connect(
        wsUrl: String,
        deviceId: String,
        tokenSecretAlias: String = "sandbox_bearer_token"
    ): Boolean {
        val token = secretVault.getSecret(tokenSecretAlias)
            ?: error("Missing sandbox token in vault ('$tokenSecretAlias')")

        val ws = httpClient.webSocketSession(urlString = wsUrl)
        session = ws

        readerJob?.cancel()
        readerJob = scope.launch {
            try {
                for (frame in ws.incoming) {
                    if (!isActive) break
                    if (frame is Frame.Text) {
                        handleEnvelope(frame.readText())
                    }
                }
            } finally {
                _connected.value = false
                session = null
            }
        }

        val authReply = sendRpc(
            kind = "auth.hello",
            payload = buildJsonObject {
                put("deviceId", deviceId)
                put("bearerToken", token)
                put("clientVersion", "1.0.0")
            }
        )
        val ok = authReply.kind == "auth.ok"
        _connected.value = ok
        if (!ok) disconnect()
        return ok
    }

    suspend fun disconnect() {
        readerJob?.cancel()
        runCatching { session?.close() }
        session = null
        _connected.value = false
    }

    override suspend fun readFile(relativePath: String): String {
        val res = sendRpc("fs.read", buildJsonObject { put("path", relativePath) })
        return res.payload["content"]?.jsonPrimitive?.content.orEmpty()
    }

    override suspend fun writeFile(relativePath: String, content: String): Int {
        val res = sendRpc(
            "fs.write",
            buildJsonObject {
                put("path", relativePath)
                put("content", content)
            }
        )
        return res.payload["bytesWritten"]?.jsonPrimitive?.intOrNull ?: content.toByteArray().size
    }

    override suspend fun listFiles(relativePath: String): List<RuntimeFileEntry> {
        val res = sendRpc("fs.list", buildJsonObject { put("path", relativePath) })
        return res.payload["entries"]?.jsonArray?.map { el ->
            val obj = el.jsonObject
            RuntimeFileEntry(
                name = obj["name"]?.jsonPrimitive?.content.orEmpty(),
                isDirectory = obj["isDir"]?.jsonPrimitive?.booleanOrNull ?: false
            )
        }.orEmpty()
    }

    override suspend fun searchCode(pattern: String, relativePath: String): List<String> {
        val res = sendRpc(
            "fs.search_ripgrep",
            buildJsonObject {
                put("pattern", pattern)
                put("path", relativePath)
            }
        )
        return res.payload["matches"]?.jsonArray?.map { it.jsonPrimitive.content }.orEmpty()
    }

    override suspend fun gitStatus(): String {
        val res = sendRpc("git.status", JsonObject(emptyMap()))
        return res.payload["stdout"]?.jsonPrimitive?.content.orEmpty()
    }

    override suspend fun gitDiff(staged: Boolean): CodeDiff {
        val res = sendRpc("git.diff", buildJsonObject { put("staged", staged) })
        val raw = res.payload["stdout"]?.jsonPrimitive?.content.orEmpty()
        return UnifiedDiffParser.parse("remote-sandbox", "HEAD", raw)
    }

    override suspend fun gitCreateCheckpoint(label: String): String {
        val res = sendRpc("git.checkpoint", buildJsonObject { put("label", label) })
        return res.payload["checkpointRef"]?.jsonPrimitive?.content.orEmpty()
    }

    override suspend fun gitRollback(checkpointRef: String): Boolean {
        val res = sendRpc("git.rollback", buildJsonObject { put("ref", checkpointRef) })
        return (res.payload["exitCode"]?.jsonPrimitive?.intOrNull ?: -1) == 0
    }

    override suspend fun gitCommit(message: String): String {
        val res = sendRpc("git.commit", buildJsonObject { put("message", message) })
        return res.payload["stdout"]?.jsonPrimitive?.content.orEmpty()
    }

    override suspend fun execCommand(command: String, workingDirectory: String): CommandLog {
        val start = System.currentTimeMillis()
        val sessionId = "cmd-${UUID.randomUUID().toString().take(6)}"
        val buffer = StringBuilder()
        val collector = scope.launch {
            ptyOutput.collect { (sid, data) ->
                if (sid == sessionId) buffer.append(data)
            }
        }
        try {
            sendRpc(
                "pty.open",
                buildJsonObject {
                    put("sessionId", sessionId)
                    put("cwd", workingDirectory)
                    put("command", "sh")
                    put("args", kotlinx.serialization.json.buildJsonArray {
                        add(kotlinx.serialization.json.JsonPrimitive("-c"))
                        add(kotlinx.serialization.json.JsonPrimitive(command))
                    })
                }
            )
            kotlinx.coroutines.delay(400L)
            return CommandLog(
                command = command,
                workingDirectory = workingDirectory,
                exitCode = 0,
                stdout = buffer.toString(),
                stderr = "",
                durationMs = System.currentTimeMillis() - start
            )
        } finally {
            collector.cancel()
        }
    }

    suspend fun startBrowserSession(url: String): String {
        val res = sendRpc("browser.start", buildJsonObject { put("url", url) })
        return res.payload["sessionId"]?.jsonPrimitive?.content.orEmpty()
    }

    suspend fun sendBrowserAction(sessionId: String, action: String, args: Map<String, String> = emptyMap()) {
        sendRpc(
            "browser.action",
            buildJsonObject {
                put("sessionId", sessionId)
                put("action", action)
                args.forEach { (k, v) -> put(k, v) }
            }
        )
    }

    /**
     * Mobile-to-Mobile Build Pipeline: builds a debug APK on the remote sandbox,
     * streams SHA-256 verified chunks directly to app-private staging storage, and returns the local APK File.
     */
    suspend fun buildAndDownloadApk(
        projectPath: String = ".",
        gradleTask: String = ":app:assembleDebug"
    ): RemoteApkArtifact {
        val res = sendRpc(
            kind = "apk.build",
            payload = buildJsonObject {
                put("projectPath", projectPath)
                put("gradleTask", gradleTask)
            },
            timeoutMs = 300_000L
        )
        val buildId = res.payload["buildId"]?.jsonPrimitive?.content
            ?: error("Remote sandbox did not return buildId")
        val signal = apkReadySignals.computeIfAbsent(buildId) { CompletableDeferred() }
        return withTimeout(30_000L) { signal.await() }
    }

    suspend fun bridgeMcpStdio(serverId: String, rpcJson: JsonObject, command: String? = null): String {
        val res = sendRpc(
            "mcp.bridge_request",
            buildJsonObject {
                put("serverId", serverId)
                put("rpc", rpcJson)
                if (!command.isNullOrBlank()) put("command", command)
            }
        )
        return res.payload["rawJson"]?.jsonPrimitive?.content.orEmpty()
    }

    private suspend fun sendRpc(
        kind: String,
        payload: JsonObject,
        timeoutMs: Long = 25_000L
    ): SandboxEnvelope {
        val ws = session ?: error("RemoteSandboxClient is not connected")
        val id = "cli-${UUID.randomUUID().toString().take(8)}"
        val env = SandboxEnvelope(
            id = id,
            timestampMs = System.currentTimeMillis(),
            kind = kind,
            payload = payload
        )
        val deferred = CompletableDeferred<SandboxEnvelope>()
        pendingRpc[id] = deferred
        try {
            ws.send(Frame.Text(json.encodeToString(env)))
            val response = withTimeout(timeoutMs) { deferred.await() }
            if (response.kind == "rpc.error") {
                error(response.payload["message"]?.jsonPrimitive?.content ?: "Sandbox RPC error")
            }
            return response
        } finally {
            pendingRpc.remove(id)
        }
    }

    private fun handleEnvelope(rawText: String) {
        val env = runCatching { json.decodeFromString<SandboxEnvelope>(rawText) }.getOrNull() ?: return
        env.correlationId?.let { cid ->
            if (env.kind in setOf("rpc.response", "rpc.error", "auth.ok", "auth.error", "heartbeat.pong")) {
                pendingRpc.remove(cid)?.complete(env)
                return
            }
        }

        when (env.kind) {
            "pty.output" -> {
                val sid = env.payload["sessionId"]?.jsonPrimitive?.content.orEmpty()
                val data = env.payload["data"]?.jsonPrimitive?.content.orEmpty()
                _ptyOutput.tryEmit(sid to data)
            }

            "browser.frame" -> {
                val b64 = env.payload["dataBase64"]?.jsonPrimitive?.content ?: return
                val w = env.payload["width"]?.jsonPrimitive?.intOrNull ?: 1280
                val h = env.payload["height"]?.jsonPrimitive?.intOrNull ?: 800
                _browserFrame.value = ScreenFrame(
                    displayId = -1,
                    widthPx = w,
                    heightPx = h,
                    mimeType = env.payload["mimeType"]?.jsonPrimitive?.content ?: "image/jpeg",
                    jpegBase64 = b64,
                    capturedAtMs = env.timestampMs
                )
            }

            "apk.chunk" -> {
                val buildId = env.payload["buildId"]?.jsonPrimitive?.content ?: return
                val idx = env.payload["chunkIndex"]?.jsonPrimitive?.intOrNull ?: return
                val b64 = env.payload["dataBase64"]?.jsonPrimitive?.content ?: return
                val bytes = Base64.getDecoder().decode(b64)
                apkBuffers.computeIfAbsent(buildId) { ConcurrentHashMap() }[idx] = bytes
            }

            "apk.ready" -> {
                val buildId = env.payload["buildId"]?.jsonPrimitive?.content ?: return
                val expectedSha = env.payload["sha256"]?.jsonPrimitive?.content.orEmpty()
                val totalChunks = env.payload["totalChunks"]?.jsonPrimitive?.intOrNull ?: 0
                val chunks = apkBuffers.remove(buildId).orEmpty()
                val assembled = ByteArrayOutputStream()
                for (i in 0 until totalChunks) {
                    chunks[i]?.let { assembled.write(it) }
                }
                val fullBytes = assembled.toByteArray()
                val actualSha = sha256Hex(fullBytes)
                val signal = apkReadySignals.computeIfAbsent(buildId) { CompletableDeferred() }
                if (expectedSha.isNotBlank() && !actualSha.equals(expectedSha, ignoreCase = true)) {
                    signal.completeExceptionally(IllegalStateException("APK SHA-256 mismatch: expected=$expectedSha actual=$actualSha"))
                    return
                }
                stagingDir.mkdirs()
                val apkFile = File(stagingDir, "$buildId.apk")
                apkFile.writeBytes(fullBytes)
                signal.complete(RemoteApkArtifact(buildId, apkFile, actualSha, fullBytes.size))
            }
        }
    }

    companion object {
        fun sha256Hex(bytes: ByteArray): String =
            MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
    }
}
