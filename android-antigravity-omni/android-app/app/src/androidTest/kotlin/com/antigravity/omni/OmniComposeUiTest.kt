package com.antigravity.omni

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import com.antigravity.omni.core.designsystem.a2ui.A2UISurfaceRenderer
import com.antigravity.omni.core.designsystem.theme.AntigravityOmniTheme
import com.antigravity.omni.core.model.A2UIAccent
import com.antigravity.omni.core.model.A2UIComponent
import com.antigravity.omni.core.model.A2UIComponentType
import com.antigravity.omni.core.model.A2UISurface
import com.antigravity.omni.core.model.ExecutionSurface
import com.antigravity.omni.core.model.Mission
import com.antigravity.omni.core.model.MissionKind
import com.antigravity.omni.core.model.MissionStatus
import com.antigravity.omni.feature.orbit.OrbitScreen
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

/**
 * Jetpack Compose UI verification suite covering Orbit Mission Control and A2UI surface rendering.
 */
class OmniComposeUiTest {

    @get:Rule
    val composeRule = createComposeRule()

    @Test
    fun orbitScreenRendersParallelMissionCardsAndHaltControl() {
        var halted = false
        val sampleMissions = listOf(
            Mission(
                id = "m-1",
                title = "Fix Checkout Bug",
                prompt = "Fix cart total crash",
                kind = MissionKind.HYBRID,
                status = MissionStatus.RUNNING,
                surface = ExecutionSurface.GHOST_VIRTUAL_DISPLAY,
                displaySessionId = "#2",
                currentIntent = "Testing APK on Ghost Display #2",
                progressFraction = 0.6f,
                createdAtMs = 1L,
                updatedAtMs = 2L
            )
        )

        composeRule.setContent {
            AntigravityOmniTheme {
                OrbitScreen(
                    missions = sampleMissions,
                    pendingApprovals = emptyList(),
                    killSwitchHalted = false,
                    onPauseMission = {},
                    onResumeMission = {},
                    onRollbackMission = {},
                    onApproveRequest = {},
                    onDenyRequest = {},
                    onHaltAll = { halted = true },
                    onResetKillSwitch = {}
                )
            }
        }

        composeRule.onNodeWithText("Orbit Mission Control").assertIsDisplayed()
        composeRule.onNodeWithText("Fix Checkout Bug").assertIsDisplayed()
        composeRule.onNodeWithText("Ghost Display #2").assertIsDisplayed()
        composeRule.onNodeWithText("HALT ALL").performClick()
        assertEquals(true, halted)
    }

    @Test
    fun a2uiRendererDispatchesStructuredActions() {
        var triggeredAction: String? = null
        val surface = A2UISurface(
            surfaceId = "s-1",
            title = "Approve WhatsApp Reply",
            accent = A2UIAccent.AMBER,
            root = A2UIComponent(
                id = "root",
                type = A2UIComponentType.COLUMN,
                children = listOf(
                    A2UIComponent(id = "preview", type = A2UIComponentType.ACTION_PREVIEW, label = "Target", value = "Sam — APK Link"),
                    A2UIComponent(id = "btn", type = A2UIComponentType.BUTTON, label = "Send Reply", actionId = "send_reply")
                )
            )
        )

        composeRule.setContent {
            AntigravityOmniTheme {
                A2UISurfaceRenderer(
                    surface = surface,
                    onAction = { id, _ -> triggeredAction = id }
                )
            }
        }

        composeRule.onNodeWithText("Approve WhatsApp Reply").assertIsDisplayed()
        composeRule.onNodeWithText("Send Reply").performClick()
        assertEquals("send_reply", triggeredAction)
    }
}
