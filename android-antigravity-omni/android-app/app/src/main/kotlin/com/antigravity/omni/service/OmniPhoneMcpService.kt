package com.antigravity.omni.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import com.antigravity.omni.OmniRuntimeActivity
import com.antigravity.omni.core.devicecontrol.DeviceToolRegistry
import com.antigravity.omni.core.devicecontrol.TieredDeviceActuatorRouter
import com.antigravity.omni.core.devicecontrol.accessibility.AccessibilityDeviceActuator
import com.antigravity.omni.core.devicecontrol.accessibility.AccessibilityServiceBridge
import com.antigravity.omni.core.devicecontrol.accessibility.MediaProjectionCaptureFallback
import com.antigravity.omni.core.devicecontrol.notification.NotificationBridge
import com.antigravity.omni.core.devicecontrol.shizuku.ShizukuDeviceActuator
import com.antigravity.omni.core.devicecontrol.shizuku.ShizukuShellBridge
import com.antigravity.omni.core.devicecontrol.shizuku.VirtualDisplaySessionManager
import com.antigravity.omni.core.model.ActionRiskTier
import com.antigravity.omni.core.model.ActuatorBackend
import com.antigravity.omni.core.model.ApprovalRequest
import com.antigravity.omni.core.model.ApprovalResolution
import com.antigravity.omni.core.model.DeviceToolCall
import com.antigravity.omni.core.model.KillSwitchTrigger
import com.antigravity.omni.core.security.ActionRiskClassifier
import com.antigravity.omni.core.security.AndroidKeystoreSecretVault
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.PiiSecretRedactor
import com.antigravity.omni.core.security.SensitiveAppShield
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/**
 * Shared process-wide runtime holding the security engines, tiered device actuator router,
 * DeviceToolRegistry (26 Android automation tools), and Keystore-backed Phone-MCP token.
 */
object OmniDeviceRuntime {
    const val MCP_PORT = 8788
    const val TOKEN_ALIAS = "phone_mcp_bearer_token"
    const val GEMINI_KEY_ALIAS = "gemini_api_key"

    val shield = SensitiveAppShield()
    val riskClassifier = ActionRiskClassifier(shield)
    val redactor = PiiSecretRedactor()
    val killSwitch = HardwareKillSwitch()
    val approvalGate = ApprovalGateCoordinator()

    @Volatile
    private var initialized = false

    lateinit var vault: AndroidKeystoreSecretVault
        private set
    lateinit var shizukuShell: ShizukuShellBridge
        private set
    lateinit var virtualDisplays: VirtualDisplaySessionManager
        private set
    lateinit var router: TieredDeviceActuatorRouter
        private set
    lateinit var toolRegistry: DeviceToolRegistry
        private set

    private val _mcpRunning = MutableStateFlow(false)
    val mcpRunning: StateFlow<Boolean> = _mcpRunning.asStateFlow()

    private val _mcpRequests = MutableStateFlow(0)
    val mcpRequests: StateFlow<Int> = _mcpRequests.asStateFlow()

    private val _lastToolSummary = MutableStateFlow("Idle")
    val lastToolSummary: StateFlow<String> = _lastToolSummary.asStateFlow()

    fun ensureInit(context: Context) {
        if (initialized) return
        synchronized(this) {
            if (initialized) return
            val appCtx = context.applicationContext
            vault = AndroidKeystoreSecretVault(appCtx)
            if (vault.getSecret(TOKEN_ALIAS).isNullOrBlank()) {
                vault.putSecret(TOKEN_ALIAS, generateToken())
            }
            shizukuShell = ShizukuShellBridge()
            virtualDisplays = VirtualDisplaySessionManager(appCtx, shizukuShell)
            val shizukuActuator = ShizukuDeviceActuator(appCtx, shizukuShell, virtualDisplays, shield, redactor)
            val a11yActuator = AccessibilityDeviceActuator(appCtx, MediaProjectionCaptureFallback(), shield, redactor)
            router = TieredDeviceActuatorRouter(shizukuActuator, a11yActuator)
            toolRegistry = DeviceToolRegistry(
                context = appCtx,
                router = router,
                riskClassifier = riskClassifier,
                approvalGate = approvalGate,
                killSwitch = killSwitch,
                redactor = redactor
            )
            AccessibilityServiceBridge.attachKillSwitch(killSwitch)
            OmniRawCapVpnService.installBridgeHandlers(appCtx)
            killSwitch.registerAbortHook {
                router.emergencyCancelAll()
                approvalGate.haltAllPending("Emergency kill-switch activated")
            }
            initialized = true
        }
    }

