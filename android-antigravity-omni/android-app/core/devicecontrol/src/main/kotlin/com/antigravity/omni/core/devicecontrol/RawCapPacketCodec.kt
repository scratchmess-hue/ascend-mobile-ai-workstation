package com.antigravity.omni.core.devicecontrol

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.BufferedOutputStream
import java.io.File
import java.io.FileOutputStream
import java.net.InetAddress
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

/**
 * Pure-Kotlin IPv4/IPv6 + TCP/UDP/ICMP codec, RFC checksum calculator,
 * DLT_RAW (linktype 101) libpcap ring writer, and read-only L7 header metadata
 * inspector (DNS QNAME, HTTP Host, TLS ClientHello SNI).
 */
object RawCapPacketCodec {
    const val PROTO_ICMP = 1
    const val PROTO_TCP = 6
    const val PROTO_UDP = 17
    const val PROTO_ICMPV6 = 58

    const val TCP_FIN = 0x01
    const val TCP_SYN = 0x02
    const val TCP_RST = 0x04
    const val TCP_PSH = 0x08
    const val TCP_ACK = 0x10

    data class ParsedIpPacket(
        val version: Int,
        val protocol: Int,
        val srcIp: ByteArray,
        val dstIp: ByteArray,
        val srcPort: Int,
        val dstPort: Int,
        val tcpSeq: Long,
        val tcpAck: Long,
        val tcpFlags: Int,
        val tcpWindow: Int,
        val payloadOffset: Int,
        val payloadLength: Int
    ) {
        val srcHost: String get() = InetAddress.getByAddress(srcIp).hostAddress.orEmpty()
        val dstHost: String get() = InetAddress.getByAddress(dstIp).hostAddress.orEmpty()
    }

    fun parsePacket(raw: ByteArray, length: Int = raw.size): ParsedIpPacket? {
        if (length < 20 || length > raw.size) return null
        val version = (raw[0].toInt() ushr 4) and 0x0F
        return when (version) {
            4 -> parseIpv4(raw, length)
            6 -> parseIpv6(raw, length)
            else -> null
        }
    }

    private fun parseIpv4(raw: ByteArray, length: Int): ParsedIpPacket? {
        val ihl = (raw[0].toInt() and 0x0F) * 4
        if (ihl < 20 || length < ihl) return null
        val totalLen = u16(raw, 2).coerceAtMost(length)
        if (totalLen < ihl) return null
        val proto = raw[9].toInt() and 0xFF
        val src = raw.copyOfRange(12, 16)
        val dst = raw.copyOfRange(16, 20)
        return parseTransport(4, proto, src, dst, raw, ihl, totalLen)
    }

    private fun parseIpv6(raw: ByteArray, length: Int): ParsedIpPacket? {
        if (length < 40) return null
        val payloadLen = u16(raw, 4)
        val totalLen = (40 + payloadLen).coerceAtMost(length)
        var nextHdr = raw[6].toInt() and 0xFF
        var offset = 40
        // Skip common IPv6 extension headers bounded cleanly
        var hops = 0
        while (hops < 4 && (nextHdr == 0 || nextHdr == 43 || nextHdr == 60)) {
            if (offset + 8 > totalLen) return null
            nextHdr = raw[offset].toInt() and 0xFF
            val extLen = ((raw[offset + 1].toInt() and 0xFF) + 1) * 8
            offset += extLen
            hops++
        }
        val src = raw.copyOfRange(8, 24)
        val dst = raw.copyOfRange(24, 40)
        return parseTransport(6, nextHdr, src, dst, raw, offset, totalLen)
    }

