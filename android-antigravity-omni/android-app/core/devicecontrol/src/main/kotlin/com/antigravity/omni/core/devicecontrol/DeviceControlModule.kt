package com.antigravity.omni.core.devicecontrol

import android.content.Context
import com.antigravity.omni.core.devicecontrol.accessibility.AccessibilityDeviceActuator
import com.antigravity.omni.core.devicecontrol.accessibility.AccessibilityServiceBridge
import com.antigravity.omni.core.devicecontrol.accessibility.MediaProjectionCaptureFallback
import com.antigravity.omni.core.devicecontrol.shizuku.PrivilegedShellExecutor
import com.antigravity.omni.core.devicecontrol.shizuku.ShizukuDeviceActuator
import com.antigravity.omni.core.devicecontrol.shizuku.ShizukuShellBridge
import com.antigravity.omni.core.devicecontrol.shizuku.VirtualDisplaySessionManager
import com.antigravity.omni.core.security.ActionRiskClassifier
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.PiiSecretRedactor
import com.antigravity.omni.core.security.SensitiveAppShield
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object DeviceControlModule {

    @Provides
    @Singleton
    fun providePrivilegedShellExecutor(): PrivilegedShellExecutor = ShizukuShellBridge()

    @Provides
    @Singleton
    fun provideVirtualDisplaySessionManager(
        @ApplicationContext context: Context,
        shell: PrivilegedShellExecutor
    ): VirtualDisplaySessionManager = VirtualDisplaySessionManager(context, shell)

    @Provides
    @Singleton
    fun provideMediaProjectionFallback(): MediaProjectionCaptureFallback = MediaProjectionCaptureFallback()

    @Provides
    @Singleton
    fun provideTieredActuatorRouter(
        @ApplicationContext context: Context,
        shell: PrivilegedShellExecutor,
        virtualDisplays: VirtualDisplaySessionManager,
        mediaProjectionFallback: MediaProjectionCaptureFallback,
        shield: SensitiveAppShield,
        redactor: PiiSecretRedactor,
        killSwitch: HardwareKillSwitch
    ): TieredDeviceActuatorRouter {
        AccessibilityServiceBridge.attachKillSwitch(killSwitch)
        val shizuku = ShizukuDeviceActuator(context, shell, virtualDisplays, shield, redactor)
        val accessibility = AccessibilityDeviceActuator(context, mediaProjectionFallback, shield, redactor)
        val router = TieredDeviceActuatorRouter(shizuku, accessibility)
        killSwitch.registerAbortHook { router.emergencyCancelAll() }
        return router
    }

    @Provides
    @Singleton
    fun provideDeviceToolRegistry(
        @ApplicationContext context: Context,
        router: TieredDeviceActuatorRouter,
        riskClassifier: ActionRiskClassifier,
        approvalGate: ApprovalGateCoordinator,
        killSwitch: HardwareKillSwitch,
        redactor: PiiSecretRedactor
    ): DeviceToolRegistry = DeviceToolRegistry(
        context = context,
        router = router,
        riskClassifier = riskClassifier,
        approvalGate = approvalGate,
        killSwitch = killSwitch,
        redactor = redactor
    )
}
