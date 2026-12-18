package com.antigravity.omni.core.brain

import com.antigravity.omni.core.security.ActionRiskClassifier
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.PiiSecretRedactor
import com.antigravity.omni.core.security.SecretVault
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import io.ktor.client.HttpClient
import io.ktor.client.engine.okhttp.OkHttp
import io.ktor.client.plugins.contentnegotiation.ContentNegotiation
import io.ktor.client.plugins.websocket.WebSockets
import io.ktor.serialization.kotlinx.json.json
import kotlinx.serialization.json.Json
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object BrainModule {

    @Provides
    @Singleton
    fun provideHttpClient(): HttpClient = HttpClient(OkHttp) {
        install(WebSockets)
        install(ContentNegotiation) {
            json(Json { ignoreUnknownKeys = true; encodeDefaults = true })
        }
    }

    @Provides
    @Singleton
    fun provideOnDeviceNanoReflexEngine(
        redactor: PiiSecretRedactor
    ): OnDeviceNanoReflexEngine = OnDeviceNanoReflexEngine(redactor)

    @Provides
    @Singleton
    fun provideComputerUseTransport(
        httpClient: HttpClient,
        vault: SecretVault
    ): ComputerUseTransport = GeminiComputerUseClient(httpClient, vault)

    @Provides
    @Singleton
    fun provideComputerUseMobileLoop(
        transport: ComputerUseTransport,
        riskClassifier: ActionRiskClassifier,
        approvalGate: ApprovalGateCoordinator,
        killSwitch: HardwareKillSwitch,
        redactor: PiiSecretRedactor,
        nanoEngine: OnDeviceNanoReflexEngine
    ): ComputerUseMobileLoop = ComputerUseMobileLoop(
        transport = transport,
        riskClassifier = riskClassifier,
        approvalGate = approvalGate,
        killSwitch = killSwitch,
        redactor = redactor,
        localReflexRedactor = nanoEngine
    )

    @Provides
    @Singleton
    fun provideMultiProviderLlmRouter(
        httpClient: HttpClient,
        vault: SecretVault,
        nanoEngine: OnDeviceNanoReflexEngine
    ): MultiProviderLlmRouter = MultiProviderLlmRouter(httpClient, vault, nanoEngine)

    @Provides
    @Singleton
    fun provideGeminiLiveSession(
        httpClient: HttpClient,
        vault: SecretVault
    ): GeminiLiveVoiceScreenSession = GeminiLiveVoiceScreenSession(httpClient, vault)
}