    private fun parseTransport(
        version: Int,
        proto: Int,
        src: ByteArray,
        dst: ByteArray,
        raw: ByteArray,
        l4Offset: Int,
        totalLen: Int
    ): ParsedIpPacket {
        if (proto == PROTO_TCP && l4Offset + 20 <= totalLen) {
            val srcPort = u16(raw, l4Offset)
            val dstPort = u16(raw, l4Offset + 2)
            val seq = u32(raw, l4Offset + 4)
            val ack = u32(raw, l4Offset + 8)
            val dataOff = ((raw[l4Offset + 12].toInt() ushr 4) and 0x0F) * 4
            val hdrLen = dataOff.coerceAtLeast(20)
            val flags = raw[l4Offset + 13].toInt() and 0xFF
            val window = u16(raw, l4Offset + 14)
            val payOff = (l4Offset + hdrLen).coerceAtMost(totalLen)
            return ParsedIpPacket(
                version = version,
                protocol = proto,
                srcIp = src,
                dstIp = dst,
                srcPort = srcPort,
                dstPort = dstPort,
                tcpSeq = seq,
                tcpAck = ack,
                tcpFlags = flags,
                tcpWindow = window,
                payloadOffset = payOff,
                payloadLength = (totalLen - payOff).coerceAtLeast(0)
            )
        }
        if (proto == PROTO_UDP && l4Offset + 8 <= totalLen) {
            val srcPort = u16(raw, l4Offset)
            val dstPort = u16(raw, l4Offset + 2)
            val payOff = l4Offset + 8
            return ParsedIpPacket(
                version = version,
                protocol = proto,
                srcIp = src,
                dstIp = dst,
                srcPort = srcPort,
                dstPort = dstPort,
                tcpSeq = 0L,
                tcpAck = 0L,
                tcpFlags = 0,
                tcpWindow = 0,
                payloadOffset = payOff,
                payloadLength = (totalLen - payOff).coerceAtLeast(0)
            )
        }
        return ParsedIpPacket(
            version = version,
            protocol = proto,
            srcIp = src,
            dstIp = dst,
            srcPort = 0,
            dstPort = 0,
            tcpSeq = 0L,
            tcpAck = 0L,
            tcpFlags = 0,
            tcpWindow = 0,
            payloadOffset = l4Offset.coerceAtMost(totalLen),
            payloadLength = (totalLen - l4Offset).coerceAtLeast(0)
        )
    }

    fun buildUdpPacket(
        version: Int,
        srcIp: ByteArray,
        srcPort: Int,
        dstIp: ByteArray,
        dstPort: Int,
        payload: ByteArray,
        payloadLen: Int = payload.size
    ): ByteArray {
        val ipLen = if (version == 6) 40 else 20
        val udpLen = 8 + payloadLen
        val out = ByteArray(ipLen + udpLen)

        if (version == 6) {
            writeIpv6Header(out, PROTO_UDP, udpLen, srcIp, dstIp)
        } else {
            writeIpv4Header(out, PROTO_UDP, ipLen + udpLen, srcIp, dstIp)
        }

        val l4 = ipLen
        put16(out, l4, srcPort)
        put16(out, l4 + 2, dstPort)
        put16(out, l4 + 4, udpLen)
        put16(out, l4 + 6, 0)
        System.arraycopy(payload, 0, out, l4 + 8, payloadLen)

        val cksum = transportChecksum(version, PROTO_UDP, srcIp, dstIp, out, l4, udpLen)
        put16(out, l4 + 6, if (cksum == 0) 0xFFFF else cksum)
        return out
    }

