package com.antigravity.omni.feature.platform.assistant

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.service.voice.VoiceInteractionService
import android.service.voice.VoiceInteractionSession
import android.service.voice.VoiceInteractionSessionService

/**
 * Optional Digital Assistant entry point (long-press power button / corner swipe).
 * Launches Antigravity Omni directly into Live Voice & Screen assist mode.
 */
class OmniVoiceInteractionService : VoiceInteractionService() {
    override fun onReady() {
        super.onReady()
    }
}

class OmniVoiceInteractionSessionService : VoiceInteractionSessionService() {
    override fun onNewSession(args: Bundle?): VoiceInteractionSession =
        OmniVoiceInteractionSession(this)
}

class OmniVoiceInteractionSession(context: Context) : VoiceInteractionSession(context) {
    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        val launch = Intent(Intent.ACTION_ASSIST).apply {
            setPackage(context.packageName)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            putExtra(EXTRA_LAUNCH_LIVE_VOICE, true)
        }
        runCatching { context.startActivity(launch) }
        hide()
    }

    companion object {
        const val EXTRA_LAUNCH_LIVE_VOICE = "com.antigravity.omni.EXTRA_LAUNCH_LIVE_VOICE"
    }
}