    fun getOrCreateToken(context: Context): String {
        ensureInit(context)
        val existing = vault.getSecret(TOKEN_ALIAS)
        if (!existing.isNullOrBlank()) return existing
        val fresh = generateToken()
        vault.putSecret(TOKEN_ALIAS, fresh)
        return fresh
    }

    fun rotateToken(context: Context): String {
        ensureInit(context)
        val fresh = generateToken()
        vault.putSecret(TOKEN_ALIAS, fresh)
        return fresh
    }

    fun setCustomToken(context: Context, token: String) {
        ensureInit(context)
        val clean = token.trim()
        require(clean.length >= 8) { "Token must be at least 8 characters" }
        vault.putSecret(TOKEN_ALIAS, clean)
    }

    fun activeBackend(): ActuatorBackend =
        if (initialized) router.activeBackend() else ActuatorBackend.UNAVAILABLE

    fun isShizukuAuthorized(): Boolean =
        if (initialized) runCatching { shizukuShell.isShizukuAuthorized() }.getOrDefault(false) else false

    internal fun setMcpRunning(running: Boolean) {
        _mcpRunning.value = running
    }

    internal fun recordToolCall(summary: String) {
        _mcpRequests.value = _mcpRequests.value + 1
        _lastToolSummary.value = summary
    }

    private fun generateToken(): String {
        val bytes = ByteArray(18)
        SecureRandom().nextBytes(bytes)
        return "omni_" + bytes.joinToString("") { "%02x".format(it) }
    }
}

/**
 * Foreground Service hosting the authenticated Phone-MCP HTTP/1.1 JSON-RPC 2.0 server
 * on 127.0.0.1:8788 so VSCodroid / Antigravity can control installed Android apps reliably
 * even while VSCodroid is in the foreground.
 */
