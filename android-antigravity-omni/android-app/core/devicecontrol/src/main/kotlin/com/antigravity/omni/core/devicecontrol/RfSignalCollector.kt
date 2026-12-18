package com.antigravity.omni.core.devicecontrol

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.LocationManager
import android.net.wifi.ScanResult
import android.net.wifi.WifiManager
import android.os.Build
import android.os.SystemClock
import android.telephony.CellInfo
import android.telephony.CellInfoGsm
import android.telephony.CellInfoLte
import android.telephony.CellInfoNr
import android.telephony.CellInfoWcdma
import android.telephony.CellIdentityGsm
import android.telephony.CellIdentityLte
import android.telephony.CellIdentityNr
import android.telephony.CellIdentityWcdma
import android.telephony.CellSignalStrengthGsm
import android.telephony.CellSignalStrengthLte
import android.telephony.CellSignalStrengthNr
import android.telephony.CellSignalStrengthWcdma
import android.telephony.NetworkRegistrationInfo
import android.telephony.ServiceState
import android.telephony.TelephonyManager
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.ByteArrayOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone

/**
 * Rootless Android RF & 802.11 Information Element Telemetry Collector.
 *
 * Uses sanctioned Android SDK APIs (WifiManager + ScanResult.InformationElement + TelephonyManager
 * CellInfoNr/Lte/Wcdma/Gsm) without root, VPNs, or /dev/diag stubs. Gracefully degrades when
 * permissions are not granted or when invoked under unit-test JVM stubs (`context == null`).
 */
object RfSignalCollector {
    private val json = Json { prettyPrint = false; encodeDefaults = true }

    fun collectJson(context: Context?, triggerScan: Boolean = false, maxAps: Int = 100): JsonObject {
        val nowMs = System.currentTimeMillis()
        val nowSec = nowMs / 1000L
        val iso = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US).apply {
            timeZone = TimeZone.getTimeZone("UTC")
        }.format(Date(nowMs))
        val warnings = mutableListOf<String>()

        if (context == null) {
            return buildJsonObject {
                put("capturedAtSec", nowSec)
                put("capturedAtIso", iso)
                put("sdkInt", 0)
                put("contextAvailable", false)
                put("permissions", buildEmptyPermissions())
                put("wifi", buildEmptyWifi(false, "Context unavailable"))
                put("cellular", buildEmptyCellular("Context unavailable"))
                put("warnings", buildJsonArray { add(JsonPrimitive("Android Context is null; running in JVM stub mode.")) })
            }
        }

        val appCtx = context.applicationContext ?: context
        val perms = inspectPermissions(appCtx)
        val wifiObj = collectWifi(appCtx, triggerScan, maxAps, warnings)
        val cellObj = collectCellular(appCtx, warnings)

