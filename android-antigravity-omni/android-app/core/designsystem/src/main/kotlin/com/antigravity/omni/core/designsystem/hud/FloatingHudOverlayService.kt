package com.antigravity.omni.core.designsystem.hud

import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.IBinder
import android.provider.Settings
import android.view.Gravity
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import com.antigravity.omni.core.model.KillSwitchTrigger
import com.antigravity.omni.core.security.HardwareKillSwitch
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.concurrent.atomic.AtomicReference

object FloatingHudBridge {
    private val killSwitchRef = AtomicReference<HardwareKillSwitch?>(null)
    private val pauseCallbackRef = AtomicReference<(() -> Unit)?>(null)
    private val _intentText = MutableStateFlow("Standing by...")
    val intentText: StateFlow<String> = _intentText.asStateFlow()

    fun bind(killSwitch: HardwareKillSwitch, onPauseTakeOver: () -> Unit) {
        killSwitchRef.set(killSwitch)
        pauseCallbackRef.set(onPauseTakeOver)
    }

    fun updateIntent(text: String) {
        _intentText.value = text
    }

    internal fun triggerHalt() {
        killSwitchRef.get()?.triggerHalt(KillSwitchTrigger.FLOATING_HUD_HALT_PILL, "User tapped Floating HUD HALT pill")
    }

    internal fun triggerPauseTakeOver() {
        pauseCallbackRef.get()?.invoke()
    }
}

/**
 * Floating System Overlay HUD (`SYSTEM_ALERT_WINDOW`):
 * Renders a compact OLED glass pill showing the live agent intent ("Tapping 'Send' in WhatsApp..."),
 * a Pause / Take Over button, and a bright coral instant HALT pill wired directly to HardwareKillSwitch.
 */
class FloatingHudOverlayService : Service() {

    private var windowManager: WindowManager? = null
    private var hudContainer: LinearLayout? = null
    private var intentLabel: TextView? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        if (!Settings.canDrawOverlays(this)) {
            stopSelf()
            return
        }
        windowManager = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        attachOverlayPill()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        intent?.getStringExtra(EXTRA_INTENT_TEXT)?.let { txt ->
            FloatingHudBridge.updateIntent(txt)
            intentLabel?.text = txt
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        hudContainer?.let { view -> runCatching { windowManager?.removeView(view) } }
        hudContainer = null
        super.onDestroy()
    }

    private fun attachOverlayPill() {
        val bg = GradientDrawable().apply {
            setColor(Color.argb(230, 11, 13, 18))
            cornerRadius = 48f
            setStroke(3, Color.rgb(0, 229, 255))
        }

        val container = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = bg
            setPadding(28, 16, 20, 16)
        }

        val label = TextView(this).apply {
            text = FloatingHudBridge.intentText.value
            setTextColor(Color.rgb(243, 246, 252))
            textSize = 13f
            maxLines = 1
        }
        intentLabel = label

        val pauseBtn = Button(this).apply {
            text = "Take Over"
            textSize = 11f
            setTextColor(Color.rgb(0, 229, 255))
            setBackgroundColor(Color.TRANSPARENT)
            setOnClickListener { FloatingHudBridge.triggerPauseTakeOver() }
        }

        val haltBg = GradientDrawable().apply {
            setColor(Color.rgb(255, 82, 82))
            cornerRadius = 32f
        }
        val haltBtn = Button(this).apply {
            text = "HALT"
            textSize = 12f
            setTextColor(Color.WHITE)
            background = haltBg
            setPadding(22, 8, 22, 8)
            setOnClickListener {
                FloatingHudBridge.triggerHalt()
                stopSelf()
            }
        }

        container.addView(label)
        container.addView(pauseBtn)
        container.addView(haltBtn)

        val overlayType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        } else {
            @Suppress("DEPRECATION")
            WindowManager.LayoutParams.TYPE_PHONE
        }
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            overlayType,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            y = 110
        }

        windowManager?.addView(container, params)
        hudContainer = container
    }

    companion object {
        const val EXTRA_INTENT_TEXT = "extra_intent_text"
    }
}
