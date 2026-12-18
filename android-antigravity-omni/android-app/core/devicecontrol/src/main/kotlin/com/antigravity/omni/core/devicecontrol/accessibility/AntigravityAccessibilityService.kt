package com.antigravity.omni.core.devicecontrol.accessibility

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Path
import android.os.Build
import android.os.Bundle
import android.util.Base64
import android.view.Display
import android.view.KeyEvent
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import com.antigravity.omni.core.devicecontrol.DeviceGlobalAction
import com.antigravity.omni.core.model.ScreenFrame
import com.antigravity.omni.core.model.SemanticUiTree
import com.antigravity.omni.core.security.HardwareKillSwitch
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import java.io.ByteArrayOutputStream
import java.util.concurrent.atomic.AtomicReference
import kotlin.coroutines.resume

/**
 * Process-local bridge connecting the bound Android AccessibilityService to the orchestrator,
 * actuator, and HardwareKillSwitch without leaking Activity references.
 */
object AccessibilityServiceBridge {
    private val serviceRef = AtomicReference<AntigravityAccessibilityService?>(null)
    private val killSwitchRef = AtomicReference<HardwareKillSwitch?>(null)

    private val _connected = MutableStateFlow(false)
    val connected: StateFlow<Boolean> = _connected.asStateFlow()

    fun attachKillSwitch(killSwitch: HardwareKillSwitch) {
        killSwitchRef.set(killSwitch)
    }

    internal fun onServiceConnected(service: AntigravityAccessibilityService) {
        serviceRef.set(service)
        _connected.value = true
    }

    internal fun onServiceDisconnected(service: AntigravityAccessibilityService) {
        if (serviceRef.compareAndSet(service, null)) {
            _connected.value = false
        }
    }

    fun currentService(): AntigravityAccessibilityService? = serviceRef.get()
    fun currentKillSwitch(): HardwareKillSwitch? = killSwitchRef.get()
}

/**
 * Backend B Stock OS Takeover AccessibilityService:
 * - Intercepts Volume-Down double-press / long-hold via onKeyEvent -> HardwareKillSwitch (<50ms)
 * - Extracts compressed Semantic UI Trees with FLAG_SECURE window awareness
 * - Executes smooth Bézier gestures via dispatchGesture (tap, double-tap, long-press, swipe, pinch)
 * - Injects text via ACTION_SET_TEXT with ClipboardManager + ACTION_PASTE fallback
 * - Captures screenshots via AccessibilityService.takeScreenshot (API 30+)
 */
class AntigravityAccessibilityService : AccessibilityService() {

    private val _activePackage = MutableStateFlow("")
    val activePackage: StateFlow<String> = _activePackage.asStateFlow()