        return buildJsonObject {
            put("capturedAtSec", nowSec)
            put("capturedAtIso", iso)
            put("sdkInt", Build.VERSION.SDK_INT)
            put("deviceModel", "${Build.MANUFACTURER} ${Build.MODEL}")
            put("contextAvailable", true)
            put("permissions", perms)
            put("wifi", wifiObj)
            put("cellular", cellObj)
            put("warnings", buildJsonArray { warnings.forEach { add(JsonPrimitive(it)) } })
        }
    }

    fun collectJsonString(context: Context?, triggerScan: Boolean = false, maxAps: Int = 100): String =
        json.encodeToString(collectJson(context, triggerScan, maxAps))

    fun inspectPermissions(context: Context): JsonObject {
        fun granted(perm: String): Boolean =
            runCatching { context.checkSelfPermission(perm) == PackageManager.PERMISSION_GRANTED }.getOrDefault(false)

        val locEnabled = runCatching {
            val lm = context.getSystemService(Context.LOCATION_SERVICE) as? LocationManager
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) lm?.isLocationEnabled == true else true
        }.getOrDefault(false)

        val nearbyGranted = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            granted(Manifest.permission.NEARBY_WIFI_DEVICES)
        } else true

        return buildJsonObject {
            put("wifiState", granted(Manifest.permission.ACCESS_WIFI_STATE))
            put("changeWifiState", granted(Manifest.permission.CHANGE_WIFI_STATE))
            put("fineLocation", granted(Manifest.permission.ACCESS_FINE_LOCATION))
            put("coarseLocation", granted(Manifest.permission.ACCESS_COARSE_LOCATION))
            put("readPhoneState", granted(Manifest.permission.READ_PHONE_STATE))
            put("nearbyWifiDevices", nearbyGranted)
            put("locationEnabled", locEnabled)
        }
    }

    private fun buildEmptyPermissions(): JsonObject = buildJsonObject {
        put("wifiState", false)
        put("changeWifiState", false)
        put("fineLocation", false)
        put("coarseLocation", false)
        put("readPhoneState", false)
        put("nearbyWifiDevices", false)
        put("locationEnabled", false)
    }

    private fun buildEmptyWifi(enabled: Boolean, note: String): JsonObject = buildJsonObject {
        put("enabled", enabled)
        put("startScanTriggered", false)
        put("scanCount", 0)
        put("note", note)
        put("connection", JsonObject(emptyMap()))
        put("scanResults", JsonArray(emptyList()))
    }

    private fun buildEmptyCellular(note: String): JsonObject = buildJsonObject {
        put("operatorName", "")
        put("operatorMccMnc", "")
        put("simOperatorName", "")
        put("dataNetworkType", 0)
        put("dataNetworkTypeName", "UNKNOWN")
        put("cellCount", 0)
        put("note", note)
        put("cells", JsonArray(emptyList()))
    }

    @Suppress("DEPRECATION")
    @SuppressLint("MissingPermission")
    private fun collectWifi(
        context: Context,
        triggerScan: Boolean,
        maxAps: Int,
        warnings: MutableList<String>
    ): JsonObject {
        val wm = runCatching {
            context.getSystemService(Context.WIFI_SERVICE) as? WifiManager
        }.getOrNull() ?: run {
            warnings += "WifiManager service unavailable"
            return buildEmptyWifi(false, "WifiManager unavailable")
        }

        val wifiEnabled = runCatching { wm.isWifiEnabled }.getOrDefault(false)
        var scanTriggered = false
        if (triggerScan) {
            scanTriggered = runCatching { wm.startScan() }.onFailure {
                warnings += "WifiManager.startScan rejected: ${it.message ?: it.javaClass.simpleName}"
            }.getOrDefault(false)
        }

        val connJson = runCatching {
            val info = wm.connectionInfo
            if (info == null) JsonObject(emptyMap())
            else {
                val freq = info.frequency
                val ies = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    runCatching { extractInformationElements(info.informationElements) }.getOrDefault(emptyList())
                } else emptyList()
                buildJsonObject {
                    put("ssid", cleanSsid(info.ssid))
                    put("bssid", info.bssid ?: "")
                    put("rssiDbm", info.rssi)
                    put("frequencyMhz", freq)
                    put("channel", freqToChannel(freq))
                    put("linkSpeedMbps", info.linkSpeed)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                        put("txLinkSpeedMbps", info.txLinkSpeedMbps)
                        put("rxLinkSpeedMbps", info.rxLinkSpeedMbps)
                    }
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                        put("wifiStandard", wifiStandardName(info.wifiStandard))
                    }
                    put("ieCount", ies.size)
                    put("rawIeBytesHex", encodeRawTlvHex(ies))
                }
            }
        }.onFailure {
            warnings += "Wifi connection query blocked: ${it.message ?: it.javaClass.simpleName}"
        }.getOrDefault(JsonObject(emptyMap()))

        val elapsedUs = SystemClock.elapsedRealtimeNanos() / 1000L
        val rawScans = runCatching {
            wm.scanResults.orEmpty()
        }.onFailure {
            warnings += "Wifi scanResults blocked (grant NEARBY_WIFI_DEVICES + Location): ${it.message ?: it.javaClass.simpleName}"
        }.getOrDefault(emptyList())

        val sortedScans = rawScans.sortedByDescending { it.level }.take(maxAps.coerceIn(1, 200))
        val scanArr = buildJsonArray {
            for (sr in sortedScans) {
                val ssid = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    cleanSsid(runCatching { sr.wifiSsid?.toString() }.getOrNull() ?: sr.SSID)
                } else {
                    cleanSsid(sr.SSID)
                }
                val ies = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    runCatching { extractInformationElements(sr.informationElements) }.getOrDefault(emptyList())
                } else emptyList()
                val ageMs = if (sr.timestamp > 0 && elapsedUs >= sr.timestamp) {
                    ((elapsedUs - sr.timestamp) / 1000L).coerceAtLeast(0L)
                } else -1L

                add(buildJsonObject {
                    put("ssid", ssid)
                    put("bssid", sr.BSSID ?: "")
                    put("rssiDbm", sr.level)
                    put("frequencyMhz", sr.frequency)
                    put("channel", freqToChannel(sr.frequency))
                    put("centerFreq0Mhz", sr.centerFreq0)
                    put("centerFreq1Mhz", sr.centerFreq1)
                    put("channelWidthMhz", channelWidthMhz(sr.channelWidth))
                    put("wifiStandard", if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) wifiStandardName(sr.wifiStandard) else "legacy")
                    put("capabilities", sr.capabilities ?: "")
                    put("ageMs", ageMs)
                    put("ieCount", ies.size)
                    put("rawIeBytesHex", encodeRawTlvHex(ies))
                    put("ies", buildJsonArray {
                        for (ie in ies) {
                            add(buildJsonObject {
                                put("id", ie.id)
                                put("idExt", ie.idExt)
                                put("len", ie.payload.size)
                                put("hex", toHex(ie.payload))
                            })
                        }
                    })
                })
            }
        }

        return buildJsonObject {
            put("enabled", wifiEnabled)
            put("startScanTriggered", scanTriggered)
            put("scanCount", scanArr.size)
            put("connection", connJson)
            put("scanResults", scanArr)
        }
    }

    @SuppressLint("MissingPermission")
    private fun collectCellular(context: Context, warnings: MutableList<String>): JsonObject {
        val tm = runCatching {
            context.getSystemService(Context.TELEPHONY_SERVICE) as? TelephonyManager
        }.getOrNull() ?: run {
            warnings += "TelephonyManager unavailable"
            return buildEmptyCellular("TelephonyManager unavailable")
        }

        val opName = runCatching { tm.networkOperatorName.orEmpty() }.getOrDefault("")
        val opMccMnc = runCatching { tm.networkOperator.orEmpty() }.getOrDefault("")
        val simOpName = runCatching { tm.simOperatorName.orEmpty() }.getOrDefault("")
        val dataType = runCatching { tm.dataNetworkType }.onFailure {
            warnings += "Telephony dataNetworkType blocked (grant READ_PHONE_STATE): ${it.message ?: it.javaClass.simpleName}"
        }.getOrDefault(0)

        val cellList = runCatching {
            tm.allCellInfo.orEmpty()
        }.onFailure {
            warnings += "Telephony getAllCellInfo blocked (grant ACCESS_FINE_LOCATION): ${it.message ?: it.javaClass.simpleName}"
        }.getOrDefault(emptyList())

        val nowNanos = SystemClock.elapsedRealtimeNanos()
        val cellsArr = buildJsonArray {
            for (ci in cellList) {
                val ageMs = ((nowNanos - ci.timeStamp) / 1_000_000L).coerceAtLeast(0L)
                add(serializeCellInfo(ci, ageMs))
            }
        }

        val ssJson = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            runCatching {
                val ss: ServiceState? = tm.serviceState
                if (ss == null) JsonObject(emptyMap())
                else buildJsonObject {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                        put("duplexMode", ss.duplexMode)
                        put("channelNumber", ss.channelNumber)
                        put("cellBandwidthsKhz", buildJsonArray { ss.cellBandwidths.forEach { add(JsonPrimitive(it)) } })
                    }
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                        val regs = ss.networkRegistrationInfoList.orEmpty()
                        val nrHint = regs.firstNotNullOfOrNull { r ->
                            Regex("""nrState=([A-Z_]+)""").find(r.toString())?.groupValues?.getOrNull(1)
                        } ?: "NONE"
                        put("nrState", nrHint)
                        put("registrations", buildJsonArray {
                            for (r in regs) {
                                add(buildJsonObject {
                                    put("transport", r.transportType)
                                    put("domain", r.domain)
                                    put("tech", networkTypeName(r.accessNetworkTechnology))
                                    put("registered", r.isRegistered)
                                    put("plmn", r.registeredPlmn.orEmpty())
                                    put("roaming", r.isRoaming)
                                })
                            }
                        })
                    }
                }
            }.getOrDefault(JsonObject(emptyMap()))
        } else JsonObject(emptyMap())

        return buildJsonObject {
            put("operatorName", opName)
            put("operatorMccMnc", opMccMnc)
            put("simOperatorName", simOpName)
            put("dataNetworkType", dataType)
            put("dataNetworkTypeName", networkTypeName(dataType))
            put("serviceState", ssJson)
            put("cellCount", cellsArr.size)
            put("cells", cellsArr)
        }
    }

    private fun serializeCellInfo(ci: CellInfo, ageMs: Long): JsonObject {
        val connStatus = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            when (ci.cellConnectionStatus) {
                CellInfo.CONNECTION_PRIMARY_SERVING -> "PRIMARY_SERVING"
                CellInfo.CONNECTION_SECONDARY_SERVING -> "SECONDARY_SERVING"
                CellInfo.CONNECTION_NONE -> "NEIGHBOR"
                else -> "UNKNOWN"
            }
        } else if (ci.isRegistered) "PRIMARY_SERVING" else "NEIGHBOR"

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q && ci is CellInfoNr) {
            val id = ci.cellIdentity as? CellIdentityNr
            val sig = ci.cellSignalStrength as? CellSignalStrengthNr
            return buildJsonObject {
                put("rat", "NR")
                put("isRegistered", ci.isRegistered)
                put("connectionStatus", connStatus)
                put("ageMs", ageMs)
                put("mcc", id?.mccString.orEmpty())
                put("mnc", id?.mncString.orEmpty())
                put("nci", unavailLong(id?.nci))
                put("pci", unavailInt(id?.pci))
                put("tac", unavailInt(id?.tac))
                put("nrarfcn", unavailInt(id?.nrarfcn))
                put("bands", buildJsonArray {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && id != null) {
                        id.bands.forEach { add(JsonPrimitive(it)) }
                    }
                })
                put("dbm", unavailInt(sig?.dbm))
                put("asu", unavailInt(sig?.asuLevel))
                put("level", sig?.level ?: 0)
                put("ssRsrp", unavailInt(sig?.ssRsrp))
                put("ssRsrq", unavailInt(sig?.ssRsrq))
                put("ssSinr", unavailInt(sig?.ssSinr))
                put("csiRsrp", unavailInt(sig?.csiRsrp))
                put("csiRsrq", unavailInt(sig?.csiRsrq))
                put("csiSinr", unavailInt(sig?.csiSinr))
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                    put("timingAdvanceMicros", unavailInt(sig?.timingAdvanceMicros))
                }
            }
        }

        if (ci is CellInfoLte) {
            val id: CellIdentityLte = ci.cellIdentity
            val sig: CellSignalStrengthLte = ci.cellSignalStrength
            return buildJsonObject {
                put("rat", "LTE")
                put("isRegistered", ci.isRegistered)
                put("connectionStatus", connStatus)
                put("ageMs", ageMs)
                put("mcc", id.mccString.orEmpty())
                put("mnc", id.mncString.orEmpty())
                put("ci", unavailInt(id.ci))
                put("pci", unavailInt(id.pci))
                put("tac", unavailInt(id.tac))
                put("earfcn", unavailInt(id.earfcn))
                put("bandwidthKhz", unavailInt(id.bandwidth))
                put("bands", buildJsonArray {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                        id.bands.forEach { add(JsonPrimitive(it)) }
                    }
                })
                put("dbm", unavailInt(sig.dbm))
                put("asu", unavailInt(sig.asuLevel))
                put("level", sig.level)
                put("rsrp", unavailInt(sig.rsrp))
                put("rsrq", unavailInt(sig.rsrq))
                put("rssnr", unavailInt(sig.rssnr))
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    put("rssi", unavailInt(sig.rssi))
                }
                put("cqi", unavailInt(sig.cqi))
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    put("cqiTableIndex", unavailInt(sig.cqiTableIndex))
                }
                put("timingAdvance", unavailInt(sig.timingAdvance))
            }
        }

        if (ci is CellInfoWcdma) {
            val id: CellIdentityWcdma = ci.cellIdentity
            val sig: CellSignalStrengthWcdma = ci.cellSignalStrength
            return buildJsonObject {
                put("rat", "WCDMA")
                put("isRegistered", ci.isRegistered)
                put("connectionStatus", connStatus)
                put("ageMs", ageMs)
                put("mcc", id.mccString.orEmpty())
                put("mnc", id.mncString.orEmpty())
                put("cid", unavailInt(id.cid))
                put("lac", unavailInt(id.lac))
                put("psc", unavailInt(id.psc))
                put("uarfcn", unavailInt(id.uarfcn))
                put("dbm", unavailInt(sig.dbm))
                put("asu", unavailInt(sig.asuLevel))
                put("level", sig.level)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    put("ecNo", unavailInt(sig.ecNo))
                }
            }
        }

        if (ci is CellInfoGsm) {
            val id: CellIdentityGsm = ci.cellIdentity
            val sig: CellSignalStrengthGsm = ci.cellSignalStrength
            return buildJsonObject {
                put("rat", "GSM")
                put("isRegistered", ci.isRegistered)
                put("connectionStatus", connStatus)
                put("ageMs", ageMs)
                put("mcc", id.mccString.orEmpty())
                put("mnc", id.mncString.orEmpty())
                put("cid", unavailInt(id.cid))
                put("lac", unavailInt(id.lac))
                put("arfcn", unavailInt(id.arfcn))
                put("bsic", unavailInt(id.bsic))
                put("dbm", unavailInt(sig.dbm))
                put("asu", unavailInt(sig.asuLevel))
                put("level", sig.level)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    put("rssi", unavailInt(sig.rssi))
                }
                put("timingAdvance", unavailInt(sig.timingAdvance))
            }
        }

        return buildJsonObject {
            put("rat", ci.javaClass.simpleName)
            put("isRegistered", ci.isRegistered)
            put("connectionStatus", connStatus)
            put("ageMs", ageMs)
        }
    }

    private data class IeEntry(val id: Int, val idExt: Int, val payload: ByteArray)

    private fun extractInformationElements(list: List<ScanResult.InformationElement>?): List<IeEntry> {
        if (list == null || Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return emptyList()
        val out = ArrayList<IeEntry>(list.size)
        for (ie in list) {
            val buf = ie.bytes.asReadOnlyBuffer()
            val bytes = ByteArray(buf.remaining())
            buf.get(bytes)
            out += IeEntry(ie.id, ie.idExt, bytes)
        }
        return out
    }

    private fun encodeRawTlvHex(ies: List<IeEntry>): String {
        val baos = ByteArrayOutputStream()
        for (ie in ies) {
            val id = ie.id and 0xFF
            if (id == 255 && ie.idExt > 0) {
                val payloadLen = ie.payload.size.coerceAtMost(254)
                baos.write(255)
                baos.write(payloadLen + 1)
                baos.write(ie.idExt and 0xFF)
                baos.write(ie.payload, 0, payloadLen)
            } else {
                val payloadLen = ie.payload.size.coerceAtMost(255)
                baos.write(id)
                baos.write(payloadLen)
                baos.write(ie.payload, 0, payloadLen)
            }
        }
        return toHex(baos.toByteArray())
    }

    private fun toHex(bytes: ByteArray): String {
        if (bytes.isEmpty()) return ""
        val hexChars = "0123456789abcdef"
        val out = CharArray(bytes.size * 2)
        for (i in bytes.indices) {
            val v = bytes[i].toInt() and 0xFF
            out[i * 2] = hexChars[v ushr 4]
            out[i * 2 + 1] = hexChars[v and 0x0F]
        }
        return String(out)
    }

    private fun cleanSsid(raw: String?): String {
        if (raw.isNullOrBlank()) return ""
        return raw.trim().removeSurrounding("\"")
    }

    private fun unavailInt(v: Int?): Int? =
        if (v == null || v == CellInfo.UNAVAILABLE || v == Int.MAX_VALUE) null else v

    private fun unavailLong(v: Long?): Long? =
        if (v == null || v == CellInfo.UNAVAILABLE_LONG || v == Long.MAX_VALUE) null else v

    internal fun freqToChannel(freqMhz: Int): Int = when {
        freqMhz == 2484 -> 14
        freqMhz in 2412..2472 -> (freqMhz - 2407) / 5
        freqMhz in 5160..5885 -> (freqMhz - 5000) / 5
        freqMhz in 5955..7115 -> (freqMhz - 5950) / 5
        else -> 0
    }

    private fun channelWidthMhz(cw: Int): Int = when (cw) {
        ScanResult.CHANNEL_WIDTH_20MHZ -> 20
        ScanResult.CHANNEL_WIDTH_40MHZ -> 40
        ScanResult.CHANNEL_WIDTH_80MHZ -> 80
        ScanResult.CHANNEL_WIDTH_160MHZ -> 160
        ScanResult.CHANNEL_WIDTH_80MHZ_PLUS_MHZ -> 160
        ScanResult.CHANNEL_WIDTH_320MHZ -> 320
        else -> 0
    }

    private fun wifiStandardName(std: Int): String = when (std) {
        ScanResult.WIFI_STANDARD_11AC -> "802.11ac"
        ScanResult.WIFI_STANDARD_11AX -> "802.11ax"
        ScanResult.WIFI_STANDARD_11BE -> "802.11be"
        ScanResult.WIFI_STANDARD_11N -> "802.11n"
        ScanResult.WIFI_STANDARD_11AD -> "802.11ad"
        ScanResult.WIFI_STANDARD_LEGACY -> "802.11a/b/g"
        else -> "unknown($std)"
    }

    private fun networkTypeName(t: Int): String = when (t) {
        TelephonyManager.NETWORK_TYPE_NR -> "NR_5G"
        TelephonyManager.NETWORK_TYPE_LTE -> "LTE_4G"
        TelephonyManager.NETWORK_TYPE_HSPAP -> "HSPA+_3G"
        TelephonyManager.NETWORK_TYPE_HSPA -> "HSPA_3G"
        TelephonyManager.NETWORK_TYPE_HSDPA -> "HSDPA_3G"
        TelephonyManager.NETWORK_TYPE_UMTS -> "UMTS_3G"
        TelephonyManager.NETWORK_TYPE_EDGE -> "EDGE_2G"
        TelephonyManager.NETWORK_TYPE_GPRS -> "GPRS_2G"
        TelephonyManager.NETWORK_TYPE_GSM -> "GSM_2G"
        TelephonyManager.NETWORK_TYPE_IWLAN -> "IWLAN"
        else -> "TYPE_$t"
    }
}
