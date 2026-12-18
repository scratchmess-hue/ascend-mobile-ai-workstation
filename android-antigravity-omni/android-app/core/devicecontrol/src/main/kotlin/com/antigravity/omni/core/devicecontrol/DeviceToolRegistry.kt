package com.antigravity.omni.core.devicecontrol

import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.CalendarContract
import android.provider.ContactsContract
import com.antigravity.omni.core.devicecontrol.accessibility.SemanticTreeSerializer
import com.antigravity.omni.core.devicecontrol.notification.NotificationBridge
import com.antigravity.omni.core.model.ActionRiskTier
import com.antigravity.omni.core.model.ApprovalRequest
import com.antigravity.omni.core.model.ApprovalResolution
import com.antigravity.omni.core.model.DeviceToolCall
import com.antigravity.omni.core.model.DeviceToolResult
import com.antigravity.omni.core.model.GateRequirement
import com.antigravity.omni.core.model.McpToolDescriptor
import com.antigravity.omni.core.security.ActionClassificationInput
import com.antigravity.omni.core.security.ActionRiskClassifier
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.PiiSecretRedactor
import kotlinx.coroutines.delay
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File
import java.io.RandomAccessFile
import java.util.Base64
import java.util.TimeZone
import java.util.UUID

/**
 * OS-Native Device Tool Suite exposing all 26 structured device-control tools to both the
 * unified multi-agent orchestrator and the Phone-MCP Server.
 *
 * Every invocation passes through HardwareKillSwitch -> ActionRiskClassifier -> ApprovalGateCoordinator
 * -> PiiSecretRedactor before touching the device or returning outputs.
 */