class OmniPhoneMcpService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var serverSocket: ServerSocket? = null
    private var acceptThread: Thread? = null
    private var workers: ExecutorService? = null

    @Volatile
    private var running = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        OmniDeviceRuntime.ensureInit(this)
        ensureNotificationChannels()
        observePendingApprovals()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopServer()
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_HALT -> {
                OmniDeviceRuntime.killSwitch.triggerHalt(KillSwitchTrigger.NOTIFICATION_HALT_ACTION, "User tapped Notification HALT")
                updateStatusNotification()
            }
            ACTION_APPROVE -> {
                val reqId = intent.getStringExtra(EXTRA_REQUEST_ID).orEmpty()
                if (reqId.isNotEmpty()) {
                    OmniDeviceRuntime.approvalGate.resolve(reqId, ApprovalResolution.APPROVED, "Approved from notification")
                    cancelApprovalNotification(reqId)
                }
            }
            ACTION_DENY -> {
                val reqId = intent.getStringExtra(EXTRA_REQUEST_ID).orEmpty()
                if (reqId.isNotEmpty()) {
                    OmniDeviceRuntime.approvalGate.resolve(reqId, ApprovalResolution.DENIED, "Denied from notification")
                    cancelApprovalNotification(reqId)
                }
            }
        }

        val notif = buildStatusNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_STATUS_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NOTIF_STATUS_ID, notif)
        }
        startServerIfNeeded()
        return START_STICKY
    }

    override fun onDestroy() {
        stopServer()
        super.onDestroy()
    }

    private fun observePendingApprovals() {
        scope.launch {
            var seen = emptySet<String>()
            OmniDeviceRuntime.approvalGate.pendingRequests.collect { list ->
                val currentIds = list.map { it.id }.toSet()
                for (req in list) {
                    if (req.id !in seen) {
                        postApprovalNotification(req)
                    }
                }
                for (oldId in seen - currentIds) {
                    cancelApprovalNotification(oldId)
                }
                seen = currentIds
            }
        }
    }

    private fun startServerIfNeeded() {
        if (running) return
        running = true
        workers = Executors.newCachedThreadPool()
        val t = Thread({
            try {
                val ss = ServerSocket().apply {
                    reuseAddress = true
                    bind(InetSocketAddress(InetAddress.getByName("127.0.0.1"), OmniDeviceRuntime.MCP_PORT), 32)
                }
                serverSocket = ss
                OmniDeviceRuntime.setMcpRunning(true)
                while (running && !ss.isClosed) {
                    val client = runCatching { ss.accept() }.getOrNull() ?: break
                    workers?.execute { handleClient(client) }
                }
            } catch (t: Throwable) {
                OmniDeviceRuntime.recordToolCall("Server error: ${t.message}")
            } finally {
                OmniDeviceRuntime.setMcpRunning(false)
            }
        }, "OmniPhoneMcpAccept")
        t.isDaemon = true
        t.start()
        acceptThread = t
    }

    private fun stopServer() {
        running = false
        OmniDeviceRuntime.setMcpRunning(false)
        runCatching { serverSocket?.close() }
        serverSocket = null
        workers?.shutdownNow()
        workers = null
    }

    private fun handleClient(socket: Socket) {
        socket.use { sock ->
            sock.soTimeout = 20_000
            runCatching { sock.tcpNoDelay = true }
            val input = BufferedInputStream(sock.getInputStream())
            val output = sock.getOutputStream()

            val headerBytes = readUntilHeaderEnd(input) ?: return
            val headerText = String(headerBytes, Charsets.ISO_8859_1)
            val lines = headerText.split("\r\n")
            val requestLine = lines.firstOrNull().orEmpty()
            val parts = requestLine.split(" ")
            if (parts.size < 2) {
                writeHttpResponse(output, 400, """{"error":"Bad request"}""")
                return
            }
            val method = parts[0].uppercase()
            val path = parts[1].substringBefore("?")

            val headers = mutableMapOf<String, String>()
            for (i in 1 until lines.size) {
                val line = lines[i]
                val colon = line.indexOf(':')
                if (colon > 0) {
                    headers[line.substring(0, colon).trim().lowercase()] = line.substring(colon + 1).trim()
                }
            }

            val te = headers["transfer-encoding"].orEmpty().lowercase()
            val contentLength = headers["content-length"]?.toIntOrNull()?.coerceIn(0, 4 * 1024 * 1024) ?: 0
            val bodyBytes = when {
                te.contains("chunked") -> readChunkedBody(input)
                contentLength > 0 -> readExactBytes(input, contentLength)
                else -> ByteArray(0)
            }
            val bodyStr = String(bodyBytes, Charsets.UTF_8)

            if (method == "GET" && path == "/health") {
                val pm = getSystemService(Context.POWER_SERVICE) as? android.os.PowerManager
                val batteryUnrestricted = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && pm != null) {
                    pm.isIgnoringBatteryOptimizations(packageName)
                } else true
                val info = JSONObject().apply {
                    put("status", "ok")
                    put("service", "antigravity-phone-mcp")
                    put("version", "1.6.0")
                    put("tools", OmniDeviceRuntime.toolRegistry.listDescriptors().size)
                    put("backend", OmniDeviceRuntime.activeBackend().name)
                    put("accessibilityConnected", AccessibilityServiceBridge.connected.value)
                    put("notificationsConnected", NotificationBridge.connected.value)
                    put("shizukuAuthorized", OmniDeviceRuntime.isShizukuAuthorized())
                    put("batteryUnrestricted", batteryUnrestricted)
                    put("halted", OmniDeviceRuntime.killSwitch.isHaltedNow())
                }
                writeHttpResponse(output, 200, info.toString())
                return
            }

            if (method == "POST" && path == "/mcp") {
                val expected = OmniDeviceRuntime.vault.getSecret(OmniDeviceRuntime.TOKEN_ALIAS).orEmpty()
                val auth = headers["authorization"].orEmpty()
                val provided = if (auth.startsWith("Bearer ", ignoreCase = true)) auth.substring(7).trim() else ""
                if (expected.isBlank() || !constantTimeEquals(expected, provided)) {
                    val err = JSONObject().apply {
                        put("jsonrpc", "2.0")
                        put("error", JSONObject().apply {
                            put("code", -32001)
                            put("message", "Unauthorized Phone-MCP bearer token")
                        })
                    }
                    writeHttpResponse(output, 401, err.toString())
                    return
                }

                val respJson = handleJsonRpc(bodyStr)
                writeHttpResponse(output, 200, respJson.toString())
                return
            }

            writeHttpResponse(output, 404, """{"error":"Not found"}""")
        }
    }

    private fun handleJsonRpc(rawJson: String): JSONObject {
        val req = runCatching { JSONObject(rawJson) }.getOrElse {
            return rpcError(null, -32700, "Parse error: ${it.message}")
        }
        val id = req.opt("id")
        val method = req.optString("method", "")
        val params = req.optJSONObject("params")

        return when (method) {
            "initialize" -> rpcResult(id, JSONObject().apply {
                put("protocolVersion", "2025-06-18")
                put("serverInfo", JSONObject().apply {
                    put("name", "android-antigravity-omni-phone-mcp")
                    put("version", "1.1.0")
                })
                put("capabilities", JSONObject().apply {
                    put("tools", JSONObject().apply { put("listChanged", false) })
                })
            })

            "notifications/initialized", "notifications/cancelled" -> rpcResult(id, JSONObject())

            "ping" -> rpcResult(id, JSONObject().apply { put("pong", true) })

            "tools/list" -> {
                val toolsArr = JSONArray()
                for (desc in OmniDeviceRuntime.toolRegistry.listDescriptors()) {
                    toolsArr.put(JSONObject().apply {
                        put("name", desc.name)
                        put("description", desc.description)
                        put("riskTier", desc.riskTier.name)
                        put("inputSchema", JSONObject(desc.inputSchema.toString()))
                    })
                }
                rpcResult(id, JSONObject().apply { put("tools", toolsArr) })
            }

            "tools/call" -> {
                if (params == null) return rpcError(id, -32602, "Missing params")
                val toolName = params.optString("name", "").trim()
                if (toolName.isEmpty()) return rpcError(id, -32602, "Missing tool name")

                val argsObj = params.optJSONObject("arguments") ?: JSONObject()
                val argsMap = mutableMapOf<String, String>()
                val keys = argsObj.keys()
                while (keys.hasNext()) {
                    val k = keys.next()
                    val v = argsObj.opt(k)
                    if (v != null && v !== JSONObject.NULL) {
                        argsMap[k] = v.toString()
                    }
                }
                val displayId = argsMap["display_id"]?.toIntOrNull()
                val intent = argsMap["intent"] ?: "Workstation Phone-MCP: $toolName"

                val result = runBlocking {
                    OmniDeviceRuntime.toolRegistry.invoke(
                        call = DeviceToolCall(
                            callId = id?.toString() ?: "mcp-call",
                            toolName = toolName,
                            arguments = argsMap,
                            displayId = displayId,
                            intent = intent
                        ),
                        missionId = "workstation-mcp"
                    )
                }

                OmniDeviceRuntime.recordToolCall("$toolName -> ${if (result.success) "OK" else "ERR"}")
                updateStatusNotification()

                val contentArr = JSONArray().apply {
                    put(JSONObject().apply {
                        put("type", "text")
                        put("text", if (result.success) result.output else (result.error ?: "Tool failed"))
                    })
                    val wantFrame = argsMap["include_frame"]?.equals("false", ignoreCase = true) != true
                    val frame = result.frame
                    if (frame != null && wantFrame) {
                        put(JSONObject().apply {
                            put("type", "image")
                            put("mimeType", frame.mimeType)
                            put("data", frame.jpegBase64)
                        })
                    }
                }

                rpcResult(id, JSONObject().apply {
                    put("isError", !result.success)
                    put("content", contentArr)
                })
            }

            else -> rpcError(id, -32601, "Method not found: $method")
        }
    }

    private fun rpcResult(id: Any?, result: JSONObject): JSONObject = JSONObject().apply {
        put("jsonrpc", "2.0")
        if (id != null && id !== JSONObject.NULL) put("id", id) else put("id", JSONObject.NULL)
        put("result", result)
    }

    private fun rpcError(id: Any?, code: Int, message: String): JSONObject = JSONObject().apply {
        put("jsonrpc", "2.0")
        if (id != null && id !== JSONObject.NULL) put("id", id) else put("id", JSONObject.NULL)
        put("error", JSONObject().apply {
            put("code", code)
            put("message", message)
        })
    }

    private fun ensureNotificationChannels() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_STATUS, "Phone-MCP Bridge", NotificationManager.IMPORTANCE_LOW)
        )
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_APPROVALS, "Action Approval Prompts", NotificationManager.IMPORTANCE_HIGH)
        )
    }

    private fun buildStatusNotification(): Notification {
        val openIntent = Intent(this, OmniRuntimeActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val openPi = PendingIntent.getActivity(this, 1, openIntent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        val haltIntent = Intent(this, OmniPhoneMcpService::class.java).setAction(ACTION_HALT)
        val haltPi = PendingIntent.getService(this, 2, haltIntent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        val backend = OmniDeviceRuntime.activeBackend().name
        val halted = if (OmniDeviceRuntime.killSwitch.isHaltedNow()) " [HALTED]" else ""
        val text = "127.0.0.1:${OmniDeviceRuntime.MCP_PORT} • $backend • ${OmniDeviceRuntime.mcpRequests.value} calls$halted"

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_STATUS)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        return builder
            .setSmallIcon(android.R.drawable.ic_menu_manage)
            .setContentTitle("Antigravity Phone-MCP Active")
            .setContentText(text)
            .setContentIntent(openPi)
            .addAction(Notification.Action.Builder(null, "HALT", haltPi).build())
            .setOngoing(true)
            .build()
    }

    private fun updateStatusNotification() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(NOTIF_STATUS_ID, buildStatusNotification())
    }

    private fun postApprovalNotification(req: ApprovalRequest) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val codeBase = req.id.hashCode() and 0x0FFFFFFF

        val approveIntent = Intent(this, OmniPhoneMcpService::class.java)
            .setAction(ACTION_APPROVE)
            .putExtra(EXTRA_REQUEST_ID, req.id)
        val approvePi = PendingIntent.getService(this, codeBase + 1, approveIntent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        val denyIntent = Intent(this, OmniPhoneMcpService::class.java)
            .setAction(ACTION_DENY)
            .putExtra(EXTRA_REQUEST_ID, req.id)
        val denyPi = PendingIntent.getService(this, codeBase + 2, denyIntent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_APPROVALS)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        val notif = builder
            .setSmallIcon(android.R.drawable.ic_dialog_alert)
            .setContentTitle("Approve ${req.actionName} (${req.riskAssessment.tier.name})?")
            .setContentText(req.intent)
            .addAction(Notification.Action.Builder(null, "Approve", approvePi).build())
            .addAction(Notification.Action.Builder(null, "Deny", denyPi).build())
            .setAutoCancel(true)
            .build()
        nm.notify(NOTIF_APPROVAL_BASE + (req.id.hashCode() and 0xFF), notif)
    }

    private fun cancelApprovalNotification(reqId: String) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.cancel(NOTIF_APPROVAL_BASE + (reqId.hashCode() and 0xFF))
    }

    companion object {
        const val CHANNEL_STATUS = "omni_phone_mcp_status"
        const val CHANNEL_APPROVALS = "omni_phone_mcp_approvals"
        const val NOTIF_STATUS_ID = 7788
        const val NOTIF_APPROVAL_BASE = 7800

        const val ACTION_START = "com.antigravity.omni.action.START_MCP"
        const val ACTION_STOP = "com.antigravity.omni.action.STOP_MCP"
        const val ACTION_HALT = "com.antigravity.omni.action.HALT"
        const val ACTION_APPROVE = "com.antigravity.omni.action.APPROVE"
        const val ACTION_DENY = "com.antigravity.omni.action.DENY"
        const val EXTRA_REQUEST_ID = "request_id"

        fun start(context: Context) {
            val intent = Intent(context, OmniPhoneMcpService::class.java).setAction(ACTION_START)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun stop(context: Context) {
            val intent = Intent(context, OmniPhoneMcpService::class.java).setAction(ACTION_STOP)
            context.startService(intent)
        }

        private fun constantTimeEquals(a: String, b: String): Boolean =
            MessageDigest.isEqual(a.toByteArray(Charsets.UTF_8), b.toByteArray(Charsets.UTF_8))

        private fun readUntilHeaderEnd(input: InputStream): ByteArray? {
            val out = ByteArrayOutputStream()
            var state = 0
            while (out.size() < 65536) {
                val b = input.read()
                if (b == -1) return null
                out.write(b)
                state = when {
                    state == 0 && b == '\r'.code -> 1
                    state == 1 && b == '\n'.code -> 2
                    state == 2 && b == '\r'.code -> 3
                    state == 3 && b == '\n'.code -> return out.toByteArray()
                    b == '\r'.code -> 1
                    else -> 0
                }
            }
            return null
        }

        private fun readExactBytes(input: InputStream, count: Int): ByteArray {
            val buf = ByteArray(count)
            var offset = 0
            while (offset < count) {
                val n = input.read(buf, offset, count - offset)
                if (n <= 0) break
                offset += n
            }
            return if (offset == count) buf else buf.copyOf(offset)
        }

        private fun readLineCrLf(input: InputStream): String? {
            val out = ByteArrayOutputStream()
            while (out.size() < 4096) {
                val b = input.read()
                if (b == -1) return if (out.size() == 0) null else out.toString("ISO-8859-1")
                if (b == '\n'.code) break
                if (b != '\r'.code) out.write(b)
            }
            return out.toString("ISO-8859-1")
        }

        private fun readChunkedBody(input: InputStream): ByteArray {
            val out = ByteArrayOutputStream()
            while (out.size() < 4 * 1024 * 1024) {
                val sizeLine = readLineCrLf(input)?.trim() ?: break
                val sizeHex = sizeLine.substringBefore(';').trim()
                val chunkSize = sizeHex.toIntOrNull(16) ?: break
                if (chunkSize <= 0) break
                val chunk = readExactBytes(input, chunkSize)
                out.write(chunk)
                readLineCrLf(input)
            }
            return out.toByteArray()
        }

        private fun writeHttpResponse(output: java.io.OutputStream, status: Int, jsonBody: String) {
            val bytes = jsonBody.toByteArray(Charsets.UTF_8)
            val reason = when (status) {
                200 -> "OK"
                400 -> "Bad Request"
                401 -> "Unauthorized"
                404 -> "Not Found"
                else -> "Error"
            }
            val header = "HTTP/1.1 $status $reason\r\n" +
                "Content-Type: application/json; charset=utf-8\r\n" +
                "Content-Length: ${bytes.size}\r\n" +
                "Connection: close\r\n\r\n"
            output.write(header.toByteArray(Charsets.ISO_8859_1))
            output.write(bytes)
            output.flush()
        }
    }
}
