package com.antigravity.omni.core.devicecontrol.shizuku

import android.content.pm.PackageManager
import com.antigravity.omni.core.devicecontrol.ShellExecutionResult
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import rikka.shizuku.Shizuku
import java.io.BufferedReader
import java.io.InputStreamReader
import java.lang.reflect.Method

interface PrivilegedShellExecutor {
    fun isShizukuAuthorized(): Boolean
    fun requestPermission(requestCode: Int = 9401)
    suspend fun exec(args: Array<String>, timeoutMs: Long = 15_000L): ShellExecutionResult
    suspend fun execShell(command: String, timeoutMs: Long = 15_000L): ShellExecutionResult =
        exec(arrayOf("sh", "-c", command), timeoutMs)
}

/**
 * Rootless UID 2000 ADB-privileged shell bridge via Shizuku Binder APIs.
 * Uses reflection-guarded Shizuku.newProcess invocation to remain binary-compatible across Shizuku 13.x.
 */
class ShizukuShellBridge : PrivilegedShellExecutor {

    @Volatile
    private var activeProcess: Process? = null

    override fun isShizukuAuthorized(): Boolean = runCatching {
        Shizuku.pingBinder() &&
            !Shizuku.isPreV11() &&
            Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
    }.getOrDefault(false)

    override fun requestPermission(requestCode: Int) {
        runCatching {
            if (Shizuku.pingBinder() && Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED) {
                Shizuku.requestPermission(requestCode)
            }
        }
    }

    override suspend fun exec(args: Array<String>, timeoutMs: Long): ShellExecutionResult =
        withContext(Dispatchers.IO) {
            if (!isShizukuAuthorized()) {
                return@withContext ShellExecutionResult(
                    exitCode = -1,
                    stdout = "",
                    stderr = "Shizuku binder unavailable or permission not granted."
                )
            }
            withTimeout(timeoutMs) {
                val proc = startShizukuProcess(args)
                    ?: return@withTimeout ShellExecutionResult(
                        exitCode = -2,
                        stdout = "",
                        stderr = "Failed to invoke Shizuku.newProcess."
                    )
                activeProcess = proc
                try {
                    val stdout = BufferedReader(InputStreamReader(proc.inputStream)).use { it.readText() }
                    val stderr = BufferedReader(InputStreamReader(proc.errorStream)).use { it.readText() }
                    val code = proc.waitFor()
                    ShellExecutionResult(exitCode = code, stdout = stdout.trimEnd(), stderr = stderr.trimEnd())
                } finally {
                    if (activeProcess === proc) activeProcess = null
                    runCatching { proc.destroy() }
                }
            }
        }

    fun abortRunningCommand() {
        runCatching { activeProcess?.destroyForcibly() }
        activeProcess = null
    }

    private fun startShizukuProcess(args: Array<String>): Process? = runCatching {
        val method: Method = Shizuku::class.java.getDeclaredMethod(
            "newProcess",
            Array<String>::class.java,
            Array<String>::class.java,
            String::class.java
        )
        method.isAccessible = true
        method.invoke(null, args, null, null) as? Process
    }.getOrNull()

    companion object {
        fun shellQuote(raw: String): String =
            "'" + raw.replace("'", "'\"'\"'") + "'"
    }
}
