package com.antigravity.omni.core.devicecontrol

import com.antigravity.omni.core.devicecontrol.accessibility.SemanticTreeSerializer
import com.antigravity.omni.core.devicecontrol.notification.NotificationFilterPolicy
import com.antigravity.omni.core.devicecontrol.shizuku.ShizukuDeviceActuator
import com.antigravity.omni.core.model.ActuatorBackend
import com.antigravity.omni.core.model.DeviceToolCall
import com.antigravity.omni.core.model.InstalledAppInfo
import com.antigravity.omni.core.model.KillSwitchTrigger
import com.antigravity.omni.core.model.SemanticNode
import com.antigravity.omni.core.model.SemanticUiTree
import com.antigravity.omni.core.model.UiBounds
import com.antigravity.omni.core.security.ActionRiskClassifier
import com.antigravity.omni.core.security.ApprovalGateCoordinator
import com.antigravity.omni.core.security.HardwareKillSwitch
import com.antigravity.omni.core.security.PiiSecretRedactor
import com.antigravity.omni.core.security.SensitiveAppShield
import kotlinx.coroutines.runBlocking
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import java.io.File
import java.nio.file.Files

class Phase2DeviceControlTest {

    private class FakeActuator(
        override val backend: ActuatorBackend,
        private val available: Boolean,
        private val sampleTree: SemanticUiTree? = null
    ) : DeviceActuator {
        val tappedPoints = mutableListOf<Pair<Int, Int>>()
        var cancelled = false

        override fun isAvailable(): Boolean = available
        override suspend fun observe(displayId: Int, includeSetOfMark: Boolean): DeviceObservation =
            DeviceObservation(
                backend = backend,
                displayId = displayId,
                tree = sampleTree,
                serializedTree = sampleTree?.let { SemanticTreeSerializer.serialize(it) } ?: "",
                frame = null
            )

        override suspend fun tap(x: Int, y: Int, displayId: Int): Boolean {
            tappedPoints += x to y
            return true
        }

        override suspend fun doubleTap(x: Int, y: Int, displayId: Int): Boolean = true
        override suspend fun longPress(x: Int, y: Int, durationMs: Long, displayId: Int): Boolean = true
        override suspend fun swipe(startX: Int, startY: Int, endX: Int, endY: Int, durationMs: Long, displayId: Int): Boolean = true
        override suspend fun typeText(text: String, pressEnter: Boolean, displayId: Int): Boolean = true
        override suspend fun pressKey(keyNameOrCode: String, displayId: Int): Boolean = true
        override suspend fun performGlobalAction(action: DeviceGlobalAction, displayId: Int): Boolean = true
        override suspend fun launchApp(packageOrName: String, displayId: Int): Boolean = true
        override suspend fun forceStopApp(packageName: String): Boolean = true
        override suspend fun installApk(apkPath: String, launchPackageAfter: String?, displayId: Int): ShellExecutionResult =
            ShellExecutionResult(0, "Success", "")
        override suspend fun toggleSetting(namespace: String, key: String, value: String): ShellExecutionResult =
            ShellExecutionResult(0, "Updated", "")
        override suspend fun readLogcat(lines: Int, filterSpec: String?): String = "I/Omni: ok"
        override suspend fun listInstalledApps(): List<InstalledAppInfo> =
            listOf(InstalledAppInfo("com.whatsapp", "WhatsApp", "2.26.1", false))
        override fun cancelActiveGestures() {
            cancelled = true
        }
    }

    @Test
    fun `semantic tree serializer compresses nodes, masks passwords, and redacts PII`() {
        val tree = SemanticUiTree(
            displayId = 2,
            packageName = "com.example.chat",
            windowTitle = "Chat with Sam",
            screenWidthPx = 1080,
            screenHeightPx = 2400,
            capturedAtMs = 100L,
            nodes = listOf(
                SemanticNode(
                    elementId = 1,
                    className = "EditText",
                    resourceId = "password_input",
                    text = "MySecret123",
                    bounds = UiBounds(40, 200, 1000, 320),
                    editable = true,
                    passwordField = true
                ),
                SemanticNode(
                    elementId = 2,
                    className = "TextView",
                    resourceId = "msg_body",
                    text = "Verification code is 948120",
                    bounds = UiBounds(40, 400, 900, 480)
                ),
                SemanticNode(
                    elementId = 3,
                    className = "Button",
                    resourceId = "send_btn",
                    text = "Send",
                    bounds = UiBounds(920, 2180, 1040, 2300),
                    clickable = true
                )
            )
        )

        val serialized = SemanticTreeSerializer.serialize(tree, PiiSecretRedactor())
        assertTrue(serialized.contains("DISPLAY=2 PKG=com.example.chat SIZE=1080x2400"))
        assertTrue(serialized.contains("[1] EditText id=password_input text=\"[PASSWORD_MASKED]\" edit"))
        assertFalse(serialized.contains("MySecret123"))
        assertTrue(serialized.contains("[REDACTED_OTP]"))
        assertFalse(serialized.contains("948120"))
        assertTrue(serialized.contains("[3] Button id=send_btn text=\"Send\" click @(920,2180,1040,2300)"))

        val found = SemanticTreeSerializer.findNodeMatchingQuery(tree, "send")
        assertNotNull(found)
        assertEquals(3, found?.elementId)
        assertEquals(980, found?.bounds?.centerX)
    }

