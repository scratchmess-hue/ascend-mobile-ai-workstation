package com.antigravity.omni.core.devicecontrol.shizuku

import android.app.ActivityOptions
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.util.Base64
import com.antigravity.omni.core.model.ScreenFrame
import com.antigravity.omni.core.model.VirtualDisplayConfig
import com.antigravity.omni.core.model.VirtualDisplaySession
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import java.io.ByteArrayOutputStream
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

/**
 * Ghost Mode Virtual Display Session Manager.
 *
 * Allocates isolated VirtualDisplays (e.g., 1080x2400 @ 420dpi) backed directly by an ImageReader surface,
 * launches target apps onto that displayId via ActivityOptions.setLaunchDisplayId / Shizuku `am start --display`,
 * captures live JPEG frames directly from the ImageReader with zero MediaProjection prompts, and streams
 * frames to both Gemini Computer Use and the Live Ghost Viewport UI.
 */
class VirtualDisplaySessionManager(
    private val context: Context,
    private val shizukuShell: PrivilegedShellExecutor
) {
    private data class ActiveHolder(
        val session: VirtualDisplaySession,
        val virtualDisplay: VirtualDisplay,
        val imageReader: ImageReader,
        val frameFlow: MutableStateFlow<ScreenFrame?>
    )

    private val handlerThread = HandlerThread("OmniVirtualDisplayFrames").apply { start() }
    private val frameHandler = Handler(handlerThread.looper)
    private val holders = ConcurrentHashMap<String, ActiveHolder>()

    private val _sessions = MutableStateFlow<List<VirtualDisplaySession>>(emptyList())
    val sessions: StateFlow<List<VirtualDisplaySession>> = _sessions.asStateFlow()

    fun createSession(
        missionId: String,
        config: VirtualDisplayConfig = VirtualDisplayConfig()
    ): VirtualDisplaySession {
        val displayManager = context.getSystemService(Context.DISPLAY_SERVICE) as DisplayManager
        val sessionId = "vd-${UUID.randomUUID().toString().take(8)}"

        val imageReader = ImageReader.newInstance(
            config.widthPx,
            config.heightPx,
            PixelFormat.RGBA_8888,
            2
        )

        val flags = DisplayManager.VIRTUAL_DISPLAY_FLAG_PUBLIC or
            DisplayManager.VIRTUAL_DISPLAY_FLAG_OWN_CONTENT_ONLY or
            DisplayManager.VIRTUAL_DISPLAY_FLAG_PRESENTATION

        val virtualDisplay = displayManager.createVirtualDisplay(
            "${config.name}_$sessionId",
            config.widthPx,
            config.heightPx,
            config.densityDpi,
            imageReader.surface,
            flags
        ) ?: error("DisplayManager failed to allocate VirtualDisplay for $sessionId")

        val displayId = virtualDisplay.display.displayId
        val session = VirtualDisplaySession(
            sessionId = sessionId,
            displayId = displayId,
            missionId = missionId,
            config = config,
            createdAtMs = System.currentTimeMillis(),
            isActive = true
        )
        val frameFlow = MutableStateFlow<ScreenFrame?>(null)
        val holder = ActiveHolder(session, virtualDisplay, imageReader, frameFlow)
        holders[sessionId] = holder

        imageReader.setOnImageAvailableListener({ reader ->
            val frame = captureImageReaderFrame(reader, displayId, config.widthPx, config.heightPx)
            if (frame != null) {
                frameFlow.value = frame
            }
        }, frameHandler)

        refreshSessionList()
        return session
    }

    fun observeFrames(sessionId: String): StateFlow<ScreenFrame?>? = holders[sessionId]?.frameFlow?.asStateFlow()

    fun findSessionByDisplayId(displayId: Int): VirtualDisplaySession? =
        holders.values.firstOrNull { it.session.displayId == displayId }?.session

    fun latestFrameForDisplay(displayId: Int): ScreenFrame? {
        val holder = holders.values.firstOrNull { it.session.displayId == displayId } ?: return null
        val fresh = captureImageReaderFrame(
            holder.imageReader,
            displayId,
            holder.session.config.widthPx,
            holder.session.config.heightPx
        )
        if (fresh != null) {
            holder.frameFlow.value = fresh
        }
        return holder.frameFlow.value
    }

    /**
     * Launches an application directly onto the isolated VirtualDisplay using Shizuku `am start --display`
     * (primary, supports non-exported debug components too) with ActivityOptions.setLaunchDisplayId fallback.
     */
    suspend fun launchPackageOnDisplay(sessionId: String, packageName: String): Boolean {
        val holder = holders[sessionId] ?: return false
        val displayId = holder.session.displayId

        if (shizukuShell.isShizukuAuthorized()) {
            val resolvedComponent = resolveLaunchComponent(packageName)
            val cmd = if (resolvedComponent != null) {
                arrayOf("am", "start", "--display", displayId.toString(), "-n", resolvedComponent)
            } else {
                arrayOf(
                    "monkey", "-p", packageName,
                    "-c", "android.intent.category.LAUNCHER", "1"
                )
            }
            val result = shizukuShell.exec(cmd)
            if (result.succeeded) {
                holders[sessionId] = holder.copy(session = holder.session.copy(activePackage = packageName))
                refreshSessionList()
                return true
            }
        }

        // Fallback via Android ActivityOptions.setLaunchDisplayId
        val launchIntent = context.packageManager.getLaunchIntentForPackage(packageName) ?: return false
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_MULTIPLE_TASK)
        val opts = ActivityOptions.makeBasic().setLaunchDisplayId(displayId)
        return runCatching {
            context.startActivity(launchIntent, opts.toBundle())
            holders[sessionId] = holder.copy(session = holder.session.copy(activePackage = packageName))
            refreshSessionList()
            true
        }.getOrDefault(false)
    }

    fun releaseSession(sessionId: String) {
        val holder = holders.remove(sessionId) ?: return
        runCatching { holder.imageReader.setOnImageAvailableListener(null, null) }
        runCatching { holder.virtualDisplay.release() }
        runCatching { holder.imageReader.close() }
        refreshSessionList()
    }

    fun releaseAll() {
        holders.keys.toList().forEach { releaseSession(it) }
    }

    private fun resolveLaunchComponent(packageName: String): String? {
        val intent = context.packageManager.getLaunchIntentForPackage(packageName) ?: return null
        val comp = intent.component ?: return null
        return comp.flattenToShortString()
    }

    private fun captureImageReaderFrame(
        reader: ImageReader,
        displayId: Int,
        width: Int,
        height: Int
    ): ScreenFrame? {
        val image = runCatching { reader.acquireLatestImage() }.getOrNull() ?: return null
        return try {
            val plane = image.planes[0]
            val buffer = plane.buffer
            val pixelStride = plane.pixelStride
            val rowStride = plane.rowStride
            val rowPadding = rowStride - pixelStride * width
            val paddedBitmap = Bitmap.createBitmap(
                width + rowPadding / pixelStride,
                height,
                Bitmap.Config.ARGB_8888
            )
            paddedBitmap.copyPixelsFromBuffer(buffer)
            val cropped = if (paddedBitmap.width == width) {
                paddedBitmap
            } else {
                Bitmap.createBitmap(paddedBitmap, 0, 0, width, height).also { paddedBitmap.recycle() }
            }
            val out = ByteArrayOutputStream()
            cropped.compress(Bitmap.CompressFormat.JPEG, 78, out)
            cropped.recycle()
            ScreenFrame(
                displayId = displayId,
                widthPx = width,
                heightPx = height,
                mimeType = "image/jpeg",
                jpegBase64 = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP),
                capturedAtMs = System.currentTimeMillis()
            )
        } catch (_: Throwable) {
            null
        } finally {
            runCatching { image.close() }
        }
    }

    private fun refreshSessionList() {
        _sessions.update { holders.values.map { it.session }.sortedByDescending { it.createdAtMs } }
    }
}