    override fun onServiceConnected() {
        super.onServiceConnected()
        AccessibilityServiceBridge.onServiceConnected(this)
        // Ensure Phone-MCP (:8788) starts automatically whenever Accessibility is connected
        runCatching {
            val intent = android.content.Intent()
                .setClassName(this, "com.antigravity.omni.service.OmniPhoneMcpService")
                .setAction("com.antigravity.omni.action.START_MCP")
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent)
            } else {
                startService(intent)
            }
        }
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        val pkg = event?.packageName?.toString()
        if (!pkg.isNullOrBlank()) {
            _activePackage.value = pkg
        }
    }

    override fun onInterrupt() {
        // Released cleanly when interrupted by system
    }

    override fun onUnbind(intent: android.content.Intent?): Boolean {
        AccessibilityServiceBridge.onServiceDisconnected(this)
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        AccessibilityServiceBridge.onServiceDisconnected(this)
        super.onDestroy()
    }

    override fun onKeyEvent(event: KeyEvent): Boolean {
        if (event.keyCode == KeyEvent.KEYCODE_VOLUME_DOWN) {
            val ks = AccessibilityServiceBridge.currentKillSwitch()
            if (ks != null) {
                val isDown = event.action == KeyEvent.ACTION_DOWN
                val triggered = ks.onVolumeDownEvent(isKeyDown = isDown, repeatCount = event.repeatCount)
                if (triggered) {
                    return true
                }
            }
        }
        return super.onKeyEvent(event)
    }

    fun captureSemanticTree(): SemanticUiTree {
        val metrics = resources.displayMetrics
        val root = rootInActiveWindow
        val secureWindow = runCatching {
            windows?.any { win ->
                win.isActive && win.root?.packageName == root?.packageName &&
                    win.title?.toString()?.contains("Password", ignoreCase = true) == true
            } ?: false
        }.getOrDefault(false)

        val title = runCatching {
            windows?.firstOrNull { it.isActive }?.title?.toString()
        }.getOrNull()

        return SemanticTreeSerializer.extractFromRoot(
            root = root,
            displayId = Display.DEFAULT_DISPLAY,
            screenWidthPx = metrics.widthPixels,
            screenHeightPx = metrics.heightPixels,
            isSecureWindow = secureWindow,
            windowTitle = title
        )
    }

    suspend fun captureScreenshot(
        includeSetOfMark: Boolean = false,
        tree: SemanticUiTree? = null
    ): ScreenFrame? {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return null
        return withTimeoutOrNull(3_000L) {
            suspendCancellableCoroutine { cont ->
                takeScreenshot(
                    Display.DEFAULT_DISPLAY,
                    mainExecutor,
                    object : TakeScreenshotCallback {
                        override fun onSuccess(screenshot: ScreenshotResult) {
                            val frame = runCatching {
                                val hwBitmap = Bitmap.wrapHardwareBuffer(
                                    screenshot.hardwareBuffer,
                                    screenshot.colorSpace
                                )
                                screenshot.hardwareBuffer.close()
                                if (hwBitmap == null) return@runCatching null
                                val soft = hwBitmap.copy(Bitmap.Config.ARGB_8888, false)
                                hwBitmap.recycle()
                                val finalBitmap = if (includeSetOfMark && tree != null) {
                                    SemanticTreeSerializer.renderSetOfMarkOverlay(soft, tree).also {
                                        soft.recycle()
                                    }
                                } else {
                                    soft
                                }
                                val out = ByteArrayOutputStream()
                                finalBitmap.compress(Bitmap.CompressFormat.JPEG, 78, out)
                                val w = finalBitmap.width
                                val h = finalBitmap.height
                                finalBitmap.recycle()
                                ScreenFrame(
                                    displayId = Display.DEFAULT_DISPLAY,
                                    widthPx = w,
                                    heightPx = h,
                                    mimeType = "image/jpeg",
                                    jpegBase64 = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP),
                                    capturedAtMs = System.currentTimeMillis()
                                )
                            }.getOrNull()
                            if (cont.isActive) cont.resume(frame)
                        }

                        override fun onFailure(errorCode: Int) {
                            if (cont.isActive) cont.resume(null)
                        }
                    }
                )
            }
        }
    }

    suspend fun performTap(x: Int, y: Int, durationMs: Long = 60L): Boolean {
        val path = Path().apply { moveTo(x.toFloat(), y.toFloat()) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs.coerceIn(20L, 5000L))
        return dispatchGestureSuspend(GestureDescription.Builder().addStroke(stroke).build())
    }

    suspend fun performDoubleTap(x: Int, y: Int): Boolean {
        val first = performTap(x, y, 50L)
        if (!first) return false
        delay(80L)
        return performTap(x, y, 50L)
    }

    suspend fun performSmoothSwipe(
        startX: Int,
        startY: Int,
        endX: Int,
        endY: Int,
        durationMs: Long = 320L
    ): Boolean {
        // Quadratic Bézier curve with subtle natural midpoint offset
        val midX = (startX + endX) / 2f + ((endY - startY) * 0.03f)
        val midY = (startY + endY) / 2f
        val path = Path().apply {
            moveTo(startX.toFloat(), startY.toFloat())
            quadTo(midX, midY, endX.toFloat(), endY.toFloat())
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs.coerceIn(80L, 3000L))
        return dispatchGestureSuspend(GestureDescription.Builder().addStroke(stroke).build())
    }

    suspend fun performPinch(
        centerX: Int,
        centerY: Int,
        startRadiusPx: Int,
        endRadiusPx: Int,
        durationMs: Long = 350L
    ): Boolean {
        val p1 = Path().apply {
            moveTo((centerX - startRadiusPx).toFloat(), centerY.toFloat())
            lineTo((centerX - endRadiusPx).toFloat(), centerY.toFloat())
        }
        val p2 = Path().apply {
            moveTo((centerX + startRadiusPx).toFloat(), centerY.toFloat())
            lineTo((centerX + endRadiusPx).toFloat(), centerY.toFloat())
        }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(p1, 0L, durationMs))
            .addStroke(GestureDescription.StrokeDescription(p2, 0L, durationMs))
            .build()
        return dispatchGestureSuspend(gesture)
    }

    /**
     * Injects text directly into the currently focused editable AccessibilityNodeInfo via
     * ACTION_SET_TEXT, falling back to ClipboardManager + ACTION_PASTE when needed.
     */
    fun injectText(text: String, pressEnter: Boolean = false): Boolean {
        val root = rootInActiveWindow ?: return false
        val target = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            ?: findFirstEditable(root)
            ?: return false

        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
        }
        var ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
        if (!ok) {
            val clipboard = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            clipboard.setPrimaryClip(ClipData.newPlainText("omni_input", text))
            target.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
            ok = target.performAction(AccessibilityNodeInfo.ACTION_PASTE)
        }
        if (ok && pressEnter && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            target.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
        }
        return ok
    }

    fun executeGlobal(action: DeviceGlobalAction): Boolean {
        val code = when (action) {
            DeviceGlobalAction.BACK -> GLOBAL_ACTION_BACK
            DeviceGlobalAction.HOME -> GLOBAL_ACTION_HOME
            DeviceGlobalAction.RECENTS -> GLOBAL_ACTION_RECENTS
            DeviceGlobalAction.NOTIFICATIONS -> GLOBAL_ACTION_NOTIFICATIONS
            DeviceGlobalAction.QUICK_SETTINGS -> GLOBAL_ACTION_QUICK_SETTINGS
        }
        return performGlobalAction(code)
    }

    private fun findFirstEditable(node: AccessibilityNodeInfo?): AccessibilityNodeInfo? {
        if (node == null) return null
        if (node.isEditable && node.isVisibleToUser) return node
        for (i in 0 until node.childCount) {
            val found = findFirstEditable(node.getChild(i))
            if (found != null) return found
        }
        return null
    }

    private suspend fun dispatchGestureSuspend(gesture: GestureDescription): Boolean =
        withTimeoutOrNull(6_000L) {
            suspendCancellableCoroutine { cont ->
                val dispatched = dispatchGesture(
                    gesture,
                    object : GestureResultCallback() {
                        override fun onCompleted(gestureDescription: GestureDescription?) {
                            if (cont.isActive) cont.resume(true)
                        }

                        override fun onCancelled(gestureDescription: GestureDescription?) {
                            if (cont.isActive) cont.resume(false)
                        }
                    },
                    null
                )
                if (!dispatched && cont.isActive) {
                    cont.resume(false)
                }
            }
        } ?: false
}