    fun buildTcpPacket(
        version: Int,
        srcIp: ByteArray,
        srcPort: Int,
        dstIp: ByteArray,
        dstPort: Int,
        seq: Long,
        ack: Long,
        flags: Int,
        window: Int,
        payload: ByteArray = EMPTY_BYTES,
        payloadLen: Int = payload.size,
        options: ByteArray = EMPTY_BYTES
    ): ByteArray {
        val ipLen = if (version == 6) 40 else 20
        val optPadLen = ((options.size + 3) / 4) * 4
        val tcpHdrLen = 20 + optPadLen
        val l4Len = tcpHdrLen + payloadLen
        val out = ByteArray(ipLen + l4Len)

        if (version == 6) {
            writeIpv6Header(out, PROTO_TCP, l4Len, srcIp, dstIp)
        } else {
            writeIpv4Header(out, PROTO_TCP, ipLen + l4Len, srcIp, dstIp)
        }

        val l4 = ipLen
        put16(out, l4, srcPort)
        put16(out, l4 + 2, dstPort)
        put32(out, l4 + 4, seq)
        put32(out, l4 + 8, ack)
        out[l4 + 12] = (((tcpHdrLen / 4) shl 4) and 0xF0).toByte()
        out[l4 + 13] = (flags and 0xFF).toByte()
        put16(out, l4 + 14, window.coerceIn(0, 65535))
        put16(out, l4 + 16, 0)
        put16(out, l4 + 18, 0)
        if (options.isNotEmpty()) {
            System.arraycopy(options, 0, out, l4 + 20, options.size)
        }
        if (payloadLen > 0) {
            System.arraycopy(payload, 0, out, l4 + tcpHdrLen, payloadLen)
        }

        val cksum = transportChecksum(version, PROTO_TCP, srcIp, dstIp, out, l4, l4Len)
        put16(out, l4 + 16, cksum)
        return out
    }

    fun buildIpv4IcmpEchoReply(request: ByteArray, length: Int): ByteArray? {
        if (length < 28) return null
        val ihl = (request[0].toInt() and 0x0F) * 4
        if (ihl < 20 || length < ihl + 8) return null
        if ((request[ihl].toInt() and 0xFF) != 8) return null // Not Echo Request
        val out = request.copyOf(length)
        // Swap src <-> dst
        System.arraycopy(request, 16, out, 12, 4)
        System.arraycopy(request, 12, out, 16, 4)
        out[8] = 64.toByte() // TTL
        put16(out, 10, 0)
        put16(out, 10, internetChecksum(out, 0, ihl))
        out[ihl] = 0 // Echo Reply type = 0
        put16(out, ihl + 2, 0)
        put16(out, ihl + 2, internetChecksum(out, ihl, length - ihl))
        return out
    }

    fun inspectApplicationMetadata(pkt: ParsedIpPacket, raw: ByteArray, length: Int = raw.size): String? {
        if (pkt.payloadLength <= 0 || pkt.payloadOffset + pkt.payloadLength > length) return null
        if (pkt.protocol == PROTO_UDP && (pkt.dstPort == 53 || pkt.srcPort == 53)) {
            return parseDnsQname(raw, pkt.payloadOffset, pkt.payloadLength)?.let { "DNS:$it" }
        }
        if (pkt.protocol == PROTO_TCP) {
            parseTlsSni(raw, pkt.payloadOffset, pkt.payloadLength)?.let { return "TLS:$it" }
            parseHttpHost(raw, pkt.payloadOffset, pkt.payloadLength)?.let { return "HTTP:$it" }
        }
        return null
    }

    internal fun parseDnsQname(buf: ByteArray, offset: Int, len: Int): String? {
        if (len < 13) return null
        val qdCount = u16(buf, offset + 4)
        if (qdCount <= 0) return null
        var pos = offset + 12
        val end = offset + len
        val labels = mutableListOf<String>()
        while (pos < end) {
            val l = buf[pos].toInt() and 0xFF
            if (l == 0) break
            if ((l and 0xC0) != 0 || pos + 1 + l > end || labels.size > 16) return null
            labels += String(buf, pos + 1, l, Charsets.US_ASCII)
            pos += 1 + l
        }
        return if (labels.isNotEmpty()) labels.joinToString(".") else null
    }

