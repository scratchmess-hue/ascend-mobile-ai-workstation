package com.antigravity.omni.core.runtime

import com.antigravity.omni.core.devicecontrol.DeviceActuator
import com.antigravity.omni.core.devicecontrol.DeviceGlobalAction
import com.antigravity.omni.core.devicecontrol.DeviceObservation
import com.antigravity.omni.core.devicecontrol.DeviceToolRegistry
import com.antigravity.omni.core.devicecontrol.ShellExecutionResult
import com.antigravity.omni.core.devicecontrol.TieredDeviceActuatorRouter
import com.antigravity.omni.core.model.ActuatorBackend
import com.antigravity.omni.core.model.HunkDecision
import com.antigravity.omni.core.model.InstalledAppInfo
import com.antigravity.omni.core.security.ActionRiskClassifier
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.InMemoryAesSecretVault
import com.antigravity.omni.core.security.PiiSecretRedactor
import com.antigravity.omni.core.security.SensitiveAppShield
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import java.nio.file.Files

class Phase4RuntimeAndMcpTest {

    @Test
    fun `unified diff parser parses hunks and applies only accepted hunks`() {
        val rawDiff = """
            diff --git a/Checkout.kt b/Checkout.kt
            --- a/Checkout.kt
            +++ b/Checkout.kt
            @@ -1,4 +1,4 @@
             fun total(items: List<Int>): Int {
            -    return items.reduce { a, b -> a + b }
            +    return items.fold(0) { a, b -> a + b }
             }
        """.trimIndent()

        val parsed = UnifiedDiffParser.parse("shop", "abc123", rawDiff)
        assertEquals(1, parsed.files.size)
        assertEquals("Checkout.kt", parsed.files.first().filePath)
        val hunk = parsed.files.first().hunks.first()
        assertEquals(4, hunk.lines.size)

        val original = "fun total(items: List<Int>): Int {\n    return items.reduce { a, b -> a + b }\n}"
        val applied = UnifiedDiffParser.applyAcceptedHunks(
            original,
            listOf(hunk.copy(decision = HunkDecision.ACCEPTED))
        )
        assertTrue(applied.contains("items.fold(0)"))
        assertFalse(applied.contains("items.reduce"))

        val rejected = UnifiedDiffParser.applyAcceptedHunks(
            original,
            listOf(hunk.copy(decision = HunkDecision.REJECTED))
        )
        assertEquals(original, rejected)
    }

    @Test
    fun `local jgit runtime writes files, creates checkpoint, computes diff, and rolls back cleanly`() = runBlocking {
        val dir = Files.createTempDirectory("omni-jgit-test").toFile()
        try {
            val runtime = LocalJGitWorkspaceRuntime(dir)
            runtime.writeFile("src/App.kt", "val version = 1\n")
            val cp1 = runtime.gitCreateCheckpoint("initial")
            assertTrue(cp1.length >= 7)

            runtime.writeFile("src/App.kt", "val version = 2\n")
            val hits = runtime.searchCode("version = 2")
            assertEquals(1, hits.size)

            val diff = runtime.gitDiff()
            assertEquals(1, diff.files.size)

            assertTrue(runtime.gitRollback(cp1))
            assertEquals("val version = 1\n", runtime.readFile("src/App.kt"))
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun `phone mcp server exposes 22 android tools via JSON-RPC 2_0`() = runBlocking {
        val dummyActuator = object : DeviceActuator {
            override val backend = ActuatorBackend.SHIZUKU_VIRTUAL_DISPLAY
            override fun isAvailable() = true
            override suspend fun observe(displayId: Int, includeSetOfMark: Boolean) =
                DeviceObservation(backend, displayId, null, "DISPLAY=$displayId", null)
            override suspend fun tap(x: Int, y: Int, displayId: Int) = true
            override suspend fun doubleTap(x: Int, y: Int, displayId: Int) = true
            override suspend fun longPress(x: Int, y: Int, durationMs: Long, displayId: Int) = true
            override suspend fun swipe(startX: Int, startY: Int, endX: Int, endY: Int, durationMs: Long, displayId: Int) = true
            override suspend fun typeText(text: String, pressEnter: Boolean, displayId: Int) = true
            override suspend fun pressKey(keyNameOrCode: String, displayId: Int) = true
            override suspend fun performGlobalAction(action: DeviceGlobalAction, displayId: Int) = true
            override suspend fun launchApp(packageOrName: String, displayId: Int) = true
            override suspend fun forceStopApp(packageName: String) = true
            override suspend fun installApk(apkPath: String, launchPackageAfter: String?, displayId: Int) = ShellExecutionResult(0, "ok", "")
            override suspend fun toggleSetting(namespace: String, key: String, value: String) = ShellExecutionResult(0, "ok", "")
            override suspend fun readLogcat(lines: Int, filterSpec: String?) = ""
            override suspend fun listInstalledApps() = listOf(InstalledAppInfo("com.whatsapp", "WhatsApp"))
            override fun cancelActiveGestures() {}
        }

        val shield = SensitiveAppShield()
        val registry = DeviceToolRegistry(
            context = null,
            router = TieredDeviceActuatorRouter(dummyActuator, dummyActuator),
            riskClassifier = ActionRiskClassifier(shield),
            approvalGate = ApprovalGateCoordinator(),
            killSwitch = HardwareKillSwitch(),
            redactor = PiiSecretRedactor()
        )
        val server = PhoneMcpServer(registry, InMemoryAesSecretVault())

        val initResp = server.handleJsonRpc("""{"jsonrpc":"2.0","id":"1","method":"initialize"}""")
        assertNull(initResp.error)
        assertEquals("android-antigravity-omni-phone-mcp", initResp.result!!.jsonObject["serverInfo"]!!.jsonObject["name"]!!.jsonPrimitive.content)

        val listResp = server.handleJsonRpc("""{"jsonrpc":"2.0","id":"2","method":"tools/list"}""")
        assertEquals(26, listResp.result!!.jsonObject["tools"]!!.jsonArray.size)

        val callResp = server.handleJsonRpc(
            """{"jsonrpc":"2.0","id":"3","method":"tools/call","params":{"name":"app_list_installed","arguments":{}}}"""
        )
        assertNull(callResp.error)
        val text = callResp.result!!.jsonObject["content"]!!.jsonArray.first().jsonObject["text"]!!.jsonPrimitive.content
        assertTrue(text.contains("com.whatsapp"))
    }
}