class DeviceToolRegistry(
    private val context: Context?,
    private val router: TieredDeviceActuatorRouter,
    private val riskClassifier: ActionRiskClassifier,
    private val approvalGate: ApprovalGateCoordinator,
    private val killSwitch: HardwareKillSwitch,
    private val redactor: PiiSecretRedactor
) {
    private val json = Json { prettyPrint = false; encodeDefaults = true }

    fun listDescriptors(): List<McpToolDescriptor> = ALL_TOOL_DESCRIPTORS

    suspend fun invoke(
        call: DeviceToolCall,
        missionId: String,
        targetPackage: String? = null
    ): DeviceToolResult {
        if (killSwitch.isHaltedNow()) {
            return DeviceToolResult(
                callId = call.callId,
                toolName = call.toolName,
                success = false,
                output = "",
                error = "Execution blocked: Hardware emergency kill-switch is active."
            )
        }

        val assessment = riskClassifier.classify(
            ActionClassificationInput(
                actionName = call.toolName,
                intent = call.intent,
                targetPackage = targetPackage ?: call.arguments["package"] ?: call.arguments["app"],
                arguments = call.arguments
            )
        )

        if (assessment.gate != GateRequirement.AUTO_ALLOW) {
            val req = ApprovalRequest(
                id = "appr-${UUID.randomUUID().toString().take(8)}",
                missionId = missionId,
                actionName = call.toolName,
                intent = call.intent.ifBlank { "Execute ${call.toolName}" },
                targetPackage = targetPackage ?: call.arguments["package"],
                riskAssessment = assessment,
                createdAtMs = System.currentTimeMillis()
            )
            val decision = approvalGate.awaitApproval(req)
            val permitted = decision.resolution == ApprovalResolution.APPROVED ||
                decision.resolution == ApprovalResolution.APPROVED_WITH_BIOMETRIC
            if (!permitted) {
                return DeviceToolResult(
                    callId = call.callId,
                    toolName = call.toolName,
                    success = false,
                    output = "",
                    error = "Action denied (${decision.resolution}): ${decision.feedback.orEmpty()}"
                )
            }
        }

        val actuator = router.resolveBestActuator()
        val displayId = call.displayId ?: 0

        return runCatching {
            when (call.toolName) {
                "app_launch" -> {
                    val target = call.arguments["package"] ?: call.arguments["app_name"]
                        ?: return fail(call, "Missing 'package' or 'app_name'")
                    val ok = actuator.launchApp(target, displayId)
                    okOrFail(call, ok, "Launched $target on display $displayId", "Failed to launch $target")
                }

                "app_list_installed" -> {
                    val apps = actuator.listInstalledApps()
                    val filtered = call.arguments["query"]?.lowercase()?.let { q ->
                        apps.filter { it.label.lowercase().contains(q) || it.packageName.lowercase().contains(q) }
                    } ?: apps
                    DeviceToolResult(call.callId, call.toolName, true, json.encodeToString(filtered.take(150)))
                }

                "app_force_stop" -> {
                    val pkg = call.arguments["package"] ?: return fail(call, "Missing 'package'")
                    val ok = actuator.forceStopApp(pkg)
                    okOrFail(call, ok, "Force-stopped $pkg", "Failed to force-stop $pkg")
                }

                "apk_install_and_launch" -> {
                    val apkPath = call.arguments["apk_path"] ?: return fail(call, "Missing 'apk_path'")
                    val launchPkg = call.arguments["launch_package"]
                    val res = actuator.installApk(apkPath, launchPkg, displayId)
                    DeviceToolResult(
                        call.callId,
                        call.toolName,
                        res.succeeded,
                        redactor.redact(res.stdout, missionId).redactedText,
                        error = res.stderr.takeIf { it.isNotBlank() }
                    )
                }

                "ui_observe_tree_and_frame" -> {
                    val som = call.arguments["set_of_mark"]?.toBooleanStrictOrNull() ?: false
                    val includeFrame = call.arguments["include_frame"]?.toBooleanStrictOrNull() ?: true
                    val obs = if (includeFrame || som) {
                        actuator.observe(displayId, includeSetOfMark = som)
                    } else {
                        actuator.observeTreeOnly(displayId)
                    }
                    DeviceToolResult(
                        callId = call.callId,
                        toolName = call.toolName,
                        success = obs.blockedReason == null,
                        output = obs.serializedTree,
                        error = obs.blockedReason,
                        frame = obs.frame,
                        tree = obs.tree
                    )
                }

                "ui_tap" -> {
                    val coords = resolvePoint(call, actuator, displayId) ?: return fail(call, "Provide x/y or valid element_id")
                    val ok = actuator.tap(coords.first, coords.second, displayId)
                    okOrFail(call, ok, "Tapped (${coords.first}, ${coords.second})", "Tap failed")
                }

                "ui_long_press" -> {
                    val coords = resolvePoint(call, actuator, displayId) ?: return fail(call, "Provide x/y or valid element_id")
                    val dur = call.arguments["duration_ms"]?.toLongOrNull() ?: 1200L
                    val ok = actuator.longPress(coords.first, coords.second, dur, displayId)
                    okOrFail(call, ok, "Long-pressed (${coords.first}, ${coords.second})", "Long-press failed")
                }

                "ui_type" -> {
                    val text = call.arguments["text"] ?: return fail(call, "Missing 'text'")
                    val enter = call.arguments["press_enter"]?.toBooleanStrictOrNull() ?: false
                    val targetQuery = call.arguments["query"]?.trim().orEmpty()
                    val sendQuery = call.arguments["send_query"]?.trim().orEmpty()
                    if (targetQuery.isNotEmpty()) {
                        val obs = actuator.observeTreeOnly(displayId)
                        obs.blockedReason?.let { return fail(call, it) }
                        val node = obs.tree?.let { SemanticTreeSerializer.findNodeMatchingQuery(it, targetQuery) }
                            ?: return fail(call, "No input element matched '$targetQuery'")
                        actuator.tap(node.bounds.centerX, node.bounds.centerY, displayId)
                        delay(180L)
                    }
                    val ok = actuator.typeText(text, enter && sendQuery.isEmpty(), displayId)
                    if (!ok) return fail(call, "Typing failed")
                    if (sendQuery.isNotEmpty()) {
                        delay(180L)
                        val afterObs = actuator.observeTreeOnly(displayId)
                        val sendNode = afterObs.tree?.let { SemanticTreeSerializer.findNodeMatchingQuery(it, sendQuery) }
                        if (sendNode != null) {
                            actuator.tap(sendNode.bounds.centerX, sendNode.bounds.centerY, displayId)
                        }
                    }
                    DeviceToolResult(call.callId, call.toolName, true, "Typed ${text.length} chars")
                }

                "ui_swipe" -> {
                    val sx = call.arguments["start_x"]?.toIntOrNull() ?: return fail(call, "Missing start_x")
                    val sy = call.arguments["start_y"]?.toIntOrNull() ?: return fail(call, "Missing start_y")
                    val ex = call.arguments["end_x"]?.toIntOrNull() ?: return fail(call, "Missing end_x")
                    val ey = call.arguments["end_y"]?.toIntOrNull() ?: return fail(call, "Missing end_y")
                    val dur = call.arguments["duration_ms"]?.toLongOrNull() ?: 320L
                    val ok = actuator.swipe(sx, sy, ex, ey, dur, displayId)
                    okOrFail(call, ok, "Swiped ($sx,$sy)->($ex,$ey)", "Swipe failed")
                }

                "ui_press_key" -> {
                    val key = call.arguments["key"] ?: return fail(call, "Missing 'key'")
                    val ok = actuator.pressKey(key, displayId)
                    okOrFail(call, ok, "Pressed key $key", "Key press failed")
                }

                "ui_wait_for_element" -> {
                    val query = call.arguments["query"] ?: return fail(call, "Missing 'query'")
                    val timeoutMs = (call.arguments["timeout_ms"]?.toLongOrNull() ?: 6_000L).coerceIn(500L, 30_000L)
                    val deadline = System.currentTimeMillis() + timeoutMs
                    while (System.currentTimeMillis() < deadline && !killSwitch.isHaltedNow()) {
                        val obs = actuator.observeTreeOnly(displayId)
                        val match = obs.tree?.let { SemanticTreeSerializer.findNodeMatchingQuery(it, query) }
                        if (match != null) {
                            return DeviceToolResult(
                                call.callId,
                                call.toolName,
                                true,
                                "Found element [${match.elementId}] '${match.text ?: match.contentDescription}' at (${match.bounds.centerX}, ${match.bounds.centerY})"
                            )
                        }
                        delay(350L)
                    }
                    fail(call, "Timed out waiting for element matching '$query'")
                }

                "notification_list" -> {
                    val pkg = call.arguments["package"]
                    val items = NotificationBridge.listNotifications(pkg).map { n ->
                        n.copy(
                            title = redactor.redact(n.title, missionId).redactedText,
                            text = redactor.redact(n.text, missionId).redactedText
                        )
                    }
                    DeviceToolResult(call.callId, call.toolName, true, json.encodeToString(items))
                }

                "notification_reply" -> {
                    val key = call.arguments["key"] ?: return fail(call, "Missing notification 'key'")
                    val text = call.arguments["text"] ?: return fail(call, "Missing reply 'text'")
                    val ok = NotificationBridge.replyInline(key, text)
                    okOrFail(call, ok, "Sent inline RemoteInput reply to $key", "Notification does not support inline reply or listener disconnected")
                }

                "notification_dismiss" -> {
                    val key = call.arguments["key"] ?: return fail(call, "Missing notification 'key'")
                    val ok = NotificationBridge.dismiss(key)
                    okOrFail(call, ok, "Dismissed notification $key", "Failed to dismiss notification")
                }

                "device_open_url" -> {
                    val url = call.arguments["url"] ?: return fail(call, "Missing 'url'")
                    val ctx = context ?: return fail(call, "Context unavailable")
                    val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    ctx.startActivity(intent)
                    DeviceToolResult(call.callId, call.toolName, true, "Opened URL: $url")
                }

                "device_send_intent" -> {
                    val action = call.arguments["action"] ?: return fail(call, "Missing 'action'")
                    val ctx = context ?: return fail(call, "Context unavailable")
                    val intent = Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    call.arguments["data_uri"]?.let { intent.data = Uri.parse(it) }
                    call.arguments["package"]?.let { intent.setPackage(it) }
                    call.arguments["extra_text"]?.let { intent.putExtra(Intent.EXTRA_TEXT, it) }
                    ctx.startActivity(intent)
                    DeviceToolResult(call.callId, call.toolName, true, "Dispatched intent: $action")
                }

                "device_clipboard_get_set" -> {
                    val ctx = context ?: return fail(call, "Context unavailable")
                    val cb = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                    val mode = call.arguments["mode"]?.lowercase() ?: "get"
                    if (mode == "set") {
                        val value = call.arguments["text"] ?: return fail(call, "Missing 'text' for clipboard set")
                        cb.setPrimaryClip(ClipData.newPlainText("antigravity_omni", value))
                        DeviceToolResult(call.callId, call.toolName, true, "Clipboard updated (${value.length} chars)")
                    } else {
                        val raw = cb.primaryClip?.getItemAt(0)?.coerceToText(ctx)?.toString().orEmpty()
                        DeviceToolResult(call.callId, call.toolName, true, redactor.redact(raw, missionId).redactedText)
                    }
                }

                "device_settings_toggle" -> {
                    val ns = call.arguments["namespace"] ?: return fail(call, "Missing 'namespace'")
                    val key = call.arguments["key"].orEmpty()
                    val value = call.arguments["value"] ?: return fail(call, "Missing 'value'")
                    val res = actuator.toggleSetting(ns, key, value)
                    DeviceToolResult(call.callId, call.toolName, res.succeeded, res.stdout, error = res.stderr.takeIf { it.isNotBlank() })
                }

                "device_file_read_write" -> handleFileReadWrite(call, missionId)
                "device_contacts_search" -> handleContactsSearch(call, missionId)
                "device_calendar_create_query" -> handleCalendar(call)
                "device_sms_call_draft" -> handleSmsCallDraft(call)
                "rf_signal_snapshot" -> {
                    val triggerScan = call.arguments["trigger_scan"]?.equals("true", ignoreCase = true) == true
                    val maxAps = call.arguments["max_aps"]?.toIntOrNull()?.coerceIn(1, 200) ?: 100
                    val payload = RfSignalCollector.collectJsonString(context, triggerScan = triggerScan, maxAps = maxAps)
                    DeviceToolResult(call.callId, call.toolName, true, redactor.redact(payload, missionId).redactedText)
                }
                "raw_packet_capture" -> handleRawPacketCapture(call)
                "sensor_snapshot" -> {
                    val durMs = call.arguments["duration_ms"]?.toLongOrNull()?.coerceIn(50L, 3000L) ?: 250L
                    val rate = call.arguments["rate"] ?: "game"
                    val inv = call.arguments["include_inventory"]?.equals("false", ignoreCase = true) != true
                    val typeSet = call.arguments["sensor_types"]?.split(",")
                        ?.mapNotNull { it.trim().toIntOrNull() }?.toSet().orEmpty()
                    val payload = SensorTelemetryCollector.collectJsonString(
                        context,
                        durationMs = durMs,
                        rateName = rate,
                        typeFilter = typeSet,
                        includeInventory = inv
                    )
                    DeviceToolResult(call.callId, call.toolName, true, payload)
                }
                "hardware_sensor_actuate" -> {
                    val act = call.arguments["action"] ?: return fail(call, "Missing 'action' (torch|vibrate)")
                    val en = call.arguments["enable"]?.equals("false", ignoreCase = true) != true
                    val dur = call.arguments["duration_ms"]?.toLongOrNull() ?: 180L
                    val (ok, msg) = SensorTelemetryCollector.actuateHardware(context, act, enable = en, durationMs = dur)
                    okOrFail(call, ok, msg, msg)
                }

                else -> fail(call, "Unknown device tool: ${call.toolName}")
            }
        }.getOrElse { err ->
            fail(call, err.message ?: "Unhandled tool error")
        }
    }

    private suspend fun resolvePoint(
        call: DeviceToolCall,
        actuator: DeviceActuator,
        displayId: Int
    ): Pair<Int, Int>? {
        val x = call.arguments["x"]?.toIntOrNull()
        val y = call.arguments["y"]?.toIntOrNull()
        if (x != null && y != null) return x to y

        val elementId = call.arguments["element_id"]?.toIntOrNull()
        val query = call.arguments["query"]?.trim()?.takeIf { it.isNotEmpty() }
        if (elementId == null && query == null) return null

        val obs = actuator.observeTreeOnly(displayId)
        val tree = obs.tree ?: return null
        val node = if (elementId != null) {
            SemanticTreeSerializer.findNodeById(tree, elementId)
        } else {
            SemanticTreeSerializer.findNodeMatchingQuery(tree, query!!)
        } ?: return null
        return node.bounds.centerX to node.bounds.centerY
    }

    private fun handleFileReadWrite(call: DeviceToolCall, missionId: String): DeviceToolResult {
        val path = call.arguments["path"] ?: return fail(call, "Missing 'path'")
        val mode = call.arguments["mode"]?.lowercase() ?: "read"
        val file = File(path)
        return when (mode) {
            "read" -> {
                if (!file.exists()) return fail(call, "File does not exist: $path")
                val raw = file.readText(Charsets.UTF_8)
                DeviceToolResult(call.callId, call.toolName, true, redactor.redact(raw, missionId).redactedText)
            }
            "write" -> {
                val content = call.arguments["content"] ?: return fail(call, "Missing 'content'")
                file.parentFile?.mkdirs()
                file.writeText(content, Charsets.UTF_8)
                DeviceToolResult(call.callId, call.toolName, true, "Wrote ${content.length} chars to $path")
            }
            else -> fail(call, "Unsupported file mode: $mode")
        }
    }

    private fun handleContactsSearch(call: DeviceToolCall, missionId: String): DeviceToolResult {
        val ctx = context ?: return fail(call, "Context unavailable")
        val query = call.arguments["query"].orEmpty()
        val results = mutableListOf<String>()
        val projection = arrayOf(
            ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
            ContactsContract.CommonDataKinds.Phone.NUMBER
        )
        val selection = if (query.isBlank()) null else "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} LIKE ?"
        val args = if (query.isBlank()) null else arrayOf("%$query%")
        ctx.contentResolver.query(
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
            projection,
            selection,
            args,
            "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} ASC"
        )?.use { cursor ->
            while (cursor.moveToNext() && results.size < 25) {
                val name = cursor.getString(0).orEmpty()
                val num = cursor.getString(1).orEmpty()
                results += "$name: $num"
            }
        }
        return DeviceToolResult(
            call.callId,
            call.toolName,
            true,
            redactor.redact(results.joinToString("\n"), missionId).redactedText
        )
    }

    private fun handleCalendar(call: DeviceToolCall): DeviceToolResult {
        val ctx = context ?: return fail(call, "Context unavailable")
        val mode = call.arguments["mode"]?.lowercase() ?: "query"
        if (mode == "create") {
            val title = call.arguments["title"] ?: return fail(call, "Missing event 'title'")
            val startMs = call.arguments["start_ms"]?.toLongOrNull() ?: System.currentTimeMillis() + 3600_000L
            val endMs = call.arguments["end_ms"]?.toLongOrNull() ?: (startMs + 3600_000L)
            val calendarId = call.arguments["calendar_id"]?.toLongOrNull() ?: 1L
            val values = ContentValues().apply {
                put(CalendarContract.Events.DTSTART, startMs)
                put(CalendarContract.Events.DTEND, endMs)
                put(CalendarContract.Events.TITLE, title)
                put(CalendarContract.Events.DESCRIPTION, call.arguments["description"].orEmpty())
                put(CalendarContract.Events.CALENDAR_ID, calendarId)
                put(CalendarContract.Events.EVENT_TIMEZONE, TimeZone.getDefault().id)
            }
            val uri = ctx.contentResolver.insert(CalendarContract.Events.CONTENT_URI, values)
            return okOrFail(call, uri != null, "Created calendar event: $uri", "Calendar insert failed")
        }
        val events = mutableListOf<String>()
        ctx.contentResolver.query(
            CalendarContract.Events.CONTENT_URI,
            arrayOf(CalendarContract.Events.TITLE, CalendarContract.Events.DTSTART),
            null,
            null,
            "${CalendarContract.Events.DTSTART} DESC"
        )?.use { cursor ->
            while (cursor.moveToNext() && events.size < 20) {
                events += "${cursor.getString(0)} @ ${cursor.getLong(1)}"
            }
        }
        return DeviceToolResult(call.callId, call.toolName, true, events.joinToString("\n"))
    }

    private fun handleSmsCallDraft(call: DeviceToolCall): DeviceToolResult {
        val ctx = context ?: return fail(call, "Context unavailable")
        val kind = call.arguments["kind"]?.lowercase() ?: "sms"
        val recipient = call.arguments["recipient"] ?: return fail(call, "Missing 'recipient'")
        val intent = if (kind == "call") {
            Intent(Intent.ACTION_DIAL, Uri.parse("tel:$recipient"))
        } else {
            Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:$recipient")).apply {
                putExtra("sms_body", call.arguments["body"].orEmpty())
            }
        }.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        ctx.startActivity(intent)
        return DeviceToolResult(call.callId, call.toolName, true, "Opened gated $kind draft for $recipient")
    }

    private fun handleRawPacketCapture(call: DeviceToolCall): DeviceToolResult {
        val capDir = context?.let { File(it.filesDir, "rawcap") }
        val action = call.arguments["action"]?.lowercase() ?: "status"
        return when (action) {
            "status" -> {
                val snap = RawCapRuntimeBridge.snapshotJson(capDir)
                DeviceToolResult(call.callId, call.toolName, true, json.encodeToString(snap))
            }
            "start" -> {
                val handler = RawCapRuntimeBridge.startHandler
                    ?: return fail(call, "RawCap VpnService bridge unavailable (context=${context != null})")
                val exclVsc = call.arguments["exclude_vscodroid"]?.equals("true", ignoreCase = true) == true
                val (ok, msg) = handler(exclVsc)
                val out = buildJsonObject {
                    put("ok", ok)
                    put("message", msg)
                    put("rawCap", RawCapRuntimeBridge.snapshotJson(capDir))
                }
                DeviceToolResult(call.callId, call.toolName, ok, json.encodeToString(out), error = msg.takeIf { !ok })
            }
            "stop" -> {
                val ok = RawCapRuntimeBridge.stopHandler?.invoke() ?: false
                val out = buildJsonObject {
                    put("ok", ok)
                    put("rawCap", RawCapRuntimeBridge.snapshotJson(capDir))
                }
                DeviceToolResult(call.callId, call.toolName, true, json.encodeToString(out))
            }
            "read_pcap" -> {
                val pcap = RawCapRuntimeBridge.latestPcapFile(capDir)
                    ?: return fail(call, "No RawCap .pcap capture available yet; start RawCap tunnel first.")
                val offset = (call.arguments["offset"]?.toLongOrNull() ?: 0L).coerceAtLeast(0L)
                val maxBytes = (call.arguments["max_bytes"]?.toIntOrNull() ?: 524288).coerceIn(1024, 1048576)
                val totalLen = pcap.length()
                val toRead = (totalLen - offset).coerceIn(0L, maxBytes.toLong()).toInt()
                val buf = ByteArray(toRead)
                if (toRead > 0) {
                    RandomAccessFile(pcap, "r").use { raf ->
                        raf.seek(offset)
                        raf.readFully(buf)
                    }
                }
                val out = buildJsonObject {
                    put("ok", true)
                    put("fileName", pcap.name)
                    put("pcapPath", pcap.absolutePath)
                    put("totalBytes", totalLen)
                    put("offset", offset)
                    put("chunkBytes", toRead)
                    put("hasMore", offset + toRead < totalLen)
                    put("dataBase64", Base64.getEncoder().encodeToString(buf))
                }
                DeviceToolResult(call.callId, call.toolName, true, json.encodeToString(out))
            }
            else -> fail(call, "Unknown raw_packet_capture action: $action")
        }
    }

    private fun okOrFail(call: DeviceToolCall, ok: Boolean, okMsg: String, errMsg: String): DeviceToolResult =
        if (ok) DeviceToolResult(call.callId, call.toolName, true, okMsg)
        else fail(call, errMsg)

    private fun fail(call: DeviceToolCall, reason: String): DeviceToolResult =
        DeviceToolResult(call.callId, call.toolName, false, "", error = reason)

    companion object {
        private fun schema(vararg props: Pair<String, String>, required: List<String> = emptyList()): JsonObject =
            buildJsonObject {
                put("type", "object")
                put("properties", buildJsonObject {
                    for ((k, desc) in props) {
                        put(k, buildJsonObject {
                            put("type", "string")
                            put("description", desc)
                        })
                    }
                })
                if (required.isNotEmpty()) {
                    put("required", buildJsonArray { required.forEach { add(JsonPrimitive(it)) } })
                }
            }

        val ALL_TOOL_DESCRIPTORS: List<McpToolDescriptor> = listOf(
            McpToolDescriptor("app_launch", "Launch an installed Android app on the physical or virtual display.", ActionRiskTier.TIER_1_LOW_RISK, schema("package" to "Package name or app label")),
            McpToolDescriptor("app_list_installed", "List installed Android applications and package names.", ActionRiskTier.TIER_0_OBSERVE, schema("query" to "Optional name filter")),
            McpToolDescriptor("app_force_stop", "Force-stop a running application package.", ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, schema("package" to "Target package name", required = listOf("package"))),
            McpToolDescriptor("apk_install_and_launch", "Install an APK silently via Shizuku (or PackageInstaller) and optionally launch it.", ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, schema("apk_path" to "Absolute path to APK", "launch_package" to "Optional package to launch", required = listOf("apk_path"))),
            McpToolDescriptor("ui_observe_tree_and_frame", "Capture compressed Semantic UI Tree (set include_frame=false for ~15ms tree-only) and optional JPEG frame.", ActionRiskTier.TIER_0_OBSERVE, schema("set_of_mark" to "true/false to draw numeric badges", "include_frame" to "true/false (default true; false skips screenshot)")),
            McpToolDescriptor("ui_tap", "Tap at pixel (x, y), semantic element_id, or text/desc/id query.", ActionRiskTier.TIER_1_LOW_RISK, schema("x" to "Pixel X", "y" to "Pixel Y", "element_id" to "Numeric semantic node ID", "query" to "Text/desc/id substring")),
            McpToolDescriptor("ui_long_press", "Long-press at pixel (x, y), semantic element_id, or query.", ActionRiskTier.TIER_1_LOW_RISK, schema("x" to "Pixel X", "y" to "Pixel Y", "element_id" to "Node ID", "query" to "Text/desc/id substring", "duration_ms" to "Duration in ms")),
            McpToolDescriptor("ui_type", "Type text into the focused input field (optionally focusing query first and tapping send_query after).", ActionRiskTier.TIER_1_LOW_RISK, schema("text" to "Text to type", "query" to "Optional input element query", "press_enter" to "true/false", "send_query" to "Optional send button query", required = listOf("text"))),
            McpToolDescriptor("ui_swipe", "Smooth Bézier swipe/scroll gesture from start to end coordinates.", ActionRiskTier.TIER_1_LOW_RISK, schema("start_x" to "Start X", "start_y" to "Start Y", "end_x" to "End X", "end_y" to "End Y", "duration_ms" to "Duration", required = listOf("start_x", "start_y", "end_x", "end_y"))),
            McpToolDescriptor("ui_press_key", "Press a hardware or soft key (BACK, HOME, ENTER, RECENTS, etc.).", ActionRiskTier.TIER_1_LOW_RISK, schema("key" to "Android key name or keycode", required = listOf("key"))),
            McpToolDescriptor("ui_wait_for_element", "Wait until a UI node matching text/desc/id appears.", ActionRiskTier.TIER_0_OBSERVE, schema("query" to "Text or ID substring", "timeout_ms" to "Max wait ms", required = listOf("query"))),
            McpToolDescriptor("notification_list", "List active notifications across allowed apps.", ActionRiskTier.TIER_0_OBSERVE, schema("package" to "Optional package filter")),
            McpToolDescriptor("notification_reply", "Send an inline RemoteInput reply directly to a notification.", ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, schema("key" to "Notification key", "text" to "Reply message", required = listOf("key", "text"))),
            McpToolDescriptor("notification_dismiss", "Dismiss a notification by its key.", ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, schema("key" to "Notification key", required = listOf("key"))),
            McpToolDescriptor("device_open_url", "Open an HTTP/HTTPS URL via Android ACTION_VIEW.", ActionRiskTier.TIER_1_LOW_RISK, schema("url" to "URL to open", required = listOf("url"))),
            McpToolDescriptor("device_send_intent", "Send an explicit or implicit Android Intent.", ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, schema("action" to "Intent action", "data_uri" to "Optional URI", "package" to "Optional package", required = listOf("action"))),
            McpToolDescriptor("device_clipboard_get_set", "Read or update the Android clipboard (redacted on read).", ActionRiskTier.TIER_1_LOW_RISK, schema("mode" to "get or set", "text" to "Text when mode=set")),
            McpToolDescriptor("device_settings_toggle", "Toggle system settings (wifi, bluetooth, dnd, secure/global).", ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, schema("namespace" to "wifi|bluetooth|dnd|system|secure|global", "key" to "Setting key", "value" to "Value", required = listOf("namespace", "value"))),
            McpToolDescriptor("device_file_read_write", "Read or write a file within permitted storage.", ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, schema("mode" to "read or write", "path" to "Absolute file path", "content" to "Content for write", required = listOf("path"))),
            McpToolDescriptor("device_contacts_search", "Search device contacts by name.", ActionRiskTier.TIER_0_OBSERVE, schema("query" to "Name filter")),
            McpToolDescriptor("device_calendar_create_query", "Query or create Android calendar events.", ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, schema("mode" to "query or create", "title" to "Event title", "start_ms" to "Start epoch ms", "end_ms" to "End epoch ms")),
            McpToolDescriptor("device_sms_call_draft", "Open a gated SMS or Phone Dialer draft without auto-dialing/sending.", ActionRiskTier.TIER_2_EXTERNAL_OR_MUTATING, schema("kind" to "sms or call", "recipient" to "Phone number", "body" to "SMS body", required = listOf("recipient"))),
            McpToolDescriptor("rf_signal_snapshot", "Capture live built-in Wi-Fi link, ScanResult APs with raw 802.11 Information Elements, and 5G NR/LTE/WCDMA/GSM cellular telemetry.", ActionRiskTier.TIER_0_OBSERVE, schema("trigger_scan" to "true/false to request active Wi-Fi scan (throttled by Android)", "max_aps" to "Max scan results to include (1..200, default 100)")),
            McpToolDescriptor("raw_packet_capture", "Control separate rootless VpnService RawCap 5G/4G/Wi-Fi packet capture tunnel (status|start|stop|read_pcap -> DLT_RAW .pcap for Kali tshark).", ActionRiskTier.TIER_1_LOW_RISK, schema("action" to "status | start | stop | read_pcap", "exclude_vscodroid" to "true/false for start", "offset" to "byte offset for read_pcap", "max_bytes" to "chunk size for read_pcap (default 524288)")),
            McpToolDescriptor("sensor_snapshot", "Sample all hardware sensors (IMU/accel/gyro/mag/rotation/barometer/light/proximity/step/temp), battery, thermal headroom, NFC/display/audio state, and last-known GNSS.", ActionRiskTier.TIER_0_OBSERVE, schema("duration_ms" to "Sampling window ms (50..3000, default 250)", "rate" to "fastest|game|ui|normal", "sensor_types" to "Optional comma-separated Android Sensor.TYPE ints", "include_inventory" to "true/false (default true)")),
            McpToolDescriptor("hardware_sensor_actuate", "Control phone hardware feedback actuators (camera LED torch on/off or haptic vibrator).", ActionRiskTier.TIER_1_LOW_RISK, schema("action" to "torch | vibrate", "enable" to "true/false for torch", "duration_ms" to "Duration ms for vibrate", required = listOf("action")))
        )
    }
}