    internal fun parseTlsSni(buf: ByteArray, offset: Int, len: Int): String? {
        if (len < 44) return null
        // TLS Record: ContentType Handshake(22), Version 0x030x, ClientHello(1)
        if ((buf[offset].toInt() and 0xFF) != 22 || (buf[offset + 1].toInt() and 0xFF) != 3) return null
        val end = offset + len
        var pos = offset + 5
        if (pos + 38 >= end || (buf[pos].toInt() and 0xFF) != 1) return null
        pos += 38 // handshake hdr (4) + version (2) + random (32)
        val sessIdLen = buf[pos].toInt() and 0xFF
        pos += 1 + sessIdLen
        if (pos + 2 > end) return null
        val csLen = u16(buf, pos)
        pos += 2 + csLen
        if (pos + 1 > end) return null
        val compLen = buf[pos].toInt() and 0xFF
        pos += 1 + compLen
        if (pos + 2 > end) return null
        val extTotal = u16(buf, pos)
        pos += 2
        val extEnd = (pos + extTotal).coerceAtMost(end)
        while (pos + 4 <= extEnd) {
            val extType = u16(buf, pos)
            val extLen = u16(buf, pos + 2)
            pos += 4
            if (pos + extLen > extEnd) break
            if (extType == 0 && extLen >= 5) {
                val listLen = u16(buf, pos)
                val nameType = buf[pos + 2].toInt() and 0xFF
                val nameLen = u16(buf, pos + 3)
                if (nameType == 0 && nameLen > 0 && pos + 5 + nameLen <= pos + 2 + listLen && pos + 5 + nameLen <= extEnd) {
                    return String(buf, pos + 5, nameLen, Charsets.US_ASCII)
                }
            }
            pos += extLen
        }
        return null
    }

    private fun parseHttpHost(buf: ByteArray, offset: Int, len: Int): String? {
        val sampleLen = len.coerceAtMost(512)
        val head = String(buf, offset, sampleLen, Charsets.ISO_8859_1)
        if (!head.startsWith("GET ") && !head.startsWith("POST ") && !head.startsWith("PUT ") &&
            !head.startsWith("HEAD ") && !head.startsWith("CONNECT ")
        ) {
            return null
        }
        for (line in head.split("\r\n")) {
            if (line.startsWith("Host:", ignoreCase = true)) {
                return line.substring(5).trim().take(120)
            }
        }
        return null
    }

    private fun writeIpv4Header(out: ByteArray, proto: Int, totalLen: Int, src: ByteArray, dst: ByteArray) {
        out[0] = 0x45.toByte()
        out[1] = 0x00
        put16(out, 2, totalLen)
        put16(out, 4, 0)
        put16(out, 6, 0x4000) // Don't Fragment
        out[8] = 64.toByte()
        out[9] = (proto and 0xFF).toByte()
        put16(out, 10, 0)
        System.arraycopy(src, 0, out, 12, 4)
        System.arraycopy(dst, 0, out, 16, 4)
        put16(out, 10, internetChecksum(out, 0, 20))
    }

    private fun writeIpv6Header(out: ByteArray, proto: Int, payloadLen: Int, src: ByteArray, dst: ByteArray) {
        out[0] = 0x60.toByte()
        out[1] = 0
        out[2] = 0
        out[3] = 0
        put16(out, 4, payloadLen)
        out[6] = (proto and 0xFF).toByte()
        out[7] = 64.toByte()
        System.arraycopy(src, 0, out, 8, 16)
        System.arraycopy(dst, 0, out, 24, 16)
    }

    internal fun transportChecksum(
        version: Int,
        proto: Int,
        src: ByteArray,
        dst: ByteArray,
        pkt: ByteArray,
        l4Offset: Int,
        l4Len: Int
    ): Int {
        var sum = 0L
        sum += sumBytes(src)
        sum += sumBytes(dst)
        sum += (proto and 0xFF).toLong()
        sum += (l4Len.toLong() and 0xFFFFL)
        sum += ((l4Len.toLong() ushr 16) and 0xFFFFL)
        sum = sumBytesInto(sum, pkt, l4Offset, l4Len)
        while ((sum ushr 16) != 0L) {
            sum = (sum and 0xFFFFL) + (sum ushr 16)
        }
        return (sum.inv() and 0xFFFFL).toInt()
    }

    internal fun internetChecksum(buf: ByteArray, offset: Int, len: Int): Int {
        var sum = sumBytesInto(0L, buf, offset, len)
        while ((sum ushr 16) != 0L) {
            sum = (sum and 0xFFFFL) + (sum ushr 16)
        }
        return (sum.inv() and 0xFFFFL).toInt()
    }

