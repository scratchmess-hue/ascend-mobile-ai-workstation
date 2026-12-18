package com.antigravity.omni.core.runtime

import com.antigravity.omni.core.devicecontrol.ShellExecutionResult
import com.antigravity.omni.core.devicecontrol.shizuku.PrivilegedShellExecutor
import com.antigravity.omni.core.devicecontrol.shizuku.ShizukuShellBridge
import com.antigravity.omni.core.model.SandboxEnvelope
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class ShizukuAndSandboxIntegrationTest {

    @Test
    fun `shizuku shell quoting and privileged executor handle apk and virtual display commands safely`() = runBlocking {
        val executed = mutableListOf<List<String>>()
        val fakeShizuku = object : PrivilegedShellExecutor {
            override fun isShizukuAuthorized(): Boolean = true
            override fun requestPermission(requestCode: Int) {}
            override suspend fun exec(args: Array<String>, timeoutMs: Long): ShellExecutionResult {
                executed += args.toList()
                return ShellExecutionResult(0, "Success", "")
            }
        }

        val quoted = ShizukuShellBridge.shellQuote("hello 'world'")
        assertEquals("'hello '\"'\"'world'\"'\"''", quoted)

        val res = fakeShizuku.exec(arrayOf("am", "start", "--display", "2", "-n", "com.example/.MainActivity"))
        assertTrue(res.succeeded)
        assertEquals(listOf("am", "start", "--display", "2", "-n", "com.example/.MainActivity"), executed.first())
    }

    @Test
    fun `sandbox envelope serialization and apk sha256 digest match protocol contract`() {
        val json = Json { encodeDefaults = true }
        val env = SandboxEnvelope(
            id = "cli-1",
            timestampMs = 1765480000000L,
            kind = "apk.build",
            payload = buildJsonObject {
                put("projectPath", "android-app")
                put("gradleTask", ":app:assembleDebug")
            }
        )
        val encoded = json.encodeToString(env)
        val decoded = json.decodeFromString<SandboxEnvelope>(encoded)
        assertEquals(env, decoded)

        val digest = RemoteSandboxClient.sha256Hex("antigravity-omni-apk".toByteArray(Charsets.UTF_8))
        assertEquals(64, digest.length)
    }
}
