package com.antigravity.omni

import android.Manifest
import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.net.VpnService
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import com.antigravity.omni.core.devicecontrol.RawCapRuntimeBridge
import com.antigravity.omni.core.devicecontrol.RfSignalCollector
import com.antigravity.omni.core.devicecontrol.SensorTelemetryCollector
import com.antigravity.omni.core.devicecontrol.accessibility.AccessibilityServiceBridge
import com.antigravity.omni.core.devicecontrol.notification.NotificationBridge
import com.antigravity.omni.core.model.ApprovalResolution
import com.antigravity.omni.core.model.CoordinateDenormalizer
import com.antigravity.omni.core.model.KillSwitchTrigger
import com.antigravity.omni.core.model.SafetyDecision
import com.antigravity.omni.core.model.SafetyDecisionType
import com.antigravity.omni.core.security.ActionClassificationInput
import com.antigravity.omni.service.OmniDeviceRuntime
import com.antigravity.omni.service.OmniPhoneMcpService
import com.antigravity.omni.service.OmniRawCapVpnService
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors

/**
 * Self-contained native Android launcher Activity executing real compiled Kotlin engines
 * (OmniPhoneMcpService :8788, DeviceToolRegistry, AccessibilityServiceBridge, NotificationBridge,
 * Shizuku, ActionRiskClassifier, SensitiveAppShield, PiiSecretRedactor, AndroidKeystoreSecretVault,
 * HardwareKillSwitch, CoordinateDenormalizer, and Gemini Interactions API `/v1/interactions`).
 */
class OmniRuntimeActivity : Activity() {