    private fun sumBytes(bytes: ByteArray): Long = sumBytesInto(0L, bytes, 0, bytes.size)

    private fun sumBytesInto(acc: Long, buf: ByteArray, offset: Int, len: Int): Long {
        var sum = acc
        var i = offset
        val end = offset + len
        while (i + 1 < end) {
            val w = ((buf[i].toInt() and 0xFF) shl 8) or (buf[i + 1].toInt() and 0xFF)
            sum += w.toLong()
            i += 2
        }
        if (i < end) {
            sum += ((buf[i].toInt() and 0xFF) shl 8).toLong()
        }
        return sum
    }

    fun u16(b: ByteArray, off: Int): Int =
        ((b[off].toInt() and 0xFF) shl 8) or (b[off + 1].toInt() and 0xFF)

    fun u32(b: ByteArray, off: Int): Long =
        ((b[off].toLong() and 0xFFL) shl 24) or
            ((b[off + 1].toLong() and 0xFFL) shl 16) or
            ((b[off + 2].toLong() and 0xFFL) shl 8) or
            (b[off + 3].toLong() and 0xFFL)

    fun put16(b: ByteArray, off: Int, v: Int) {
        b[off] = ((v ushr 8) and 0xFF).toByte()
        b[off + 1] = (v and 0xFF).toByte()
    }

    fun put32(b: ByteArray, off: Int, v: Long) {
        b[off] = ((v ushr 24) and 0xFF).toByte()
        b[off + 1] = ((v ushr 16) and 0xFF).toByte()
        b[off + 2] = ((v ushr 8) and 0xFF).toByte()
        b[off + 3] = (v and 0xFF).toByte()
    }

    fun u32Diff(a: Long, b: Long): Long = ((a - b) and 0xFFFFFFFFL)

    private val EMPTY_BYTES = ByteArray(0)
    val MSS_1400_OPTION = byteArrayOf(0x02, 0x04, 0x05, 0x78)
}

/**
 * Thread-safe libpcap ring recorder writing DLT_RAW (101) raw IPv4/IPv6 packets.
 */
class RawCapPcapWriter(
    private val captureDir: File,
    private val maxFileBytes: Long = 24L * 1024L * 1024L,
    private val maxRotatedFiles: Int = 3
) {
    private val lock = Any()
    private var outStream: BufferedOutputStream? = null
    private var currentFile: File? = null
    private var currentBytes = 0L

    fun currentPath(): String? = synchronized(lock) { currentFile?.absolutePath }

    fun writePacket(packet: ByteArray, length: Int = packet.size, nowMs: Long = System.currentTimeMillis()) {
        if (length <= 0) return
        val capLen = length.coerceAtMost(65535)
        synchronized(lock) {
            ensureOpen(nowMs)
            val sec = (nowMs / 1000L).toInt()
            val usec = ((nowMs % 1000L) * 1000L).toInt()
            val hdr = ByteBuffer.allocate(16).order(ByteOrder.LITTLE_ENDIAN)
                .putInt(sec)
                .putInt(usec)
                .putInt(capLen)
                .putInt(length)
                .array()
            val stream = outStream ?: return
            stream.write(hdr)
            stream.write(packet, 0, capLen)
            stream.flush()
            currentBytes += 16L + capLen
            if (currentBytes >= maxFileBytes) {
                closeLocked()
            }
        }
    }

    fun close() {
        synchronized(lock) { closeLocked() }
    }

    private fun ensureOpen(nowMs: Long) {
        if (outStream != null) return
        captureDir.mkdirs()
        pruneOldFiles()
        val sec = nowMs / 1000L
        val file = File(captureDir, "rawcap_$sec.pcap")
        val fos = FileOutputStream(file, false)
        val bos = BufferedOutputStream(fos, 32768)
        // Classic libpcap header: magic 0xa1b2c3d4, v2.4, tz=0, sigfigs=0, snaplen=65535, linktype=101 (DLT_RAW)
        val globalHdr = ByteBuffer.allocate(24).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(0xA1B2C3D4.toInt())
            .putShort(2)
            .putShort(4)
            .putInt(0)
            .putInt(0)
            .putInt(65535)
            .putInt(101)
            .array()
        bos.write(globalHdr)
        bos.flush()
        outStream = bos
        currentFile = file
        currentBytes = 24L
    }

    private fun closeLocked() {
        runCatching { outStream?.flush() }
        runCatching { outStream?.close() }
        outStream = null
    }

    private fun pruneOldFiles() {
        val pcaps = captureDir.listFiles { f -> f.isFile && f.name.endsWith(".pcap") }
            ?.sortedByDescending { it.lastModified() }
            ?: return
        for (old in pcaps.drop((maxRotatedFiles - 1).coerceAtLeast(1))) {
            runCatching { old.delete() }
        }
    }
}

