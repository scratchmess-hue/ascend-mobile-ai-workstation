package com.antigravity.omni.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.VpnService
import android.os.Build
import android.os.ParcelFileDescriptor
import com.antigravity.omni.OmniRuntimeActivity
import com.antigravity.omni.core.devicecontrol.RawCapPacketCodec
import com.antigravity.omni.core.devicecontrol.RawCapPcapWriter
import com.antigravity.omni.core.devicecontrol.RawCapRuntimeBridge
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.nio.ByteBuffer
import java.nio.channels.DatagramChannel
import java.nio.channels.SelectionKey
import java.nio.channels.Selector
import java.nio.channels.SocketChannel
import java.security.SecureRandom
import java.util.concurrent.ConcurrentLinkedQueue
import kotlin.concurrent.thread

/**
 * Rootless separate VpnService RawCap Tunnel capturing live 5G / 4G / Wi-Fi IPv4/IPv6
 * TCP/UDP/DNS/ICMP/TLS/HTTP packets into DLT_RAW (101) .pcap files while transparently
 * forwarding all traffic via protected non-blocking Java NIO channels.
 */
class OmniRawCapVpnService : VpnService() {

    private val random = SecureRandom()

    @Volatile private var running = false
    @Volatile private var tunFd: ParcelFileDescriptor? = null
    @Volatile private var tunOut: FileOutputStream? = null
    @Volatile private var pcapWriter: RawCapPcapWriter? = null
    @Volatile private var selector: Selector? = null

    private val inboundPackets = ConcurrentLinkedQueue<Pair<RawCapPacketCodec.ParsedIpPacket, ByteArray>>()
    private val udpSessions = HashMap<FlowKey, UdpSession>()
    private val tcpSessions = HashMap<FlowKey, TcpSession>()
    private val tunWriteLock = Any()

    private data class FlowKey(
        val version: Int,
        val proto: Int,
        val srcHost: String,
        val srcPort: Int,
        val dstHost: String,
        val dstPort: Int
    )

    private class UdpSession(
        val key: FlowKey,
        val srcIp: ByteArray,
        val dstIp: ByteArray,
        val channel: DatagramChannel,
        val selKey: SelectionKey,
        var lastActiveMs: Long
    )

    private enum class TcpState { CONNECTING, ESTABLISHED, CLOSING }

