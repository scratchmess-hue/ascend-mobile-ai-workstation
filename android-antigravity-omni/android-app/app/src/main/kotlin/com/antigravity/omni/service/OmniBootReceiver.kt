package com.antigravity.omni.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * Starts OmniPhoneMcpService automatically after device boot or package update
 * so VSCodroid / Antigravity can reconnect to 127.0.0.1:8788 without manual launch.
 */
class OmniBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val action = intent?.action ?: return
        if (action == Intent.ACTION_BOOT_COMPLETED || action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            runCatching { OmniPhoneMcpService.start(context) }
        }
    }
}