    @Test
    fun `tiered actuator router prefers Shizuku Ghost Mode over stock Accessibility`() {
        val shizuku = FakeActuator(ActuatorBackend.SHIZUKU_VIRTUAL_DISPLAY, available = true)
        val a11y = FakeActuator(ActuatorBackend.ACCESSIBILITY_STOCK_OS, available = true)
        val router = TieredDeviceActuatorRouter(shizuku, a11y)
        assertEquals(ActuatorBackend.SHIZUKU_VIRTUAL_DISPLAY, router.resolveBestActuator().backend)

        val shizukuDown = FakeActuator(ActuatorBackend.SHIZUKU_VIRTUAL_DISPLAY, available = false)
        val fallbackRouter = TieredDeviceActuatorRouter(shizukuDown, a11y)
        assertEquals(ActuatorBackend.ACCESSIBILITY_STOCK_OS, fallbackRouter.resolveBestActuator().backend)
    }

    @Test
    fun `device tool registry exposes all 22 tools, resolves element_id taps, and obeys kill switch`() = runBlocking {
        val sampleTree = SemanticUiTree(
            displayId = 2,
            packageName = "com.example.app",
            screenWidthPx = 1080,
            screenHeightPx = 2400,
            capturedAtMs = 1L,
            nodes = listOf(
                SemanticNode(7, "Button", text = "Continue", bounds = UiBounds(100, 200, 300, 400), clickable = true)
            )
        )
        val shizuku = FakeActuator(ActuatorBackend.SHIZUKU_VIRTUAL_DISPLAY, available = true, sampleTree = sampleTree)
        val a11y = FakeActuator(ActuatorBackend.ACCESSIBILITY_STOCK_OS, available = false)
        val shield = SensitiveAppShield()
        val killSwitch = HardwareKillSwitch()
        val registry = DeviceToolRegistry(
            context = null,
            router = TieredDeviceActuatorRouter(shizuku, a11y),
            riskClassifier = ActionRiskClassifier(shield),
            approvalGate = ApprovalGateCoordinator(),
            killSwitch = killSwitch,
            redactor = PiiSecretRedactor()
        )

        assertEquals(26, registry.listDescriptors().size)

        // rf_signal_snapshot returns valid JSON stub without crashing when context is null
        val rfRes = registry.invoke(
            DeviceToolCall("c0", "rf_signal_snapshot", mapOf("trigger_scan" to "false"), intent = "Observe RF telemetry"),
            missionId = "m-1"
        )
        assertTrue(rfRes.success)
        assertTrue(rfRes.output.contains("\"contextAvailable\":false"))

        // sensor_snapshot returns structured stub without crashing when context is null
        val sensRes = registry.invoke(
            DeviceToolCall("c0s", "sensor_snapshot", emptyMap(), intent = "Read device sensors"),
            missionId = "m-1"
        )
        assertTrue(sensRes.success)
        assertTrue(sensRes.output.contains("\"sensorCount\":0"))

        // raw_packet_capture status returns structured JSON even without Android Context
        val rcRes = registry.invoke(
            DeviceToolCall("c0b", "raw_packet_capture", mapOf("action" to "status"), intent = "Check RawCap status"),
            missionId = "m-1"
        )
        assertTrue(rcRes.success)
        assertTrue(rcRes.output.contains("\"running\":false"))

        // Verify RawCapPacketCodec IPv4/UDP + TCP + DNS + PCAP DLT_RAW=101 roundtrip
        val udpPkt = RawCapPacketCodec.buildUdpPacket(
            version = 4,
            srcIp = byteArrayOf(10, 215.toByte(), 173.toByte(), 1),
            srcPort = 53000,
            dstIp = byteArrayOf(8, 8, 8, 8),
            dstPort = 53,
            payload = byteArrayOf(
                0x12, 0x34, 0x01, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
                3, 'w'.code.toByte(), 'w'.code.toByte(), 'w'.code.toByte(),
                6, 'g'.code.toByte(), 'o'.code.toByte(), 'o'.code.toByte(), 'g'.code.toByte(), 'l'.code.toByte(), 'e'.code.toByte(),
                3, 'c'.code.toByte(), 'o'.code.toByte(), 'm'.code.toByte(), 0,
                0x00, 0x01, 0x00, 0x01
            )
        )
        val parsedUdp = RawCapPacketCodec.parsePacket(udpPkt)!!
        assertEquals(4, parsedUdp.version)
        assertEquals(RawCapPacketCodec.PROTO_UDP, parsedUdp.protocol)
        assertEquals(53, parsedUdp.dstPort)
        assertEquals("DNS:www.google.com", RawCapPacketCodec.inspectApplicationMetadata(parsedUdp, udpPkt))

        val tcpSynAck = RawCapPacketCodec.buildTcpPacket(
            version = 4,
            srcIp = byteArrayOf(1, 1, 1, 1),
            srcPort = 443,
            dstIp = byteArrayOf(10, 215.toByte(), 173.toByte(), 1),
            dstPort = 41234,
            seq = 100L,
            ack = 200L,
            flags = RawCapPacketCodec.TCP_SYN or RawCapPacketCodec.TCP_ACK,
            window = 65535,
            options = RawCapPacketCodec.MSS_1400_OPTION
        )
        val parsedTcp = RawCapPacketCodec.parsePacket(tcpSynAck)!!
        assertEquals(RawCapPacketCodec.PROTO_TCP, parsedTcp.protocol)
        assertEquals(443, parsedTcp.srcPort)
        assertEquals(100L, parsedTcp.tcpSeq)

        val tmpDir = Files.createTempDirectory("rawcap_test").toFile()
        try {
            val writer = RawCapPcapWriter(tmpDir)
            writer.writePacket(udpPkt, nowMs = 1797250000123L)
            writer.writePacket(tcpSynAck, nowMs = 1797250000456L)
            writer.close()
            val pcapFile = File(writer.currentPath()!!)
            assertTrue(pcapFile.exists() && pcapFile.length() == (24 + 16 + udpPkt.size + 16 + tcpSynAck.size).toLong())
        } finally {
            tmpDir.deleteRecursively()
        }

        // Tap by semantic element_id resolves center (200, 300)
        val tapRes = registry.invoke(
            DeviceToolCall("c1", "ui_tap", mapOf("element_id" to "7"), displayId = 2, intent = "Tap Continue"),
            missionId = "m-1"
        )
        assertTrue(tapRes.success)
        assertEquals(listOf(200 to 300), shizuku.tappedPoints)

        // Kill switch blocks all tool invocations instantly
        killSwitch.triggerHalt(KillSwitchTrigger.FLOATING_HUD_HALT_PILL)
        val haltedRes = registry.invoke(
            DeviceToolCall("c2", "ui_observe_tree_and_frame", emptyMap()),
            missionId = "m-1"
        )
        assertFalse(haltedRes.success)
        assertTrue(haltedRes.error?.contains("kill-switch", ignoreCase = true) == true)
    }

    @Test
    fun `notification policy and keycode normalization behave accurately`() {
        val policy = NotificationFilterPolicy(
            allowedPackages = setOf("com.whatsapp", "org.telegram.messenger"),
            blockedPackages = setOf("com.bank.app")
        )
        assertTrue(policy.isPackagePermitted("com.whatsapp"))
        assertFalse(policy.isPackagePermitted("com.bank.app"))
        assertFalse(policy.isPackagePermitted("com.random.game"))

        assertEquals("KEYCODE_ENTER", ShizukuDeviceActuator.normalizeAndroidKeycode("enter"))
        assertEquals("KEYCODE_BACK", ShizukuDeviceActuator.normalizeAndroidKeycode("esc"))
        assertEquals("KEYCODE_HOME", ShizukuDeviceActuator.normalizeAndroidKeycode("KEYCODE_HOME"))
    }
}