    private class TcpSession(
        val key: FlowKey,
        val srcIp: ByteArray,
        val dstIp: ByteArray,
        val channel: SocketChannel,
        var selKey: SelectionKey?,
        var state: TcpState,
        var rcvNxt: Long,
        var sndNxt: Long,
        var lastClientAck: Long,
        var peerWindow: Int,
        var clientFinSeen: Boolean = false,
        var remoteEofSent: Boolean = false,
        var lastActiveMs: Long = System.currentTimeMillis(),
        val toRemoteQueue: ArrayDeque<ByteBuffer> = ArrayDeque(),
        val oooBuffer: java.util.TreeMap<Long, ByteArray> = java.util.TreeMap()
    )

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopTunnel()
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_START, null -> {
                val excludeVscodroid = intent?.getBooleanExtra(EXTRA_EXCLUDE_VSCODROID, false) == true
                ensureChannel()
                startForeground(NOTIF_ID, buildNotification("Starting RawCap 5G/4G/Wi-Fi packet tunnel..."))
                if (!running) {
                    startTunnel(excludeVscodroid)
                }
                return START_STICKY
            }
            else -> return START_NOT_STICKY
        }
    }

    override fun onRevoke() {
        RawCapRuntimeBridge.consentGranted.set(false)
        RawCapRuntimeBridge.lastError = "VPN permission revoked by Android system or another VPN."
        stopTunnel()
        stopSelf()
        super.onRevoke()
    }

    override fun onDestroy() {
        stopTunnel()
        super.onDestroy()
    }

    private fun startTunnel(excludeVscodroid: Boolean) {
        if (prepare(this) != null) {
            RawCapRuntimeBridge.consentGranted.set(false)
            RawCapRuntimeBridge.lastError = "VPN consent not granted yet; tap RawCap Tunnel in Omni UI once."
            stopForegroundCompat()
            stopSelf()
            return
        }
        RawCapRuntimeBridge.consentGranted.set(true)

        val builder = Builder()
            .setSession("Antigravity RawCap 5G/4G/Wi-Fi")
            .setMtu(1500)
            .addAddress("10.215.173.1", 24)
            .addRoute("0.0.0.0", 0)
            .addAddress("fd10:215:173::1", 64)
            .addRoute("::", 0)
            .addDnsServer("8.8.8.8")
            .addDnsServer("1.1.1.1")
            .setBlocking(true)

        runCatching { builder.addDisallowedApplication(packageName) }
        if (excludeVscodroid) {
            runCatching { builder.addDisallowedApplication("com.vscodroid") }
        }

        val pfd = runCatching { builder.establish() }.getOrElse { err ->
            RawCapRuntimeBridge.lastError = "VpnService.establish failed: ${err.message ?: err.javaClass.simpleName}"
            stopForegroundCompat()
            stopSelf()
            return
        }
        if (pfd == null) {
            RawCapRuntimeBridge.lastError = "VpnService.establish returned null."
            stopForegroundCompat()
            stopSelf()
            return
        }

        val capDir = File(filesDir, "rawcap")
        RawCapRuntimeBridge.resetCounters(capDir)
        val writer = RawCapPcapWriter(capDir)
        pcapWriter = writer
        tunFd = pfd
        tunOut = FileOutputStream(pfd.fileDescriptor)
        val sel = Selector.open()
        selector = sel
        running = true
        RawCapRuntimeBridge.running.set(true)

        updateNotification("Live RawCap Tunnel ACTIVE • 0 pkts")

        thread(name = "omni-rawcap-tun-read", isDaemon = true) {
            readTunLoop(pfd, sel, writer)
        }
        thread(name = "omni-rawcap-nio", isDaemon = true) {
            nioForwardLoop(sel)
        }
    }

    private fun stopTunnel() {
        running = false
        RawCapRuntimeBridge.running.set(false)
        runCatching { selector?.wakeup() }
        runCatching { tunFd?.close() }
        tunFd = null
        tunOut = null
        runCatching { pcapWriter?.close() }
        pcapWriter = null
        stopForegroundCompat()
    }

    private fun readTunLoop(pfd: ParcelFileDescriptor, sel: Selector, writer: RawCapPcapWriter) {
        val fis = FileInputStream(pfd.fileDescriptor)
        val buf = ByteArray(32768)
        try {
            while (running) {
                val n = fis.read(buf)
                if (n <= 0) continue
                val raw = buf.copyOf(n)
                writer.writePacket(raw, n)
                writer.currentPath()?.let { RawCapRuntimeBridge.activePcapPath = it }
                RawCapRuntimeBridge.packetCount.incrementAndGet()
                RawCapRuntimeBridge.byteCount.addAndGet(n.toLong())

                val parsed = RawCapPacketCodec.parsePacket(raw, n) ?: continue
                if (parsed.protocol == RawCapPacketCodec.PROTO_ICMP && parsed.version == 4) {
                    val reply = RawCapPacketCodec.buildIpv4IcmpEchoReply(raw, n)
                    if (reply != null) writePacketToTun(reply)
                    continue
                }
                if (parsed.protocol == RawCapPacketCodec.PROTO_TCP || parsed.protocol == RawCapPacketCodec.PROTO_UDP) {
                    val meta = RawCapPacketCodec.inspectApplicationMetadata(parsed, raw, n)
                    if (meta != null || (parsed.tcpFlags and RawCapPacketCodec.TCP_SYN) != 0) {
                        val pName = if (parsed.protocol == RawCapPacketCodec.PROTO_TCP) "TCP" else "UDP"
                        RawCapRuntimeBridge.recordFlowHint(
                            pName,
                            "${parsed.srcHost}:${parsed.srcPort}",
                            "${parsed.dstHost}:${parsed.dstPort}",
                            meta
                        )
                    }
                    if (inboundPackets.size < 4096) {
                        inboundPackets.add(parsed to raw)
                        sel.wakeup()
                    } else {
                        RawCapRuntimeBridge.droppedPackets.incrementAndGet()
                    }
                }
            }
        } catch (_: Throwable) {
            // Expected on tunFd close
        } finally {
            runCatching { fis.close() }
        }
    }

    private fun nioForwardLoop(sel: Selector) {
        val udpReadBuf = ByteBuffer.allocate(32768)
        val tcpReadBuf = ByteBuffer.allocate(1400)
        var lastSweepMs = System.currentTimeMillis()
        try {
            while (running) {
                while (true) {
                    val item = inboundPackets.poll() ?: break
                    handleOutboundPacket(sel, item.first, item.second)
                }

                sel.select(400)
                val it = sel.selectedKeys().iterator()
                while (it.hasNext()) {
                    val key = it.next()
                    it.remove()
                    if (!key.isValid) continue
                    val att = key.attachment()
                    if (att is UdpSession) {
                        handleUdpReady(key, att, udpReadBuf)
                    } else if (att is TcpSession) {
                        handleTcpReady(key, att, tcpReadBuf)
                    }
                }

                val now = System.currentTimeMillis()
                if (now - lastSweepMs >= 2000L) {
                    lastSweepMs = now
                    sweepStaleSessions(now)
                    updateNotification(
                        "RawCap LIVE • ${RawCapRuntimeBridge.packetCount.get()} pkts • " +
                            "TCP ${tcpSessions.size} UDP ${udpSessions.size}"
                    )
                }
            }
        } catch (t: Throwable) {
            RawCapRuntimeBridge.lastError = t.message ?: t.javaClass.simpleName
        } finally {
            cleanupAllSessions()
            runCatching { sel.close() }
            selector = null
        }
    }

    private fun handleOutboundPacket(sel: Selector, pkt: RawCapPacketCodec.ParsedIpPacket, raw: ByteArray) {
        val flowKey = FlowKey(pkt.version, pkt.protocol, pkt.srcHost, pkt.srcPort, pkt.dstHost, pkt.dstPort)
        if (pkt.protocol == RawCapPacketCodec.PROTO_UDP) {
            forwardOutboundUdp(sel, flowKey, pkt, raw)
        } else if (pkt.protocol == RawCapPacketCodec.PROTO_TCP) {
            forwardOutboundTcp(sel, flowKey, pkt, raw)
        }
    }

    private fun forwardOutboundUdp(
        sel: Selector,
        key: FlowKey,
        pkt: RawCapPacketCodec.ParsedIpPacket,
        raw: ByteArray
    ) {
        val now = System.currentTimeMillis()
        var session = udpSessions[key]
        if (session == null) {
            runCatching {
                val dc = DatagramChannel.open()
                protect(dc.socket())
                dc.configureBlocking(false)
                dc.connect(InetSocketAddress(InetAddress.getByAddress(pkt.dstIp), pkt.dstPort))
                val sk = dc.register(sel, SelectionKey.OP_READ)
                val created = UdpSession(key, pkt.srcIp, pkt.dstIp, dc, sk, now)
                sk.attach(created)
                udpSessions[key] = created
                session = created
                RawCapRuntimeBridge.activeUdpFlows.set(udpSessions.size)
            }.onFailure {
                RawCapRuntimeBridge.droppedPackets.incrementAndGet()
                return
            }
        }
        val active = session ?: return
        active.lastActiveMs = now
        if (pkt.payloadLength > 0) {
            runCatching {
                active.channel.write(ByteBuffer.wrap(raw, pkt.payloadOffset, pkt.payloadLength))
            }.onFailure {
                closeUdpSession(active)
            }
        }
    }

    private fun handleUdpReady(key: SelectionKey, session: UdpSession, buf: ByteBuffer) {
        if (!key.isReadable) return
        buf.clear()
        val n = runCatching { session.channel.read(buf) }.getOrElse {
            closeUdpSession(session)
            return
        }
        if (n <= 0) return
        session.lastActiveMs = System.currentTimeMillis()
        val payload = ByteArray(n)
        buf.flip()
        buf.get(payload)
        val ipPkt = RawCapPacketCodec.buildUdpPacket(
            version = session.key.version,
            srcIp = session.dstIp,
            srcPort = session.key.dstPort,
            dstIp = session.srcIp,
            dstPort = session.key.srcPort,
            payload = payload,
            payloadLen = n
        )
        writePacketToTun(ipPkt)
    }

    private fun forwardOutboundTcp(
        sel: Selector,
        key: FlowKey,
        pkt: RawCapPacketCodec.ParsedIpPacket,
        raw: ByteArray
    ) {
        val now = System.currentTimeMillis()
        val flags = pkt.tcpFlags
        val existing = tcpSessions[key]

        if ((flags and RawCapPacketCodec.TCP_RST) != 0) {
            if (existing != null) closeTcpSession(existing)
            return
        }

        if ((flags and RawCapPacketCodec.TCP_SYN) != 0 && (flags and RawCapPacketCodec.TCP_ACK) == 0) {
            if (existing != null) closeTcpSession(existing)
            runCatching {
                val sc = SocketChannel.open()
                protect(sc.socket())
                sc.configureBlocking(false)
                val connectedNow = sc.connect(InetSocketAddress(InetAddress.getByAddress(pkt.dstIp), pkt.dstPort))
                val initSeq = (random.nextInt() and 0x7FFFFFFF).toLong()
                val session = TcpSession(
                    key = key,
                    srcIp = pkt.srcIp,
                    dstIp = pkt.dstIp,
                    channel = sc,
                    selKey = null,
                    state = if (connectedNow) TcpState.ESTABLISHED else TcpState.CONNECTING,
                    rcvNxt = (pkt.tcpSeq + 1L) and 0xFFFFFFFFL,
                    sndNxt = initSeq,
                    lastClientAck = initSeq,
                    peerWindow = pkt.tcpWindow.coerceAtLeast(16384),
                    lastActiveMs = now
                )
                val ops = if (connectedNow) SelectionKey.OP_READ else SelectionKey.OP_CONNECT
                val sk = sc.register(sel, ops, session)
                session.selKey = sk
                tcpSessions[key] = session
                RawCapRuntimeBridge.activeTcpFlows.set(tcpSessions.size)

                if (connectedNow) {
                    sendTcpSynAck(session)
                }
            }.onFailure {
                sendTcpReset(key, pkt.dstIp, pkt.srcIp, pkt.tcpSeq + 1L)
            }
            return
        }

        val session = existing ?: run {
            sendTcpReset(key, pkt.dstIp, pkt.srcIp, (pkt.tcpSeq + pkt.payloadLength + 1L) and 0xFFFFFFFFL)
            return
        }
        session.lastActiveMs = now

        if ((flags and RawCapPacketCodec.TCP_ACK) != 0) {
            if (seqGt(pkt.tcpAck, session.lastClientAck)) {
                session.lastClientAck = pkt.tcpAck
            }
            session.peerWindow = pkt.tcpWindow.coerceAtLeast(0)
            rearmTcpInterests(session)
        }

        if (pkt.payloadLength > 0 && session.state != TcpState.CLOSING) {
            val segLen = pkt.payloadLength
            if (pkt.tcpSeq == session.rcvNxt) {
                val chunk = raw.copyOfRange(pkt.payloadOffset, pkt.payloadOffset + segLen)
                session.toRemoteQueue.addLast(ByteBuffer.wrap(chunk))
                session.rcvNxt = (session.rcvNxt + segLen.toLong()) and 0xFFFFFFFFL
                drainOooBuffer(session)
                flushToRemoteTcp(session)
                sendTcpAck(session)
            } else if (seqGt(pkt.tcpSeq, session.rcvNxt)) {
                if (session.oooBuffer.size < 16) {
                    session.oooBuffer[pkt.tcpSeq] = raw.copyOfRange(pkt.payloadOffset, pkt.payloadOffset + segLen)
                }
                sendTcpAck(session)
            } else {
                sendTcpAck(session)
            }
        }

        if ((flags and RawCapPacketCodec.TCP_FIN) != 0 && !session.clientFinSeen) {
            if (pkt.tcpSeq == session.rcvNxt || (pkt.tcpSeq + pkt.payloadLength) == session.rcvNxt) {
                session.clientFinSeen = true
                session.rcvNxt = (session.rcvNxt + 1L) and 0xFFFFFFFFL
                flushToRemoteTcp(session)
                if (session.toRemoteQueue.isEmpty()) {
                    runCatching { session.channel.shutdownOutput() }
                }
                sendTcpAck(session)
                if (session.remoteEofSent) {
                    closeTcpSession(session)
                }
            } else {
                sendTcpAck(session)
            }
        }
    }

    private fun drainOooBuffer(session: TcpSession) {
        while (session.oooBuffer.isNotEmpty()) {
            val firstSeq = session.oooBuffer.firstKey()
            if (firstSeq == session.rcvNxt) {
                val bytes = session.oooBuffer.remove(firstSeq) ?: break
                session.toRemoteQueue.addLast(ByteBuffer.wrap(bytes))
                session.rcvNxt = (session.rcvNxt + bytes.size.toLong()) and 0xFFFFFFFFL
            } else {
                break
            }
        }
    }

    private fun handleTcpReady(key: SelectionKey, session: TcpSession, readBuf: ByteBuffer) {
        session.lastActiveMs = System.currentTimeMillis()
        if (key.isConnectable) {
            val ok = runCatching { session.channel.finishConnect() }.getOrDefault(false)
            if (!ok) {
                sendTcpReset(session.key, session.dstIp, session.srcIp, session.rcvNxt)
                closeTcpSession(session)
                return
            }
            session.state = TcpState.ESTABLISHED
            sendTcpSynAck(session)
            rearmTcpInterests(session)
            return
        }
        if (key.isValid && key.isWritable) {
            flushToRemoteTcp(session)
            if (session.clientFinSeen && session.toRemoteQueue.isEmpty()) {
                runCatching { session.channel.shutdownOutput() }
            }
        }
        if (key.isValid && key.isReadable) {
            val inFlight = RawCapPacketCodec.u32Diff(session.sndNxt, session.lastClientAck)
            val avail = (session.peerWindow.toLong() - inFlight).coerceAtLeast(0L)
            if (avail <= 0L) {
                rearmTcpInterests(session)
                return
            }
            readBuf.clear()
            readBuf.limit(avail.coerceAtMost(1400L).toInt())
            val n = runCatching { session.channel.read(readBuf) }.getOrElse {
                sendTcpReset(session.key, session.dstIp, session.srcIp, session.rcvNxt)
                closeTcpSession(session)
                return
            }
            if (n == -1) {
                if (!session.remoteEofSent) {
                    session.remoteEofSent = true
                    session.state = TcpState.CLOSING
                    sendTcpFinAck(session)
                }
                if (session.clientFinSeen) {
                    closeTcpSession(session)
                } else {
                    key.interestOps(key.interestOps() and SelectionKey.OP_READ.inv())
                }
                return
            }
            if (n > 0) {
                val payload = ByteArray(n)
                readBuf.flip()
                readBuf.get(payload)
                val pkt = RawCapPacketCodec.buildTcpPacket(
                    version = session.key.version,
                    srcIp = session.dstIp,
                    srcPort = session.key.dstPort,
                    dstIp = session.srcIp,
                    dstPort = session.key.srcPort,
                    seq = session.sndNxt,
                    ack = session.rcvNxt,
                    flags = RawCapPacketCodec.TCP_PSH or RawCapPacketCodec.TCP_ACK,
                    window = 65535,
                    payload = payload,
                    payloadLen = n
                )
                writePacketToTun(pkt)
                session.sndNxt = (session.sndNxt + n.toLong()) and 0xFFFFFFFFL
                rearmTcpInterests(session)
            }
        }
    }

    private fun flushToRemoteTcp(session: TcpSession) {
        while (session.toRemoteQueue.isNotEmpty()) {
            val bb = session.toRemoteQueue.first()
            runCatching { session.channel.write(bb) }.onFailure {
                sendTcpReset(session.key, session.dstIp, session.srcIp, session.rcvNxt)
                closeTcpSession(session)
                return
            }
            if (bb.hasRemaining()) break
            session.toRemoteQueue.removeFirst()
        }
        rearmTcpInterests(session)
    }

    private fun rearmTcpInterests(session: TcpSession) {
        val sk = session.selKey ?: return
        if (!sk.isValid || session.state == TcpState.CONNECTING) return
        var ops = 0
        if (!session.remoteEofSent) {
            val inFlight = RawCapPacketCodec.u32Diff(session.sndNxt, session.lastClientAck)
            if (session.peerWindow > inFlight) ops = ops or SelectionKey.OP_READ
        }
        if (session.toRemoteQueue.isNotEmpty()) ops = ops or SelectionKey.OP_WRITE
        if (sk.interestOps() != ops) sk.interestOps(ops)
    }

    private fun sendTcpSynAck(session: TcpSession) {
        val pkt = RawCapPacketCodec.buildTcpPacket(
            version = session.key.version,
            srcIp = session.dstIp,
            srcPort = session.key.dstPort,
            dstIp = session.srcIp,
            dstPort = session.key.srcPort,
            seq = session.sndNxt,
            ack = session.rcvNxt,
            flags = RawCapPacketCodec.TCP_SYN or RawCapPacketCodec.TCP_ACK,
            window = 65535,
            options = RawCapPacketCodec.MSS_1400_OPTION
        )
        writePacketToTun(pkt)
        session.sndNxt = (session.sndNxt + 1L) and 0xFFFFFFFFL
    }

    private fun sendTcpAck(session: TcpSession) {
        val pkt = RawCapPacketCodec.buildTcpPacket(
            version = session.key.version,
            srcIp = session.dstIp,
            srcPort = session.key.dstPort,
            dstIp = session.srcIp,
            dstPort = session.key.srcPort,
            seq = session.sndNxt,
            ack = session.rcvNxt,
            flags = RawCapPacketCodec.TCP_ACK,
            window = 65535
        )
        writePacketToTun(pkt)
    }

    private fun sendTcpFinAck(session: TcpSession) {
        val pkt = RawCapPacketCodec.buildTcpPacket(
            version = session.key.version,
            srcIp = session.dstIp,
            srcPort = session.key.dstPort,
            dstIp = session.srcIp,
            dstPort = session.key.srcPort,
            seq = session.sndNxt,
            ack = session.rcvNxt,
            flags = RawCapPacketCodec.TCP_FIN or RawCapPacketCodec.TCP_ACK,
            window = 65535
        )
        writePacketToTun(pkt)
        session.sndNxt = (session.sndNxt + 1L) and 0xFFFFFFFFL
    }

    private fun sendTcpReset(key: FlowKey, srcIp: ByteArray, dstIp: ByteArray, ackSeq: Long) {
        val pkt = RawCapPacketCodec.buildTcpPacket(
            version = key.version,
            srcIp = srcIp,
            srcPort = key.dstPort,
            dstIp = dstIp,
            dstPort = key.srcPort,
            seq = 0L,
            ack = ackSeq,
            flags = RawCapPacketCodec.TCP_RST or RawCapPacketCodec.TCP_ACK,
            window = 0
        )
        writePacketToTun(pkt)
    }

    private fun writePacketToTun(pkt: ByteArray) {
        val out = tunOut ?: return
        val writer = pcapWriter
        synchronized(tunWriteLock) {
            runCatching {
                writer?.writePacket(pkt, pkt.size)
                writer?.currentPath()?.let { RawCapRuntimeBridge.activePcapPath = it }
                RawCapRuntimeBridge.packetCount.incrementAndGet()
                RawCapRuntimeBridge.byteCount.addAndGet(pkt.size.toLong())
                out.write(pkt)
            }.onFailure {
                RawCapRuntimeBridge.droppedPackets.incrementAndGet()
            }
        }
    }

    private fun closeUdpSession(session: UdpSession) {
        runCatching { session.selKey.cancel() }
        runCatching { session.channel.close() }
        udpSessions.remove(session.key)
        RawCapRuntimeBridge.activeUdpFlows.set(udpSessions.size)
    }

    private fun closeTcpSession(session: TcpSession) {
        runCatching { session.selKey?.cancel() }
        runCatching { session.channel.close() }
        tcpSessions.remove(session.key)
        RawCapRuntimeBridge.activeTcpFlows.set(tcpSessions.size)
    }

    private fun sweepStaleSessions(now: Long) {
        for (u in udpSessions.values.filter { now - it.lastActiveMs > 45_000L }) {
            closeUdpSession(u)
        }
        for (t in tcpSessions.values.toList()) {
            val maxIdle = when {
                t.state == TcpState.CONNECTING -> 15_000L
                t.state == TcpState.CLOSING -> 5_000L
                else -> 120_000L
            }
            if (now - t.lastActiveMs > maxIdle) {
                closeTcpSession(t)
            } else if (t.state == TcpState.ESTABLISHED) {
                rearmTcpInterests(t)
            }
        }
    }

    private fun cleanupAllSessions() {
        for (u in udpSessions.values.toList()) closeUdpSession(u)
        for (t in tcpSessions.values.toList()) closeTcpSession(t)
    }

    private fun seqGt(a: Long, b: Long): Boolean {
        val diff = ((a - b) and 0xFFFFFFFFL)
        return diff in 1L..0x7FFFFFFFL
    }

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java) ?: return
            val existing = nm.getNotificationChannel(CHANNEL_ID)
            if (existing == null) {
                nm.createNotificationChannel(
                    NotificationChannel(CHANNEL_ID, "Omni RawCap Packet Tunnel", NotificationManager.IMPORTANCE_LOW)
                )
            }
        }
    }

    private fun buildNotification(text: String): Notification {
        val launchIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, OmniRuntimeActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = PendingIntent.getService(
            this,
            1,
            Intent(this, OmniRawCapVpnService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE
        )
        val b = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        return b.setContentTitle("Antigravity RawCap Tunnel")
            .setContentText(text)
            .setSmallIcon(android.R.drawable.stat_sys_upload_done)
            .setOngoing(true)
            .setContentIntent(launchIntent)
            .addAction(android.R.drawable.ic_media_pause, "Stop RawCap", stopIntent)
            .build()
    }

    private fun updateNotification(text: String) {
        val nm = getSystemService(NotificationManager::class.java) ?: return
        nm.notify(NOTIF_ID, buildNotification(text))
    }

    @Suppress("DEPRECATION")
    private fun stopForegroundCompat() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            stopForeground(STOP_FOREGROUND_REMOVE)
        } else {
            stopForeground(true)
        }
    }

    companion object {
        const val CHANNEL_ID = "omni_rawcap_vpn"
        const val NOTIF_ID = 8789
        const val ACTION_START = "com.antigravity.omni.rawcap.START"
        const val ACTION_STOP = "com.antigravity.omni.rawcap.STOP"
        const val EXTRA_EXCLUDE_VSCODROID = "exclude_vscodroid"

        fun installBridgeHandlers(appContext: Context) {
            RawCapRuntimeBridge.consentGranted.set(prepare(appContext) == null)
            RawCapRuntimeBridge.startHandler = { excludeVscodroid ->
                val needsConsent = prepare(appContext) != null
                if (needsConsent) {
                    false to "VPN consent dialog required first (tap RawCap Tunnel in Omni UI)."
                } else {
                    val i = Intent(appContext, OmniRawCapVpnService::class.java)
                        .setAction(ACTION_START)
                        .putExtra(EXTRA_EXCLUDE_VSCODROID, excludeVscodroid)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                        appContext.startForegroundService(i)
                    } else {
                        appContext.startService(i)
                    }
                    true to "RawCap VpnService starting."
                }
            }
            RawCapRuntimeBridge.stopHandler = {
                val i = Intent(appContext, OmniRawCapVpnService::class.java).setAction(ACTION_STOP)
                appContext.startService(i)
                true
            }
        }
    }
}
