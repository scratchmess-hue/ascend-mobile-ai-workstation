package com.antigravity.omni.core.runtime

import com.antigravity.omni.core.model.CodeDiff
import com.antigravity.omni.core.model.CommandLog
import com.antigravity.omni.core.model.DiffHunk
import com.antigravity.omni.core.model.DiffLine
import com.antigravity.omni.core.model.DiffLineKind
import com.antigravity.omni.core.model.FileDiff
import com.antigravity.omni.core.model.HunkDecision

data class RuntimeFileEntry(
    val name: String,
    val isDirectory: Boolean
)

/**
 * Unified Dual-Runtime Coding Engine interface implemented by both:
 * 1. RemoteSandboxClient (WebSocket/mTLS bridge to /sandbox-daemon + Playwright + remote Gradle APK builder)
 * 2. LocalJGitWorkspaceRuntime (On-device JGit + local workspace + Termux/AVF bridge)
 */
interface CodingRuntime {
    val runtimeName: String
    fun isConnected(): Boolean

    suspend fun readFile(relativePath: String): String
    suspend fun writeFile(relativePath: String, content: String): Int
    suspend fun listFiles(relativePath: String = "."): List<RuntimeFileEntry>
    suspend fun searchCode(pattern: String, relativePath: String = "."): List<String>

    suspend fun gitStatus(): String
    suspend fun gitDiff(staged: Boolean = false): CodeDiff
    suspend fun gitCreateCheckpoint(label: String): String
    suspend fun gitRollback(checkpointRef: String): Boolean
    suspend fun gitCommit(message: String): String

    suspend fun execCommand(command: String, workingDirectory: String = "."): CommandLog
}

/**
 * Production unified-diff (`git diff`) parser & selective hunk applier for Artifact Review.
 */
object UnifiedDiffParser {
    private val HUNK_HEADER_REGEX = Regex("""^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$""")

    fun parse(repository: String, baseCommitSha: String, rawDiff: String): CodeDiff {
        val files = mutableListOf<FileDiff>()
        var currentFilePath: String? = null
        var previousPath: String? = null
        var currentHunks = mutableListOf<DiffHunk>()
        var currentHunkHeader: String? = null
        var oldStart = 0
        var oldCount = 0
        var newStart = 0
        var newCount = 0
        var oldLine = 0
        var newLine = 0
        var currentLines = mutableListOf<DiffLine>()
        var hunkCounter = 0

        fun flushHunk() {
            val header = currentHunkHeader ?: return
            currentHunks += DiffHunk(
                id = "hunk-${++hunkCounter}",
                header = header,
                oldStart = oldStart,
                oldCount = oldCount,
                newStart = newStart,
                newCount = newCount,
                lines = currentLines.toList()
            )
            currentHunkHeader = null
            currentLines = mutableListOf()
        }

        fun flushFile() {
            flushHunk()
            val path = currentFilePath ?: return
            files += FileDiff(
                filePath = path,
                previousPath = previousPath,
                hunks = currentHunks.toList()
            )
            currentFilePath = null
            previousPath = null
            currentHunks = mutableListOf()
        }

        for (line in rawDiff.lineSequence()) {
            when {
                line.startsWith("diff --git ") -> {
                    flushFile()
                    val parts = line.removePrefix("diff --git ").split(' ')
                    previousPath = parts.getOrNull(0)?.removePrefix("a/")
                    currentFilePath = parts.getOrNull(1)?.removePrefix("b/") ?: previousPath
                }
                line.startsWith("--- a/") -> {
                    previousPath = line.removePrefix("--- a/")
                }
                line.startsWith("+++ b/") -> {
                    currentFilePath = line.removePrefix("+++ b/")
                }
                line.startsWith("@@ ") -> {
                    flushHunk()
                    val m = HUNK_HEADER_REGEX.matchEntire(line)
                    if (m != null) {
                        currentHunkHeader = line
                        oldStart = m.groupValues[1].toInt()
                        oldCount = m.groupValues[2].ifEmpty { "1" }.toInt()
                        newStart = m.groupValues[3].toInt()
                        newCount = m.groupValues[4].ifEmpty { "1" }.toInt()
                        oldLine = oldStart
                        newLine = newStart
                    }
                }
                currentHunkHeader != null -> {
                    when {
                        line.startsWith("+") -> {
                            currentLines += DiffLine(DiffLineKind.ADDED, null, newLine++, line.substring(1))
                        }
                        line.startsWith("-") -> {
                            currentLines += DiffLine(DiffLineKind.REMOVED, oldLine++, null, line.substring(1))
                        }
                        line.startsWith(" ") -> {
                            currentLines += DiffLine(DiffLineKind.CONTEXT, oldLine++, newLine++, line.substring(1))
                        }
                    }
                }
            }
        }
        flushFile()

        return CodeDiff(repository = repository, baseCommitSha = baseCommitSha, files = files)
    }

    /**
     * Applies only ACCEPTED hunks onto original file text (leaving REJECTED hunks untouched).
     */
    fun applyAcceptedHunks(originalContent: String, hunks: List<DiffHunk>): String {
        val srcLines = originalContent.lines()
        val accepted = hunks.filter { it.decision == HunkDecision.ACCEPTED }.sortedBy { it.oldStart }
        if (accepted.isEmpty()) return originalContent

        val result = mutableListOf<String>()
        var srcIndex = 0 // 0-based index into srcLines

        for (hunk in accepted) {
            val targetStartZero = (hunk.oldStart - 1).coerceAtLeast(0)
            while (srcIndex < targetStartZero && srcIndex < srcLines.size) {
                result += srcLines[srcIndex++]
            }
            for (dl in hunk.lines) {
                when (dl.kind) {
                    DiffLineKind.CONTEXT -> {
                        result += if (srcIndex < srcLines.size) srcLines[srcIndex++] else dl.text
                    }
                    DiffLineKind.REMOVED -> {
                        if (srcIndex < srcLines.size) srcIndex++
                    }
                    DiffLineKind.ADDED -> {
                        result += dl.text
                    }
                }
            }
        }
        while (srcIndex < srcLines.size) {
            result += srcLines[srcIndex++]
        }
        return result.joinToString("\n")
    }
}
