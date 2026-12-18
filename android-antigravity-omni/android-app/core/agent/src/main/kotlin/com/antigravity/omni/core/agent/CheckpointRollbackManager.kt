package com.antigravity.omni.core.agent

import com.antigravity.omni.core.database.OmniRepository
import com.antigravity.omni.core.devicecontrol.DeviceActuator
import com.antigravity.omni.core.model.CheckpointKind
import com.antigravity.omni.core.model.MissionCheckpoint
import com.antigravity.omni.core.runtime.CodingRuntime
import java.io.File
import java.util.UUID

/**
 * Instant Checkpoint & Rollback manager supporting:
 * - Git snapshots (JGit local or Remote Sandbox Daemon)
 * - Android system settings undo records
 * - File backup snapshots
 */
class CheckpointRollbackManager(
    private val repository: OmniRepository,
    private val codingRuntimeProvider: () -> CodingRuntime,
    private val actuatorProvider: () -> DeviceActuator
) {
    suspend fun createGitCheckpoint(missionId: String, label: String): MissionCheckpoint {
        val ref = codingRuntimeProvider().gitCreateCheckpoint(label)
        val cp = MissionCheckpoint(
            id = "cp-git-${UUID.randomUUID().toString().take(8)}",
            missionId = missionId,
            kind = CheckpointKind.GIT_SNAPSHOT,
            label = label,
            reference = ref,
            createdAtMs = System.currentTimeMillis()
        )
        repository.saveCheckpoint(cp)
        return cp
    }

    suspend fun recordSettingsBackup(
        missionId: String,
        namespace: String,
        key: String,
        previousValue: String
    ): MissionCheckpoint {
        val cp = MissionCheckpoint(
            id = "cp-set-${UUID.randomUUID().toString().take(8)}",
            missionId = missionId,
            kind = CheckpointKind.SETTINGS_BACKUP,
            label = "Restore $namespace/$key=$previousValue",
            reference = "$namespace|$key|$previousValue",
            createdAtMs = System.currentTimeMillis()
        )
        repository.saveCheckpoint(cp)
        return cp
    }

    suspend fun recordFileBackup(missionId: String, targetFile: File): MissionCheckpoint? {
        if (!targetFile.exists() || !targetFile.isFile) return null
        val backupFile = File(targetFile.parentFile, ".${targetFile.name}.omni.bak")
        targetFile.copyTo(backupFile, overwrite = true)
        val cp = MissionCheckpoint(
            id = "cp-file-${UUID.randomUUID().toString().take(8)}",
            missionId = missionId,
            kind = CheckpointKind.FILE_BACKUP,
            label = "Restore ${targetFile.name}",
            reference = "${targetFile.absolutePath}|${backupFile.absolutePath}",
            createdAtMs = System.currentTimeMillis()
        )
        repository.saveCheckpoint(cp)
        return cp
    }

    suspend fun rollbackLatest(missionId: String): Boolean {
        val cp = repository.latestActiveCheckpoint(missionId) ?: return false
        val ok = when (cp.kind) {
            CheckpointKind.GIT_SNAPSHOT -> codingRuntimeProvider().gitRollback(cp.reference)
            CheckpointKind.SETTINGS_BACKUP -> {
                val parts = cp.reference.split("|", limit = 3)
                if (parts.size == 3) {
                    actuatorProvider().toggleSetting(parts[0], parts[1], parts[2]).succeeded
                } else false
            }
            CheckpointKind.FILE_BACKUP -> {
                val parts = cp.reference.split("|", limit = 2)
                if (parts.size == 2) {
                    val target = File(parts[0])
                    val bak = File(parts[1])
                    if (bak.exists()) {
                        bak.copyTo(target, overwrite = true)
                        bak.delete()
                        true
                    } else false
                } else false
            }
        }
        if (ok) {
            repository.markCheckpointRolledBack(cp.id)
        }
        return ok
    }
}
