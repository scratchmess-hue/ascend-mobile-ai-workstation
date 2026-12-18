package com.antigravity.omni.core.devicecontrol

import com.antigravity.omni.core.model.ActuatorBackend
import com.antigravity.omni.core.model.InstalledAppInfo
import com.antigravity.omni.core.model.ScreenFrame
import com.antigravity.omni.core.model.SemanticUiTree

enum class DeviceGlobalAction {
    BACK,
    HOME,
    RECENTS,
    NOTIFICATIONS,
    QUICK_SETTINGS
}

data class DeviceObservation(
    val backend: ActuatorBackend,
    val displayId: Int,
    val tree: SemanticUiTree?,
    val serializedTree: String,
    val frame: ScreenFrame?,
    val blockedReason: String? = null
)

data class ShellExecutionResult(
    val exitCode: Int,
    val stdout: String,
    val stderr: String
) {
    val succeeded: Boolean get() = exitCode == 0
}

/**
 * Unified full-device control interface backed either by rootless Shizuku (Ghost Virtual Display
 * or Physical Display) or Stock OS Accessibility + Notifications + MediaProjection.
 */
interface DeviceActuator {
    val backend: ActuatorBackend
    fun isAvailable(): Boolean

    suspend fun observe(displayId: Int = 0, includeSetOfMark: Boolean = false): DeviceObservation
    suspend fun observeTreeOnly(displayId: Int = 0): DeviceObservation = observe(displayId, false)
    suspend fun tap(x: Int, y: Int, displayId: Int = 0): Boolean
    suspend fun doubleTap(x: Int, y: Int, displayId: Int = 0): Boolean
    suspend fun longPress(x: Int, y: Int, durationMs: Long = 1200L, displayId: Int = 0): Boolean
    suspend fun swipe(startX: Int, startY: Int, endX: Int, endY: Int, durationMs: Long = 320L, displayId: Int = 0): Boolean
    suspend fun typeText(text: String, pressEnter: Boolean = false, displayId: Int = 0): Boolean
    suspend fun pressKey(keyNameOrCode: String, displayId: Int = 0): Boolean
    suspend fun performGlobalAction(action: DeviceGlobalAction, displayId: Int = 0): Boolean
    suspend fun launchApp(packageOrName: String, displayId: Int = 0): Boolean
    suspend fun forceStopApp(packageName: String): Boolean
    suspend fun installApk(apkPath: String, launchPackageAfter: String? = null, displayId: Int = 0): ShellExecutionResult
    suspend fun toggleSetting(namespace: String, key: String, value: String): ShellExecutionResult
    suspend fun readLogcat(lines: Int = 120, filterSpec: String? = null): String
    suspend fun listInstalledApps(): List<InstalledAppInfo>
    fun cancelActiveGestures()
}

/**
 * Automatically selects the highest-privilege authorized backend on the device:
 * 1. Shizuku + Virtual Display (Ghost Mode)
 * 2. Shizuku Physical Display
 * 3. Stock OS Accessibility + Notifications + MediaProjection
 */
class TieredDeviceActuatorRouter(
    private val shizukuActuator: DeviceActuator,
    private val accessibilityActuator: DeviceActuator
) {
    fun resolveBestActuator(preferGhostVirtualDisplay: Boolean = true): DeviceActuator {
        if (shizukuActuator.isAvailable()) {
            return shizukuActuator
        }
        if (accessibilityActuator.isAvailable()) {
            return accessibilityActuator
        }
        return if (preferGhostVirtualDisplay) shizukuActuator else accessibilityActuator
    }

    fun activeBackend(): ActuatorBackend = when {
        shizukuActuator.isAvailable() -> shizukuActuator.backend
        accessibilityActuator.isAvailable() -> accessibilityActuator.backend
        else -> ActuatorBackend.UNAVAILABLE
    }

    fun emergencyCancelAll() {
        runCatching { shizukuActuator.cancelActiveGestures() }
        runCatching { accessibilityActuator.cancelActiveGestures() }
    }
}