/**
 * Process-wide RawCap controller bridge shared between `OmniRawCapVpnService`,
 * `OmniRuntimeActivity`, and `DeviceToolRegistry` without circular Gradle/module deps.
 */
object RawCapRuntimeBridge {
    val running = AtomicBoolean(false)
    val consentGranted = AtomicBoolean(false)
    val packetCount = AtomicLong(0L)
    val byteCount = AtomicLong(0L)
    val activeTcpFlows = AtomicInteger(0)
    val activeUdpFlows = AtomicInteger(0)
    val droppedPackets = AtomicLong(0L)

    @Volatile var activePcapPath: String = ""
    @Volatile var lastCaptureDir: String = ""
    @Volatile var lastError: String = ""

    @Volatile var startHandler: ((excludeVscodroid: Boolean) -> Pair<Boolean, String>)? = null
    @Volatile var stopHandler: (() -> Boolean)? = null

    private val lock = Any()
    private val recentFlows = ArrayDeque<JsonObject>(64)

    fun recordFlowHint(proto: String, src: String, dst: String, meta: String? = null) {
        val obj = buildJsonObject {
            put("proto", proto)
            put("src", src)
            put("dst", dst)
            if (!meta.isNullOrBlank()) put("meta", meta)
            put("atSec", System.currentTimeMillis() / 1000L)
        }
        synchronized(lock) {
            if (recentFlows.size >= 40) recentFlows.removeFirst()
            recentFlows.addLast(obj)
        }
    }

    fun latestPcapFile(fallbackDir: File? = null): File? {
        val explicit = activePcapPath.takeIf { it.isNotBlank() }?.let { File(it) }
        if (explicit != null && explicit.exists() && explicit.length() > 24) return explicit
        val dir = lastCaptureDir.takeIf { it.isNotBlank() }?.let { File(it) } ?: fallbackDir
        if (dir == null || !dir.isDirectory) return null
        return dir.listFiles { f -> f.isFile && f.name.endsWith(".pcap") }
            ?.maxByOrNull { it.lastModified() }
    }

    fun snapshotJson(captureDir: File? = null): JsonObject {
        val pcap = latestPcapFile(captureDir)
        val flowsArr: JsonArray = synchronized(lock) {
            buildJsonArray { recentFlows.forEach { add(it) } }
        }
        return buildJsonObject {
            put("running", running.get())
            put("consentGranted", consentGranted.get())
            put("packetCount", packetCount.get())
            put("byteCount", byteCount.get())
            put("activeTcpFlows", activeTcpFlows.get())
            put("activeUdpFlows", activeUdpFlows.get())
            put("droppedPackets", droppedPackets.get())
            put("pcapPath", pcap?.absolutePath ?: activePcapPath)
            put("pcapBytes", pcap?.length() ?: 0L)
            put("lastError", lastError)
            put("recentFlows", flowsArr)
        }
    }

    fun resetCounters(dir: File) {
        packetCount.set(0L)
        byteCount.set(0L)
        activeTcpFlows.set(0)
        activeUdpFlows.set(0)
        droppedPackets.set(0L)
        lastCaptureDir = dir.absolutePath
        lastError = ""
        synchronized(lock) { recentFlows.clear() }
    }
}
