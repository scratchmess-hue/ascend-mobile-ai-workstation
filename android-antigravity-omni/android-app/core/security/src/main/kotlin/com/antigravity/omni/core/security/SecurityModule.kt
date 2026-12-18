package com.antigravity.omni.core.security

import android.content.Context
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object SecurityModule {

    @Provides
    @Singleton
    fun provideSensitiveAppShield(): SensitiveAppShield = SensitiveAppShield()

    @Provides
    @Singleton
    fun provideActionRiskClassifier(
        shield: SensitiveAppShield
    ): ActionRiskClassifier = ActionRiskClassifier(shield)

    @Provides
    @Singleton
    fun providePiiSecretRedactor(): PiiSecretRedactor = PiiSecretRedactor()

    @Provides
    @Singleton
    fun provideSecretVault(
        @ApplicationContext context: Context
    ): SecretVault = AndroidKeystoreSecretVault(context)

    @Provides
    @Singleton
    fun provideHardwareKillSwitch(): HardwareKillSwitch = HardwareKillSwitch()

    @Provides
    @Singleton
    fun provideApprovalGateCoordinator(): ApprovalGateCoordinator = ApprovalGateCoordinator()
}
