package com.antigravity.omni.core.database

import com.antigravity.omni.core.database.entity.ArtifactEntity
import com.antigravity.omni.core.database.entity.CheckpointEntity
import com.antigravity.omni.core.database.entity.MissionEntity
import com.antigravity.omni.core.model.ArtifactRecord
import com.antigravity.omni.core.model.ArtifactStatus
import com.antigravity.omni.core.model.ArtifactType
import com.antigravity.omni.core.model.CheckpointKind
import com.antigravity.omni.core.model.ExecutionSurface
import com.antigravity.omni.core.model.Mission
import com.antigravity.omni.core.model.MissionCheckpoint
import com.antigravity.omni.core.model.MissionKind
import com.antigravity.omni.core.model.MissionStatus
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Test

class Phase1DatabaseTest {

    @Test
    fun `room entity converters roundtrip missions, artifacts, and checkpoints losslessly`() {
        val mission = Mission(
            id = "m-101",
            title = "Fix Checkout Bug",
            prompt = "Fix checkout crash and test on ghost display",
            kind = MissionKind.HYBRID,
            status = MissionStatus.RUNNING,
            surface = ExecutionSurface.GHOST_VIRTUAL_DISPLAY,
            displaySessionId = "vd-2",
            repoPath = "/workspace/shop-app",
            targetPackage = "com.example.shop",
            currentIntent = "Capturing crash stacktrace from logcat",
            progressFraction = 0.45f,
            stepCount = 4,
            createdAtMs = 1000L,
            updatedAtMs = 2000L
        )
        assertEquals(mission, MissionEntity.fromModel(mission).toModel())

        val artifact = ArtifactRecord(
            id = "art-1",
            missionId = "m-101",
            type = ArtifactType.CODE_DIFF,
            title = "Fix null cart total",
            summary = "Guard against empty line items",
            version = 2,
            status = ArtifactStatus.PENDING_REVIEW,
            payloadJson = """{"repository":"shop","baseCommitSha":"abc123","files":[]}""",
            checkpointId = "cp-1",
            createdAtMs = 1500L,
            updatedAtMs = 1600L
        )
        assertEquals(artifact, ArtifactEntity.fromModel(artifact).toModel())

        val cp = MissionCheckpoint(
            id = "cp-1",
            missionId = "m-101",
            kind = CheckpointKind.GIT_SNAPSHOT,
            label = "Pre-fix snapshot",
            reference = "refs/antigravity/cp-1",
            createdAtMs = 1200L
        )
        assertEquals(cp, CheckpointEntity.fromModel(cp).toModel())
    }

    @Test
    fun `repository persists missions, pending artifacts, and rollback checkpoints`() = runBlocking {
        val repo = InMemoryOmniRepository()
        val mission = Mission(
            id = "m-1",
            title = "Device Task",
            prompt = "Check messages",
            kind = MissionKind.DEVICE_TAKEOVER,
            createdAtMs = 100L,
            updatedAtMs = 100L
        )
        repo.upsertMission(mission)
        repo.updateMissionStatus("m-1", MissionStatus.RUNNING, "Opening messaging app", 200L)
        assertEquals(MissionStatus.RUNNING, repo.getMission("m-1")?.status)

        val art = ArtifactRecord(
            id = "a-1",
            missionId = "m-1",
            type = ArtifactType.DEVICE_ACTION_TRACE,
            title = "WhatsApp Reply Trace",
            summary = "3 actions recorded",
            payloadJson = "{}",
            createdAtMs = 300L,
            updatedAtMs = 300L
        )
        repo.upsertArtifact(art)
        assertEquals(1, repo.observePendingArtifacts().first().size)
        repo.updateArtifactReview("a-1", ArtifactStatus.APPROVED, "Looks good", 400L)
        assertEquals(0, repo.observePendingArtifacts().first().size)

        repo.saveCheckpoint(
            MissionCheckpoint(
                id = "cp-9",
                missionId = "m-1",
                kind = CheckpointKind.SETTINGS_BACKUP,
                label = "Pre-toggle DND",
                reference = "dnd=off",
                createdAtMs = 350L
            )
        )
        assertNotNull(repo.latestActiveCheckpoint("m-1"))
        repo.markCheckpointRolledBack("cp-9")
        assertNull(repo.latestActiveCheckpoint("m-1"))
    }
}
