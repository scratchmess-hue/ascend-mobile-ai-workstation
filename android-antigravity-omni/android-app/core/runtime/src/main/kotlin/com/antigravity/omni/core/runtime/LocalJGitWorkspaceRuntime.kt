package com.antigravity.omni.core.runtime

import android.content.Context
import android.content.Intent
import com.antigravity.omni.core.model.CodeDiff
import com.antigravity.omni.core.model.CommandLog
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.eclipse.jgit.api.Git
import org.eclipse.jgit.api.ResetCommand
import org.eclipse.jgit.diff.DiffFormatter
import org.eclipse.jgit.lib.ObjectId
import org.eclipse.jgit.revwalk.RevWalk
import org.eclipse.jgit.treewalk.CanonicalTreeParser
import org.eclipse.jgit.treewalk.FileTreeIterator
import java.io.ByteArrayOutputStream
import java.io.File

/**
 * On-Device Lightweight Coding Runtime:
 * - Eclipse JGit for full offline Git status, unified diff, checkpoint snapshots, commit, and instant rollback
 * - Local workspace file read/write/list/regex search with strict path-jail validation
 * - Optional Termux (`com.termux.RUN_COMMAND`) / AVF local command execution bridge
 */
class LocalJGitWorkspaceRuntime(
    private val workspaceDir: File,
    private val context: Context? = null
) : CodingRuntime {

    override val runtimeName: String = "LocalJGitRuntime"
    override fun isConnected(): Boolean = workspaceDir.exists() || workspaceDir.mkdirs()

    private fun resolveSafe(relativePath: String): File {
        workspaceDir.mkdirs()
        val rootCanonical = workspaceDir.canonicalFile
        val target = File(rootCanonical, relativePath).canonicalFile
        require(target == rootCanonical || target.path.startsWith(rootCanonical.path + File.separator)) {
            "Path escapes local workspace: $relativePath"
        }
        return target
    }

    fun ensureRepositoryInitialized(): Git {
        workspaceDir.mkdirs()
        val gitDir = File(workspaceDir, ".git")
        return if (gitDir.exists()) {
            Git.open(workspaceDir)
        } else {
            Git.init().setDirectory(workspaceDir).call()
        }
    }

    override suspend fun readFile(relativePath: String): String = withContext(Dispatchers.IO) {
        val file = resolveSafe(relativePath)
        require(file.exists() && file.isFile) { "File not found: $relativePath" }
        file.readText(Charsets.UTF_8)
    }

    override suspend fun writeFile(relativePath: String, content: String): Int = withContext(Dispatchers.IO) {
        val file = resolveSafe(relativePath)
        file.parentFile?.mkdirs()
        file.writeText(content, Charsets.UTF_8)
        content.toByteArray(Charsets.UTF_8).size
    }

    override suspend fun listFiles(relativePath: String): List<RuntimeFileEntry> = withContext(Dispatchers.IO) {
        val dir = resolveSafe(relativePath)
        dir.listFiles()
            ?.filterNot { it.name == ".git" }
            ?.map { RuntimeFileEntry(it.name, it.isDirectory) }
            ?.sortedWith(compareByDescending<RuntimeFileEntry> { it.isDirectory }.thenBy { it.name })
            ?: emptyList()
    }

    override suspend fun searchCode(pattern: String, relativePath: String): List<String> = withContext(Dispatchers.IO) {
        val root = resolveSafe(relativePath)
        val regex = Regex(pattern, RegexOption.IGNORE_CASE)
        val hits = mutableListOf<String>()
        root.walkTopDown()
            .onEnter { it.name != ".git" && it.name != "build" && it.name != "node_modules" }
            .filter { it.isFile && it.length() < 512_000L }
            .forEach { file ->
                if (hits.size >= 150) return@forEach
                val rel = file.relativeTo(workspaceDir).path
                file.readLines(Charsets.UTF_8).forEachIndexed { idx, line ->
                    if (hits.size < 150 && regex.containsMatchIn(line)) {
                        hits += "$rel:${idx + 1}:${line.trim()}"
                    }
                }
            }
        hits
    }

    override suspend fun gitStatus(): String = withContext(Dispatchers.IO) {
        ensureRepositoryInitialized().use { git ->
            val st = git.status().call()
            buildString {
                st.added.forEach { append("A  ").append(it).append('\n') }
                st.modified.forEach { append("M  ").append(it).append('\n') }
                st.changed.forEach { append("M  ").append(it).append('\n') }
                st.removed.forEach { append("D  ").append(it).append('\n') }
                st.untracked.forEach { append("?? ").append(it).append('\n') }
            }.trimEnd().ifEmpty { "clean" }
        }
    }

    override suspend fun gitDiff(staged: Boolean): CodeDiff = withContext(Dispatchers.IO) {
        ensureRepositoryInitialized().use { git ->
            val repo = git.repository
            val out = ByteArrayOutputStream()
            val headId: ObjectId? = repo.resolve("HEAD")
            if (headId != null) {
                RevWalk(repo).use { walk ->
                    val commit = walk.parseCommit(headId)
                    val oldTree = CanonicalTreeParser().apply {
                        repo.newObjectReader().use { reader -> reset(reader, commit.tree.id) }
                    }
                    val newTree = FileTreeIterator(repo)
                    DiffFormatter(out).use { df ->
                        df.setRepository(repo)
                        df.format(oldTree, newTree)
                    }
                }
            }
            val raw = out.toString(Charsets.UTF_8.name())
            UnifiedDiffParser.parse(workspaceDir.name, headId?.name ?: "UNBORN", raw)
        }
    }

    override suspend fun gitCreateCheckpoint(label: String): String = withContext(Dispatchers.IO) {
        ensureRepositoryInitialized().use { git ->
            git.add().addFilepattern(".").call()
            git.add().setUpdate(true).addFilepattern(".").call()
            val commit = git.commit()
                .setAllowEmpty(true)
                .setAuthor("Antigravity Omni", "omni@antigravity.local")
                .setMessage("checkpoint: $label")
                .call()
            commit.id.name
        }
    }

    override suspend fun gitRollback(checkpointRef: String): Boolean = withContext(Dispatchers.IO) {
        runCatching {
            ensureRepositoryInitialized().use { git ->
                git.reset()
                    .setMode(ResetCommand.ResetType.HARD)
                    .setRef(checkpointRef)
                    .call()
                git.clean().setCleanDirectories(true).setForce(true).call()
            }
            true
        }.getOrDefault(false)
    }

    override suspend fun gitCommit(message: String): String = withContext(Dispatchers.IO) {
        ensureRepositoryInitialized().use { git ->
            git.add().addFilepattern(".").call()
            git.add().setUpdate(true).addFilepattern(".").call()
            val rev = git.commit()
                .setAuthor("Antigravity Omni", "omni@antigravity.local")
                .setMessage(message)
                .call()
            rev.id.name
        }
    }

    override suspend fun execCommand(command: String, workingDirectory: String): CommandLog =
        withContext(Dispatchers.IO) {
            val start = System.currentTimeMillis()
            val cwd = resolveSafe(workingDirectory)
            val proc = ProcessBuilder("sh", "-c", command)
                .directory(cwd)
                .redirectErrorStream(false)
                .start()
            val stdout = proc.inputStream.bufferedReader().use { it.readText() }
            val stderr = proc.errorStream.bufferedReader().use { it.readText() }
            val exit = proc.waitFor()
            CommandLog(
                command = command,
                workingDirectory = cwd.absolutePath,
                exitCode = exit,
                stdout = stdout.trimEnd(),
                stderr = stderr.trimEnd(),
                durationMs = System.currentTimeMillis() - start
            )
        }

    /**
     * Dispatches an offline build/shell task to Termux (`com.termux.RUN_COMMAND`) when installed.
     */
    fun dispatchToTermuxBridge(executablePath: String, arguments: Array<String> = emptyArray()): Boolean {
        val ctx = context ?: return false
        val intent = Intent("com.termux.RUN_COMMAND").apply {
            setClassName("com.termux", "com.termux.app.RunCommandService")
            putExtra("com.termux.RUN_COMMAND_PATH", executablePath)
            putExtra("com.termux.RUN_COMMAND_ARGUMENTS", arguments)
            putExtra("com.termux.RUN_COMMAND_WORKDIR", workspaceDir.absolutePath)
            putExtra("com.termux.RUN_COMMAND_BACKGROUND", true)
        }
        return runCatching {
            ctx.startService(intent) != null
        }.getOrDefault(false)
    }
}
