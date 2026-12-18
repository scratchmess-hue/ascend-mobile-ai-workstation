package com.antigravity.omni.core.runtime

import android.content.Context
import com.antigravity.omni.core.devicecontrol.DeviceToolRegistry
import com.antigravity.omni.core.security.SecretVault
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import io.ktor.client.HttpClient
import java.io.File
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object RuntimeModule {

    @Provides
    @Singleton
    fun provideRemoteSandboxClient(
        @ApplicationContext context: Context,
        httpClient: HttpClient,
        vault: SecretVault
    ): RemoteSandboxClient = RemoteSandboxClient(
        httpClient = httpClient,
        secretVault = vault,
        stagingDir = File(context.cacheDir, "apks")
    )

    @Provides
    @Singleton
    fun provideLocalJGitRuntime(
        @ApplicationContext context: Context
    ): LocalJGitWorkspaceRuntime = LocalJGitWorkspaceRuntime(
        workspaceDir = File(context.filesDir, "workspaces/default"),
        context = context
    )

    @Provides
    @Singleton
    fun provideOmniMcpClient(
        httpClient: HttpClient,
        sandboxClient: RemoteSandboxClient
    ): OmniMcpClient = OmniMcpClient(httpClient, sandboxClient)

    @Provides
    @Singleton
    fun providePhoneMcpServer(
        deviceTools: DeviceToolRegistry,
        vault: SecretVault
    ): PhoneMcpServer = PhoneMcpServer(deviceTools, vault)
}