    private lateinit var webView: WebView
    private val executor = Executors.newFixedThreadPool(3)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        window.statusBarColor = Color.parseColor("#0B0D12")
        window.navigationBarColor = Color.parseColor("#0B0D12")
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)

        OmniDeviceRuntime.ensureInit(this)
        requestNotificationPermissionIfNeeded()
        OmniPhoneMcpService.start(this)
        if (handleWakeIntent(intent)) {
            return
        }

        webView = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#0B0D12"))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.builtInZoomControls = false
            settings.displayZoomControls = false
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                settings.mixedContentMode = android.webkit.WebSettings.MIXED_CONTENT_NEVER_ALLOW
            }
            addJavascriptInterface(OmniNativeBridge(), "OmniNative")
            webViewClient = WebViewClient()
            webChromeClient = WebChromeClient()
        }

        val rootFrame = FrameLayout(this).apply {
            setBackgroundColor(Color.parseColor("#0B0D12"))
            addView(webView, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
            setOnApplyWindowInsetsListener { v, insets ->
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
                    v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                } else {
                    @Suppress("DEPRECATION")
                    v.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop, insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
                }
                insets
            }
        }
        setContentView(rootFrame)
        val html = assets.open("omni_ui.html").bufferedReader(Charsets.UTF_8).use { it.readText() }
        webView.loadDataWithBaseURL("https://antigravity.omni.local/", html, "text/html", "UTF-8", null)
    }

    override fun onNewIntent(intent: Intent?) {
        super.onNewIntent(intent)
        setIntent(intent)
        OmniPhoneMcpService.start(this)
        handleWakeIntent(intent)
    }

    private fun handleWakeIntent(intent: Intent?): Boolean {
        val data = intent?.data ?: return false
        if (data.scheme != "antigravity-omni" || data.host != "wake") return false
        OmniPhoneMcpService.start(this)
        val bg = data.getQueryParameter("background")
        val retPkg = data.getQueryParameter("return")
        if (bg == "1" || bg == "true" || !retPkg.isNullOrBlank()) {
            val targetPkg = retPkg?.takeIf { it.isNotBlank() } ?: "com.vscodroid"
            runCatching {
                packageManager.getLaunchIntentForPackage(targetPkg)?.let {
                    it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    startActivity(it)
                }
            }
            moveTaskToBack(true)
            return true
        }
        return false
    }

    override fun onResume() {
        super.onResume()
        runOnUiThread {
            if (::webView.isInitialized) {
                webView.evaluateJavascript("window.refreshStatus && window.refreshStatus();", null)
            }
        }
    }

    override fun onDestroy() {
        executor.shutdownNow()
        super.onDestroy()
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 901)
            }
        }
    }

    private fun requestRfRuntimePermissions(): Boolean {
        val needed = mutableListOf<String>()
        for (p in listOf(
            Manifest.permission.ACCESS_FINE_LOCATION,
            Manifest.permission.ACCESS_COARSE_LOCATION,
            Manifest.permission.READ_PHONE_STATE
        )) {
            if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) needed += p
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (checkSelfPermission(Manifest.permission.NEARBY_WIFI_DEVICES) != PackageManager.PERMISSION_GRANTED) {
                needed += Manifest.permission.NEARBY_WIFI_DEVICES
            }
        }
        if (needed.isNotEmpty()) {
            requestPermissions(needed.toTypedArray(), 902)
            return false
        }
        return true
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        runOnUiThread {
            if (::webView.isInitialized) {
                webView.evaluateJavascript("window.refreshStatus && window.refreshStatus();", null)
            }
        }
    }

    @Suppress("DEPRECATION")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 903) {
            if (resultCode == RESULT_OK) {
                RawCapRuntimeBridge.consentGranted.set(true)
                OmniRawCapVpnService.installBridgeHandlers(applicationContext)
                RawCapRuntimeBridge.startHandler?.invoke(false)
            }
            runOnUiThread {
                if (::webView.isInitialized) {
                    webView.evaluateJavascript("window.refreshStatus && window.refreshStatus();", null)
                }
            }
        }
    }

    private fun resolveToJs(callbackId: String, payload: JSONObject) {
        val js = "window.__omniResolve && window.__omniResolve(" +
            JSONObject.quote(callbackId) + "," + JSONObject.quote(payload.toString()) + ");"
        runOnUiThread { webView.evaluateJavascript(js, null) }
    }

    private inner class OmniNativeBridge {

        @JavascriptInterface
        fun invoke(callbackId: String, action: String, argsJson: String) {
            executor.execute {
                val out = JSONObject()
                try {
                    val args = if (argsJson.isBlank()) JSONObject() else JSONObject(argsJson)
                    val vault = OmniDeviceRuntime.vault
                    val riskClassifier = OmniDeviceRuntime.riskClassifier
                    val redactor = OmniDeviceRuntime.redactor
                    val killSwitch = OmniDeviceRuntime.killSwitch

                    when (action) {
                        "get_status" -> {
                            val token = OmniDeviceRuntime.getOrCreateToken(this@OmniRuntimeActivity)
                            val pendingArr = JSONArray()
                            for (req in OmniDeviceRuntime.approvalGate.pendingRequests.value) {
                                pendingArr.put(JSONObject().apply {
                                    put("id", req.id)
                                    put("actionName", req.actionName)
                                    put("intent", req.intent)
                                    put("tier", req.riskAssessment.tier.name)
                                    put("targetPackage", req.targetPackage ?: "")
                                })
                            }
                            val pm = getSystemService(Context.POWER_SERVICE) as? android.os.PowerManager
                            val batteryUnrestricted = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && pm != null) {
                                pm.isIgnoringBatteryOptimizations(packageName)
                            } else true
                            val wsHealth = probeLocalJson("http://127.0.0.1:8796/health")
                            val rfPerms = JSONObject(RfSignalCollector.inspectPermissions(this@OmniRuntimeActivity).toString())
                            val capDir = java.io.File(filesDir, "rawcap")
                            val rawCap = JSONObject(RawCapRuntimeBridge.snapshotJson(capDir).toString())
                            out.put("ok", true)
                            out.put("rfPermissions", rfPerms)
                            out.put("rfReady", rfPerms.optBoolean("fineLocation") && rfPerms.optBoolean("readPhoneState") && rfPerms.optBoolean("nearbyWifiDevices"))
                            out.put("rawCap", rawCap)
                            out.put("accessibilityConnected", AccessibilityServiceBridge.connected.value)
                            out.put("notificationsConnected", NotificationBridge.connected.value)
                            out.put("overlayGranted", Settings.canDrawOverlays(this@OmniRuntimeActivity))
                            out.put("batteryUnrestricted", batteryUnrestricted)
                            out.put("workstationOnline", wsHealth?.optString("status") == "ok")
                            out.put("workstationDesktopOnline", wsHealth?.optJSONObject("desktop")?.optBoolean("online", false) == true)
                            out.put("workstationTmuxCount", wsHealth?.optJSONArray("tmuxSessions")?.length() ?: 0)
                            out.put("shizukuAuthorized", OmniDeviceRuntime.isShizukuAuthorized())
                            out.put("phoneMcpOnline", OmniDeviceRuntime.mcpRunning.value)
                            out.put("phoneMcpPort", OmniDeviceRuntime.MCP_PORT)
                            out.put("phoneMcpRequests", OmniDeviceRuntime.mcpRequests.value)
                            out.put("lastToolSummary", OmniDeviceRuntime.lastToolSummary.value)
                            out.put("activeBackend", OmniDeviceRuntime.activeBackend().name)
                            out.put("phoneMcpToken", token)
                            out.put("pendingApprovals", pendingArr)
                            out.put("killSwitchHalted", killSwitch.isHaltedNow())
                            out.put("hasGeminiKey", !vault.getSecret(OmniDeviceRuntime.GEMINI_KEY_ALIAS).isNullOrBlank())
                            out.put("sdkInt", Build.VERSION.SDK_INT)
                            out.put("deviceModel", "${Build.MANUFACTURER} ${Build.MODEL}")
                        }

                        "start_phone_mcp" -> {
                            OmniPhoneMcpService.start(this@OmniRuntimeActivity)
                            out.put("ok", true)
                            out.put("started", true)
                        }

                        "stop_phone_mcp" -> {
                            OmniPhoneMcpService.stop(this@OmniRuntimeActivity)
                            out.put("ok", true)
                            out.put("started", false)
                        }

                        "copy_mcp_token" -> {
                            val token = OmniDeviceRuntime.getOrCreateToken(this@OmniRuntimeActivity)
                            val cb = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                            cb.setPrimaryClip(ClipData.newPlainText("phone_mcp_token", token))
                            out.put("ok", true)
                            out.put("token", token)
                        }

                        "rotate_mcp_token" -> {
                            val fresh = OmniDeviceRuntime.rotateToken(this@OmniRuntimeActivity)
                            out.put("ok", true)
                            out.put("token", fresh)
                        }

                        "set_mcp_token" -> {
                            val custom = args.optString("token", "").trim()
                            OmniDeviceRuntime.setCustomToken(this@OmniRuntimeActivity, custom)
                            out.put("ok", true)
                            out.put("token", custom)
                        }

                        "resolve_approval" -> {
                            val reqId = args.optString("requestId", "")
                            val approved = args.optBoolean("approved", false)
                            val resolved = OmniDeviceRuntime.approvalGate.resolve(
                                reqId,
                                if (approved) ApprovalResolution.APPROVED else ApprovalResolution.DENIED,
                                if (approved) "Approved in Omni UI" else "Denied in Omni UI"
                            )
                            out.put("ok", resolved)
                        }

                        "request_shizuku" -> {
                            OmniDeviceRuntime.shizukuShell.requestPermission(9401)
                            out.put("ok", true)
                            out.put("shizukuAuthorized", OmniDeviceRuntime.isShizukuAuthorized())
                        }

                        "request_rf_permissions" -> {
                            val alreadyGranted = requestRfRuntimePermissions()
                            val rfPerms = JSONObject(RfSignalCollector.inspectPermissions(this@OmniRuntimeActivity).toString())
                            out.put("ok", true)
                            out.put("alreadyGranted", alreadyGranted)
                            out.put("rfPermissions", rfPerms)
                        }

                        "rf_snapshot" -> {
                            val triggerScan = args.optBoolean("triggerScan", false)
                            val snap = JSONObject(RfSignalCollector.collectJsonString(this@OmniRuntimeActivity, triggerScan = triggerScan))
                            out.put("ok", true)
                            out.put("snapshot", snap)
                        }

                        "sensor_snapshot" -> {
                            val durMs = args.optLong("durationMs", 250L)
                            val snap = JSONObject(SensorTelemetryCollector.collectJsonString(this@OmniRuntimeActivity, durationMs = durMs))
                            out.put("ok", true)
                            out.put("snapshot", snap)
                        }

                        "toggle_rawcap" -> {
                            val enable = args.optBoolean("enable", !RawCapRuntimeBridge.running.get())
                            if (!enable) {
                                RawCapRuntimeBridge.stopHandler?.invoke()
                                out.put("ok", true)
                                out.put("running", false)
                            } else {
                                val prep = VpnService.prepare(this@OmniRuntimeActivity)
                                if (prep != null) {
                                    @Suppress("DEPRECATION")
                                    runOnUiThread { startActivityForResult(prep, 903) }
                                    out.put("ok", true)
                                    out.put("consentPrompted", true)
                                } else {
                                    OmniRawCapVpnService.installBridgeHandlers(applicationContext)
                                    val (ok, msg) = RawCapRuntimeBridge.startHandler?.invoke(false)
                                        ?: (false to "Handler unavailable")
                                    out.put("ok", ok)
                                    out.put("message", msg)
                                }
                            }
                        }

                        "open_app" -> {
                            val pkg = args.optString("package", "").trim()
                            val launch = packageManager.getLaunchIntentForPackage(pkg)
                            if (launch != null) {
                                launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                                startActivity(launch)
                                out.put("ok", true)
                            } else {
                                out.put("ok", false)
                                out.put("error", "App not installed: $pkg")
                            }
                        }

                        "test_list_apps" -> {
                            val apps = runBlocking {
                                OmniDeviceRuntime.router.resolveBestActuator(false).listInstalledApps()
                            }.filter { !it.isSystemApp }
                            val arr = JSONArray()
                            for (app in apps.take(40)) {
                                arr.put(JSONObject().apply {
                                    put("label", app.label)
                                    put("packageName", app.packageName)
                                })
                            }
                            out.put("ok", true)
                            out.put("totalUserApps", apps.size)
                            out.put("apps", arr)
                        }

                        "save_api_key" -> {
                            val key = args.optString("key", "").trim()
                            if (key.isBlank()) {
                                vault.deleteSecret(OmniDeviceRuntime.GEMINI_KEY_ALIAS)
                            } else {
                                vault.putSecret(OmniDeviceRuntime.GEMINI_KEY_ALIAS, key)
                            }
                            out.put("ok", true)
                            out.put("saved", key.isNotBlank())
                        }

                        "classify_risk" -> {
                            val act = args.optString("actionName", "click")
                            val intent = args.optString("intent", "")
                            val pkg = args.optString("packageName", "").ifBlank { null }
                            val safety = if (args.optBoolean("geminiRequireConfirm", false)) {
                                SafetyDecision(SafetyDecisionType.REQUIRE_CONFIRMATION, "Model flagged sensitive step")
                            } else null
                            val res = riskClassifier.classify(
                                ActionClassificationInput(
                                    actionName = act,
                                    intent = intent,
                                    targetPackage = pkg,
                                    geminiSafetyDecision = safety
                                )
                            )
                            out.put("ok", true)
                            out.put("tier", res.tier.name)
                            out.put("gate", res.gate.name)
                            out.put("sensitiveBlocked", res.sensitivePackageBlocked)
                            out.put("requiresSafetyAck", res.requiresSafetyAcknowledgement)
                            out.put("reasons", JSONArray(res.reasons))
                        }

                        "redact_pii" -> {
                            val raw = args.optString("text", "")
                            val res = redactor.redact(raw)
                            out.put("ok", true)
                            out.put("redactedText", res.redactedText)
                            out.put("matchCount", res.matches.size)
                            out.put("categories", JSONArray(res.matches.map { it.category }))
                        }

                        "denormalize_coord" -> {
                            val nx = args.optInt("x", 500)
                            val ny = args.optInt("y", 500)
                            val w = args.optInt("width", 1080)
                            val h = args.optInt("height", 2400)
                            val pt = CoordinateDenormalizer.denormalize(nx, ny, w, h)
                            out.put("ok", true)
                            out.put("pixelX", pt.x)
                            out.put("pixelY", pt.y)
                        }

                        "trigger_halt" -> {
                            val ev = killSwitch.triggerHalt(KillSwitchTrigger.FLOATING_HUD_HALT_PILL, "User tapped HALT")
                            out.put("ok", true)
                            out.put("halted", killSwitch.isHaltedNow())
                            out.put("trigger", ev.trigger.name)
                        }

                        "reset_halt" -> {
                            killSwitch.reset()
                            out.put("ok", true)
                            out.put("halted", killSwitch.isHaltedNow())
                        }

                        "open_settings" -> {
                            val target = args.optString("target", "accessibility")
                            val intent = when (target) {
                                "accessibility" -> Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)
                                "notifications" -> Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
                                "overlay" -> Intent(
                                    Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                                    Uri.parse("package:$packageName")
                                )
                                "battery" -> Intent(
                                    Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                                    Uri.parse("package:$packageName")
                                )
                                "assistant" -> Intent(Settings.ACTION_VOICE_INPUT_SETTINGS)
                                "wireless_adb" -> Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS)
                                else -> Intent(Settings.ACTION_SETTINGS)
                            }.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            runCatching { startActivity(intent) }
                                .onFailure { startActivity(Intent(Settings.ACTION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                            out.put("ok", true)
                        }

                        "run_gemini_mission" -> {
                            if (killSwitch.isHaltedNow()) {
                                out.put("ok", false)
                                out.put("error", "Hardware kill-switch is active. Tap Reset before running.")
                            } else {
                                val prompt = args.optString("prompt", "").trim()
                                val model = args.optString("model", "gemini-4-hydrogen")
                                val safePrompt = redactor.redact(prompt).redactedText
                                val apiKey = vault.getSecret(OmniDeviceRuntime.GEMINI_KEY_ALIAS)
                                if (apiKey.isNullOrBlank()) {
                                    out.put("ok", true)
                                    out.put("offlineSimulation", true)
                                    out.put("model", "gemini-nano-4-local")
                                    out.put(
                                        "reply",
                                        "Local Reflex Mode (no Gemini API key saved in Keystore Vault yet).\n" +
                                            "Redacted prompt: \"$safePrompt\"\n" +
                                            "Plan synthesized: 1) Inspect workspace & active Ghost Display -> 2) Apply guarded diff/UI step -> 3) Publish Artifact for swipe review."
                                    )
                                } else {
                                    val respText = callGeminiInteractions(apiKey, model, safePrompt)
                                    out.put("ok", true)
                                    out.put("offlineSimulation", false)
                                    out.put("model", model)
                                    out.put("reply", respText)
                                }
                            }
                        }

                        else -> {
                            out.put("ok", false)
                            out.put("error", "Unknown bridge action: $action")
                        }
                    }
                } catch (t: Throwable) {
                    out.put("ok", false)
                    out.put("error", t.message ?: t.javaClass.simpleName)
                }
                resolveToJs(callbackId, out)
            }
        }
    }

    private fun callGeminiInteractions(apiKey: String, model: String, prompt: String): String {
        val url = URL("https://generativelanguage.googleapis.com/v1/interactions")
        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 15_000
            readTimeout = 30_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json")
            setRequestProperty("x-goog-api-key", apiKey)
        }
        val body = JSONObject().apply {
            put("model", model)
            put("system_instruction", "You are Android Antigravity Omni. Respond concisely with a clear step-by-step plan and intent.")
            put("input", prompt)
        }
        OutputStreamWriter(conn.outputStream, Charsets.UTF_8).use { it.write(body.toString()) }
        val code = conn.responseCode
        val stream = if (code in 200..299) conn.inputStream else conn.errorStream
        val raw = BufferedReader(InputStreamReader(stream, Charsets.UTF_8)).use { it.readText() }
        if (code !in 200..299) {
            error("Gemini Interactions HTTP $code: ${raw.take(240)}")
        }
        val json = JSONObject(raw)
        val steps = json.optJSONArray("steps") ?: json.optJSONArray("outputs")
        val sb = StringBuilder()
        if (steps != null) {
            for (i in 0 until steps.length()) {
                val obj = steps.optJSONObject(i) ?: continue
                val txt = obj.optString("text", "")
                if (txt.isNotBlank()) sb.append(txt).append('\n')
                val parts = obj.optJSONArray("parts")
                if (parts != null) {
                    for (j in 0 until parts.length()) {
                        val pt = parts.optJSONObject(j)?.optString("text", "").orEmpty()
                        if (pt.isNotBlank()) sb.append(pt).append('\n')
                    }
                }
            }
        }
        return sb.toString().trim().ifEmpty { raw.take(400) }
    }

    private fun probeLocalJson(urlStr: String): JSONObject? = runCatching {
        val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
            connectTimeout = 900
            readTimeout = 900
        }
        try {
            if (conn.responseCode == 200) {
                val raw = BufferedReader(InputStreamReader(conn.inputStream, Charsets.UTF_8)).use { it.readText() }
                JSONObject(raw)
            } else null
        } finally {
            conn.disconnect()
        }
    }.getOrNull()
}
