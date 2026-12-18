package com.antigravity.omni.core.devicecontrol.accessibility

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ApplicationInfo
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.provider.Settings
import com.antigravity.omni.core.devicecontrol.DeviceActuator
import com.antigravity.omni.core.devicecontrol.DeviceGlobalAction
import com.antigravity.omni.core.devicecontrol.DeviceObservation
import com.antigravity.omni.core.devicecontrol.ShellExecutionResult
import com.antigravity.omni.core.model.ActuatorBackend
import com.antigravity.omni.core.model.InstalledAppInfo
import com.antigravity.omni.core.security.PiiSecretRedactor
import com.antigravity.omni.core.security.SensitiveAppShield
import java.io.File

/**
 * Backend B: Zero-ADB Stock OS Takeover Actuator backed by AntigravityAccessibilityService
 * + MediaProjectionCaptureFallback.
 */
class AccessibilityDeviceActuator(
    private val context: Context,
    private val mediaProjectionFallback: MediaProjectionCaptureFallback,
    private val sensitiveAppShield: SensitiveAppShield,
    private val redactor: PiiSecretRedactor
) : DeviceActuator {

    override val backend: ActuatorBackend = ActuatorBackend.ACCESSIBILITY_STOCK_OS

    override fun isAvailable(): Boolean = AccessibilityServiceBridge.currentService() != null

    override suspend fun observe(displayId: Int, includeSetOfMark: Boolean): DeviceObservation =
        observeInternal(displayId, includeSetOfMark, captureFrame = true)

    override suspend fun observeTreeOnly(displayId: Int): DeviceObservation =
        observeInternal(displayId, includeSetOfMark = false, captureFrame = false)

    private suspend fun observeInternal(
        displayId: Int,
        includeSetOfMark: Boolean,
        captureFrame: Boolean
    ): DeviceObservation {
        val service = AccessibilityServiceBridge.currentService()
            ?: return DeviceObservation(
                backend = ActuatorBackend.UNAVAILABLE,
                displayId = displayId,
                tree = null,
                serializedTree = "[UNAVAILABLE] AntigravityAccessibilityService is not enabled.",
                frame = null,
                blockedReason = "Accessibility service not enabled"
            )

        val tree = service.captureSemanticTree()
        val blockReason = sensitiveAppShield.blockReason(tree.packageName, tree.isSecureWindow)
        if (blockReason != null) {
            return DeviceObservation(
                backend = backend,
                displayId = displayId,
                tree = null,
                serializedTree = "[SHIELDED] $blockReason",
                frame = null,
                blockedReason = blockReason
            )
        }

        val frame = if (captureFrame) {
            service.captureScreenshot(includeSetOfMark, tree)
                ?: mediaProjectionFallback.captureFrame(tree.screenWidthPx, tree.screenHeightPx)
        } else {
            null
        }

        val serialized = SemanticTreeSerializer.serialize(tree, redactor)
        return DeviceObservation(
            backend = backend,
            displayId = displayId,
            tree = tree,
            serializedTree = serialized,
            frame = frame
        )
    }

    override suspend fun tap(x: Int, y: Int, displayId: Int): Boolean =
        AccessibilityServiceBridge.currentService()?.performTap(x, y) ?: false

    override suspend fun doubleTap(x: Int, y: Int, displayId: Int): Boolean =
        AccessibilityServiceBridge.currentService()?.performDoubleTap(x, y) ?: false

    override suspend fun longPress(x: Int, y: Int, durationMs: Long, displayId: Int): Boolean =
        AccessibilityServiceBridge.currentService()?.performTap(x, y, durationMs.coerceAtLeast(650L)) ?: false

    override suspend fun swipe(
        startX: Int,
        startY: Int,
        endX: Int,
        endY: Int,
        durationMs: Long,
        displayId: Int
    ): Boolean = AccessibilityServiceBridge.currentService()
        ?.performSmoothSwipe(startX, startY, endX, endY, durationMs) ?: false

    override suspend fun typeText(text: String, pressEnter: Boolean, displayId: Int): Boolean =
        AccessibilityServiceBridge.currentService()?.injectText(text, pressEnter) ?: false

    override suspend fun pressKey(keyNameOrCode: String, displayId: Int): Boolean =
        when (keyNameOrCode.trim().uppercase()) {
            "BACK", "KEYCODE_BACK", "ESC", "ESCAPE" -> performGlobalAction(DeviceGlobalAction.BACK, displayId)
            "HOME", "KEYCODE_HOME" -> performGlobalAction(DeviceGlobalAction.HOME, displayId)
            "RECENTS", "KEYCODE_APP_SWITCH" -> performGlobalAction(DeviceGlobalAction.RECENTS, displayId)
            "ENTER", "KEYCODE_ENTER" -> AccessibilityServiceBridge.currentService()?.injectText("", pressEnter = true) ?: false
            else -> false
        }

    override suspend fun performGlobalAction(action: DeviceGlobalAction, displayId: Int): Boolean =
        AccessibilityServiceBridge.currentService()?.executeGlobal(action) ?: false

    override suspend fun launchApp(packageOrName: String, displayId: Int): Boolean {
        val pm = context.packageManager
        val raw = packageOrName.trim()
        val pkg = if (raw.contains('.')) {
            raw
        } else {
            val target = raw.lowercase()
            val launchables = pm.getInstalledApplications(0).filter { pm.getLaunchIntentForPackage(it.packageName) != null }
            launchables.firstOrNull { pm.getApplicationLabel(it).toString().trim().lowercase() == target }?.packageName
                ?: launchables.firstOrNull { pm.getApplicationLabel(it).toString().trim().lowercase().startsWith(target) }?.packageName
                ?: launchables.firstOrNull { pm.getApplicationLabel(it).toString().lowercase().contains(target) }?.packageName
        } ?: return false

        val intent = pm.getLaunchIntentForPackage(pkg) ?: return false
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return runCatching {
            context.startActivity(intent)
            true
        }.getOrDefault(false)
    }

    override suspend fun forceStopApp(packageName: String): Boolean {
        val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
            data = Uri.fromParts("package", packageName, null)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        return runCatching {
            context.startActivity(intent)
            true
        }.getOrDefault(false)
    }

    override suspend fun installApk(
        apkPath: String,
        launchPackageAfter: String?,
        displayId: Int
    ): ShellExecutionResult {
        val apkFile = File(apkPath)
        if (!apkFile.exists() || !apkFile.isFile) {
            return ShellExecutionResult(-1, "", "APK file not found: $apkPath")
        }
        return runCatching {
            val appCtx = context.applicationContext ?: context
            val installer = appCtx.packageManager.packageInstaller
            val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
                setSize(apkFile.length())
            }
            val sessionId = installer.createSession(params)
            val action = "${appCtx.packageName}.OMNI_INSTALL_$sessionId"
            val receiver = object : BroadcastReceiver() {
                override fun onReceive(ctx: Context?, intent: Intent?) {
                    runCatching { appCtx.unregisterReceiver(this) }
                    if (intent == null) return
                    val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
                    if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                        val confirmIntent = if (Build.VERSION.SDK_INT >= 33) {
                            intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                        } else {
                            @Suppress("DEPRECATION")
                            intent.getParcelableExtra(Intent.EXTRA_INTENT)
                        }
                        if (confirmIntent != null) {
                            confirmIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            runCatching { appCtx.startActivity(confirmIntent) }
                        }
                    } else if (status == PackageInstaller.STATUS_SUCCESS && !launchPackageAfter.isNullOrBlank()) {
                        val launch = appCtx.packageManager.getLaunchIntentForPackage(launchPackageAfter)
                        if (launch != null) {
                            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            runCatching { appCtx.startActivity(launch) }
                        }
                    }
                }
            }
            val filter = IntentFilter(action)
            if (Build.VERSION.SDK_INT >= 33) {
                appCtx.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
            } else {
                appCtx.registerReceiver(receiver, filter)
            }
            try {
                installer.openSession(sessionId).use { session ->
                    session.openWrite("base.apk", 0L, apkFile.length()).use { out ->
                        apkFile.inputStream().use { inp -> inp.copyTo(out) }
                        session.fsync(out)
                    }
                    val callbackIntent = Intent(action).setPackage(appCtx.packageName)
                    val piFlags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE
                    val sender = PendingIntent.getBroadcast(appCtx, sessionId, callbackIntent, piFlags).intentSender
                    session.commit(sender)
                }
            } catch (t: Throwable) {
                runCatching { appCtx.unregisterReceiver(receiver) }
                runCatching { installer.abandonSession(sessionId) }
                throw t
            }
            ShellExecutionResult(0, "Launched PackageInstaller session #$sessionId for ${apkFile.name}", "")
        }.getOrElse { err ->
            ShellExecutionResult(-1, "", err.message ?: "Failed to launch PackageInstaller")
        }
    }

    override suspend fun toggleSetting(namespace: String, key: String, value: String): ShellExecutionResult {
        val action = when (namespace.lowercase()) {
            "wifi" -> Settings.ACTION_WIFI_SETTINGS
            "bluetooth" -> Settings.ACTION_BLUETOOTH_SETTINGS
            "dnd" -> Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS
            else -> Settings.ACTION_SETTINGS
        }
        val intent = Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return runCatching {
            context.startActivity(intent)
            ShellExecutionResult(0, "Opened settings panel: $action (stock fallback without Shizuku)", "")
        }.getOrElse { err ->
            ShellExecutionResult(-1, "", err.message ?: "Failed to open settings")
        }
    }

    override suspend fun readLogcat(lines: Int, filterSpec: String?): String =
        runCatching {
            val proc = Runtime.getRuntime().exec(arrayOf("logcat", "-d", "-t", lines.coerceIn(10, 500).toString()))
            val out = proc.inputStream.bufferedReader().use { it.readText() }
            proc.waitFor()
            redactor.redact(out).redactedText
        }.getOrElse { "Logcat unavailable without Shizuku: ${it.message}" }

    override suspend fun listInstalledApps(): List<InstalledAppInfo> {
        val pm = context.packageManager
        return pm.getInstalledApplications(0).map { info ->
            InstalledAppInfo(
                packageName = info.packageName,
                label = runCatching { pm.getApplicationLabel(info).toString() }.getOrDefault(info.packageName),
                versionName = runCatching { pm.getPackageInfo(info.packageName, 0).versionName }.getOrNull(),
                isSystemApp = (info.flags and ApplicationInfo.FLAG_SYSTEM) != 0
            )
        }.sortedBy { it.label.lowercase() }
    }

    override fun cancelActiveGestures() {
        // Pending suspendCancellableCoroutine callers abort immediately on coroutine cancellation
    }
}
