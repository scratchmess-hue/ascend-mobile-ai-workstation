package com.antigravity.omni

import android.app.Application
import com.antigravity.omni.feature.platform.notifications.OmniNotificationCenter
import dagger.hilt.android.HiltAndroidApp

@HiltAndroidApp
class OmniApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        OmniNotificationCenter(this).ensureChannels()
    }
}
