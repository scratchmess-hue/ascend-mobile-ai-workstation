package com.antigravity.omni.core.devicecontrol.accessibility

import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.os.Handler
import android.os.HandlerThread
import android.util.Base64
import com.antigravity.omni.core.model.ScreenFrame
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import java.io.ByteArrayOutputStream
import kotlin.coroutines.resume

/**
 * MediaProjection single-frame screenshot fallback for Android devices where
 * AccessibilityService.takeScreenshot is unavailable or restricted.
 */
class MediaProjectionCaptureFallback(
    @Volatile private var mediaProjection: MediaProjection? = null
) {
    private val captureThread = HandlerThread("OmniMediaProjectionCapture").apply { start() }
    private val handler = Handler(captureThread.looper)

    fun attachMediaProjection(projection: MediaProjection?) {
        mediaProjection = projection
    }

    fun isReady(): Boolean = mediaProjection != null

    suspend fun captureFrame(widthPx: Int, heightPx: Int, densityDpi: Int = 420): ScreenFrame? {
        val projection = mediaProjection ?: return null
        return withTimeoutOrNull(3_000L) {
            suspendCancellableCoroutine { cont ->
                val reader = ImageReader.newInstance(widthPx, heightPx, PixelFormat.RGBA_8888, 2)
                val vd = projection.createVirtualDisplay(
                    "OmniMediaProjectionFallback",
                    widthPx,
                    heightPx,
                    densityDpi,
                    DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                    reader.surface,
                    null,
                    handler
                )

                fun cleanup() {
                    runCatching { reader.setOnImageAvailableListener(null, null) }
                    runCatching { vd?.release() }
                    runCatching { reader.close() }
                }

                reader.setOnImageAvailableListener({ r ->
                    val image = runCatching { r.acquireLatestImage() }.getOrNull() ?: return@setOnImageAvailableListener
                    val frame = try {
                        val plane = image.planes[0]
                        val pixelStride = plane.pixelStride
                        val rowStride = plane.rowStride
                        val rowPadding = rowStride - pixelStride * widthPx
                        val bmp = Bitmap.createBitmap(
                            widthPx + rowPadding / pixelStride,
                            heightPx,
                            Bitmap.Config.ARGB_8888
                        )
                        bmp.copyPixelsFromBuffer(plane.buffer)
                        val cropped = if (bmp.width == widthPx) bmp else {
                            Bitmap.createBitmap(bmp, 0, 0, widthPx, heightPx).also { bmp.recycle() }
                        }
                        val out = ByteArrayOutputStream()
                        cropped.compress(Bitmap.CompressFormat.JPEG, 78, out)
                        cropped.recycle()
                        ScreenFrame(
                            displayId = 0,
                            widthPx = widthPx,
                            heightPx = heightPx,
                            mimeType = "image/jpeg",
                            jpegBase64 = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP),
                            capturedAtMs = System.currentTimeMillis()
                        )
                    } catch (_: Throwable) {
                        null
                    } finally {
                        runCatching { image.close() }
                        cleanup()
                    }
                    if (cont.isActive) cont.resume(frame)
                }, handler)

                cont.invokeOnCancellation { cleanup() }
            }
        }
    }
}
