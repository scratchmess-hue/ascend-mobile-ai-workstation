package com.antigravity.omni.feature.platform.appfunctions

import androidx.appfunctions.AppFunctionElementNotFoundException
import androidx.appfunctions.AppFunctionInvalidArgumentException
import androidx.appfunctions.AppFunctionPermissionRequiredException
import com.antigravity.omni.core.database.InMemoryOmniRepository
import com.antigravity.omni.core.model.ArtifactRecord
import com.antigravity.omni.core.model.ArtifactStatus
import com.antigravity.omni.core.model.ArtifactType
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.SensitiveAppShield
import kotlinx.coroutines.runBlocking
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertThrows
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class OmniAppFunctionsTest {

    @Test
    fun `appfunctions launch missions, approve artifacts, and map errors to AppFunctionException`() = runBlocking {
        val repo = InMemoryOmniRepository()
        val appFunctions = OmniAppFunctions(
            repository = repo,
            sensitiveAppShield = SensitiveAppShield(),
            killSwitch = HardwareKillSwitch()
        )

        val coding = appFunctions.launchCodingMission("Fix checkout crash", "/workspace/shop")
        assertTrue(coding.missionId.startsWith("m-code-"))

        val dev = appFunctions.runDeviceAutomation("Open WhatsApp and check bug report", "com.whatsapp", true)
        assertEquals("GHOST_VIRTUAL_DISPLAY", dev.surface)

        // Sensitive banking package throws AppFunctionPermissionRequiredException
        assertThrows(AppFunctionPermissionRequiredException::class.java) {
            runBlocking {
                appFunctions.runDeviceAutomation("Check balance", "com.chase.sig.android")
            }
        }

        // Empty prompt throws AppFunctionInvalidArgumentException
        assertThrows(AppFunctionInvalidArgumentException::class.java) {
            runBlocking { appFunctions.launchCodingMission("   ") }
        }

        // Unknown artifact throws AppFunctionElementNotFoundException
        assertThrows(AppFunctionElementNotFoundException::class.java) {
            runBlocking { appFunctions.approvePendingArtifact("missing-id") }
        }

        repo.upsertArtifact(
            ArtifactRecord(
                id = "art-7",
                missionId = coding.missionId,
                type = ArtifactType.IMPLEMENTATION_PLAN,
                title = "Checkout Fix Plan",
                summary = "3 steps",
                payloadJson = "{}",
                createdAtMs = 1L,
                updatedAtMs = 1L
            )
        )
        val approved = appFunctions.approvePendingArtifact("art-7", approved = true, feedback = "Ship it")
        assertEquals(ArtifactStatus.APPROVED.name, approved.newStatus)

        val summary = appFunctions.summarizeActiveAgents()
        assertEquals(0, summary.pendingArtifactsCount)
    }
}
