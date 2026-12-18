package com.antigravity.omni.core.devicecontrol

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.location.Location
import android.location.LocationManager
import android.media.AudioManager
import android.nfc.NfcAdapter
import android.os.BatteryManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.PowerManager
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.ConcurrentHashMap
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * Hardware Sensor, IMU, Environmental, Battery, Thermal & GNSS Telemetry Collector.
 *
 * Samples all physical & composite Android sensors via `SensorManager.TYPE_ALL` over a short
 * non-blocking window (default 250ms) and enriches with BatteryManager, PowerManager thermal
 * headroom, and last-known Location/GNSS fixes without requiring any extra permissions.
 */
object SensorTelemetryCollector {
    private val json = Json { prettyPrint = false; encodeDefaults = true }

    private data class SampledReading(
        val type: Int,
        val typeName: String,
        val name: String,
        val unit: String,
        val accuracy: Int,
        val values: FloatArray,
        val count: Int
    )

    fun collectJson(
        context: Context?,
        durationMs: Long = 250L,
        rateName: String = "game",
        typeFilter: Set<Int> = emptySet(),
        includeInventory: Boolean = true
    ): JsonObject {
        val nowMs = System.currentTimeMillis()
        val iso = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US).apply {
            timeZone = TimeZone.getTimeZone("UTC")
        }.format(Date(nowMs))

        if (context == null) {
            return buildJsonObject {
                put("capturedAtSec", nowMs / 1000L)
                put("capturedAtIso", iso)
                put("sdkInt", 0)
                put("contextAvailable", false)
                put("sensorCount", 0)
                put("readings", JsonObject(emptyMap()))
                put("inventory", JsonArray(emptyList()))
                put("battery", JsonObject(emptyMap()))
                put("thermal", JsonObject(emptyMap()))
                put("location", JsonObject(emptyMap()))
            }
        }

        val appCtx = context.applicationContext ?: context
        val sm = appCtx.getSystemService(Context.SENSOR_SERVICE) as? SensorManager
        val allSensors = sm?.getSensorList(Sensor.TYPE_ALL).orEmpty()

        val sampled = if (sm != null && allSensors.isNotEmpty()) {
            sampleSensors(sm, allSensors, durationMs.coerceIn(50L, 3000L), rateName, typeFilter)
        } else emptyMap()

        val readingsObj = buildJsonObject {
            for ((key, r) in sampled.entries.sortedBy { it.value.type }) {
                put(key, buildJsonObject {
                    put("type", r.type)
                    put("typeName", r.typeName)
                    put("name", r.name)
                    put("unit", r.unit)
                    put("accuracy", r.accuracy)
                    put("sampleCount", r.count)
                    put("values", buildJsonArray { r.values.forEach { add(JsonPrimitive(round4(it))) } })
                    if (r.values.size >= 3) {
                        val mag = sqrt(r.values[0] * r.values[0] + r.values[1] * r.values[1] + r.values[2] * r.values[2])
                        put("magnitude", round4(mag))
                    }
                    if (r.type == Sensor.TYPE_ROTATION_VECTOR && r.values.size >= 3) {
                        val orient = computeOrientationDegrees(r.values)
                        if (orient != null) {
                            put("azimuthDeg", orient.first)
                            put("pitchDeg", orient.second)
                            put("rollDeg", orient.third)
                        }
                    }
                })
            }
        }

        val inventoryArr = if (includeInventory) {
            buildJsonArray {
                for (s in allSensors) {
                    add(buildJsonObject {
                        put("type", s.type)
                        put("typeName", sensorShortName(s.type))
                        put("stringType", s.stringType.orEmpty())
                        put("name", s.name.orEmpty())
                        put("vendor", s.vendor.orEmpty())
                        put("maxRange", round4(s.maximumRange))
                        put("resolution", round4(s.resolution))
                        put("powerMa", round4(s.power))
                        put("minDelayUs", s.minDelay)
                        put("fifoMaxEvents", s.fifoMaxEventCount)
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                            put("wakeUp", s.isWakeUpSensor)
                        }
                    })
                }
            }
        } else JsonArray(emptyList())

        return buildJsonObject {
            put("capturedAtSec", nowMs / 1000L)
            put("capturedAtIso", iso)
            put("sdkInt", Build.VERSION.SDK_INT)
            put("deviceModel", "${Build.MANUFACTURER} ${Build.MODEL}")
            put("contextAvailable", true)
            put("sensorCount", allSensors.size)
            put("activeSampledCount", sampled.size)
            put("readings", readingsObj)
            put("inventory", inventoryArr)
            put("battery", collectBattery(appCtx))
            put("thermal", collectThermal(appCtx))
            put("location", collectLastKnownLocation(appCtx))
            put("deviceState", collectDeviceState(appCtx))
        }
    }

    fun actuateHardware(context: Context?, action: String, enable: Boolean = true, durationMs: Long = 180L): Pair<Boolean, String> {
        val ctx = context?.applicationContext ?: context ?: return false to "Context unavailable"
        return when (action.lowercase()) {
            "torch", "flashlight" -> runCatching {
                val cm = ctx.getSystemService(Context.CAMERA_SERVICE) as? CameraManager
                    ?: return@runCatching false to "CameraManager unavailable"
                val flashCam = cm.cameraIdList.firstOrNull { id ->
                    cm.getCameraCharacteristics(id).get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
                } ?: return@runCatching false to "No flash-capable camera found"
                cm.setTorchMode(flashCam, enable)
                true to "Torch on camera $flashCam set to ${if (enable) "ON" else "OFF"}"
            }.getOrElse { false to (it.message ?: it.javaClass.simpleName) }

            "vibrate", "haptic" -> runCatching {
                val ms = durationMs.coerceIn(20L, 3000L)
                val vib: Vibrator? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    (ctx.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager)?.defaultVibrator
                } else {
                    @Suppress("DEPRECATION")
                    ctx.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
                }
                if (vib == null || !vib.hasVibrator()) return@runCatching false to "Vibrator unavailable"
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    vib.vibrate(VibrationEffect.createOneShot(ms, VibrationEffect.DEFAULT_AMPLITUDE))
                } else {
                    @Suppress("DEPRECATION")
                    vib.vibrate(ms)
                }
                true to "Vibrated ${ms}ms"
            }.getOrElse { false to (it.message ?: it.javaClass.simpleName) }

            else -> false to "Unknown hardware action: $action (use torch | vibrate)"
        }
    }

    private fun collectDeviceState(ctx: Context): JsonObject = runCatching {
        val am = ctx.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
        val cm = ctx.getSystemService(Context.CAMERA_SERVICE) as? CameraManager
        val nfc = runCatching { NfcAdapter.getDefaultAdapter(ctx) }.getOrNull()
        val dm = ctx.resources.displayMetrics
        val flashIds = runCatching {
            cm?.cameraIdList?.filter { id ->
                cm.getCameraCharacteristics(id).get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
            }.orEmpty()
        }.getOrDefault(emptyList())
        buildJsonObject {
            put("displayWidthPx", dm.widthPixels)
            put("displayHeightPx", dm.heightPixels)
            put("densityDpi", dm.densityDpi)
            put("nfcSupported", nfc != null)
            put("nfcEnabled", nfc?.isEnabled == true)
            put("flashCameraIds", buildJsonArray { flashIds.forEach { add(JsonPrimitive(it)) } })
            if (am != null) {
                put("musicVolume", am.getStreamVolume(AudioManager.STREAM_MUSIC))
                put("musicMaxVolume", am.getStreamMaxVolume(AudioManager.STREAM_MUSIC))
                put("ringerMode", am.ringerMode)
            }
        }
    }.getOrDefault(JsonObject(emptyMap()))

    fun collectJsonString(
        context: Context?,
        durationMs: Long = 250L,
        rateName: String = "game",
        typeFilter: Set<Int> = emptySet(),
        includeInventory: Boolean = true
    ): String = json.encodeToString(collectJson(context, durationMs, rateName, typeFilter, includeInventory))

    private fun sampleSensors(
        sm: SensorManager,
        sensors: List<Sensor>,
        durationMs: Long,
        rateName: String,
        typeFilter: Set<Int>
    ): Map<String, SampledReading> {
        val delay = when (rateName.lowercase()) {
            "fastest" -> SensorManager.SENSOR_DELAY_FASTEST
            "ui" -> SensorManager.SENSOR_DELAY_UI
            "normal" -> SensorManager.SENSOR_DELAY_NORMAL
            else -> SensorManager.SENSOR_DELAY_GAME
        }
        val targets = sensors.filter { s ->
            val oneShot = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                s.reportingMode == Sensor.REPORTING_MODE_ONE_SHOT
            } else false
            !oneShot && (typeFilter.isEmpty() || s.type in typeFilter)
        }.distinctBy { it.type }

        if (targets.isEmpty()) return emptyMap()

        val map = ConcurrentHashMap<String, SampledReading>()
        val ht = HandlerThread("omni-sensor-probe").apply { start() }
        val handler = Handler(ht.looper)

        val listener = object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent) {
                val s = event.sensor
                val key = sensorShortName(s.type)
                val prev = map[key]
                map[key] = SampledReading(
                    type = s.type,
                    typeName = key,
                    name = s.name.orEmpty(),
                    unit = sensorUnit(s.type),
                    accuracy = event.accuracy,
                    values = event.values.copyOf(),
                    count = (prev?.count ?: 0) + 1
                )
            }

            override fun onAccuracyChanged(sensor: Sensor, accuracy: Int) {}
        }

        try {
            for (s in targets) {
                runCatching { sm.registerListener(listener, s, delay, handler) }
            }
            Thread.sleep(durationMs)
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        } finally {
            runCatching { sm.unregisterListener(listener) }
            runCatching { ht.quitSafely() }
        }
        return map
    }

    private fun computeOrientationDegrees(rotVec: FloatArray): Triple<Double, Double, Double>? = runCatching {
        val rm = FloatArray(9)
        val orient = FloatArray(3)
        SensorManager.getRotationMatrixFromVector(rm, rotVec)
        SensorManager.getOrientation(rm, orient)
        val az = round4(Math.toDegrees(orient[0].toDouble()).toFloat())
        val pitch = round4(Math.toDegrees(orient[1].toDouble()).toFloat())
        val roll = round4(Math.toDegrees(orient[2].toDouble()).toFloat())
        Triple(az, pitch, roll)
    }.getOrNull()

    private fun collectBattery(ctx: Context): JsonObject = runCatching {
        val intent = ctx.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val bm = ctx.getSystemService(Context.BATTERY_SERVICE) as? BatteryManager
        val level = intent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = intent?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        val pct = if (level >= 0 && scale > 0) (level * 100.0 / scale).roundToInt() else -1
        val tempTenths = intent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) ?: 0
        val voltageMv = intent?.getIntExtra(BatteryManager.EXTRA_VOLTAGE, 0) ?: 0
        val plugged = intent?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0
        val status = intent?.getIntExtra(BatteryManager.EXTRA_STATUS, 0) ?: 0
        val tech = intent?.getStringExtra(BatteryManager.EXTRA_TECHNOLOGY).orEmpty()

        buildJsonObject {
            put("levelPct", pct)
            put("voltageMv", voltageMv)
            put("temperatureC", tempTenths / 10.0)
            put("pluggedMask", plugged)
            put("statusCode", status)
            put("technology", tech)
            if (bm != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                put("currentNowUa", bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CURRENT_NOW))
                put("currentAvgUa", bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CURRENT_AVERAGE))
                put("chargeCounterUah", bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CHARGE_COUNTER))
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE && intent != null) {
                val cycles = intent.getIntExtra(BatteryManager.EXTRA_CYCLE_COUNT, -1)
                if (cycles >= 0) put("cycleCount", cycles)
            }
        }
    }.getOrDefault(JsonObject(emptyMap()))

    private fun collectThermal(ctx: Context): JsonObject = runCatching {
        val pm = ctx.getSystemService(Context.POWER_SERVICE) as? PowerManager ?: return@runCatching JsonObject(emptyMap())
        buildJsonObject {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val st = pm.currentThermalStatus
                put("statusCode", st)
                put("statusName", when (st) {
                    PowerManager.THERMAL_STATUS_NONE -> "NONE"
                    PowerManager.THERMAL_STATUS_LIGHT -> "LIGHT"
                    PowerManager.THERMAL_STATUS_MODERATE -> "MODERATE"
                    PowerManager.THERMAL_STATUS_SEVERE -> "SEVERE"
                    PowerManager.THERMAL_STATUS_CRITICAL -> "CRITICAL"
                    PowerManager.THERMAL_STATUS_EMERGENCY -> "EMERGENCY"
                    PowerManager.THERMAL_STATUS_SHUTDOWN -> "SHUTDOWN"
                    else -> "UNKNOWN($st)"
                })
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                val headroom = runCatching { pm.getThermalHeadroom(10) }.getOrNull()
                if (headroom != null && !headroom.isNaN()) {
                    put("headroom10s", round4(headroom))
                }
            }
        }
    }.getOrDefault(JsonObject(emptyMap()))

    @SuppressLint("MissingPermission")
    private fun collectLastKnownLocation(ctx: Context): JsonObject {
        val fine = ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
        val coarse = ctx.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
        if (!fine && !coarse) {
            return buildJsonObject { put("permissionGranted", false) }
        }
        return runCatching {
            val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as? LocationManager
                ?: return@runCatching buildJsonObject { put("permissionGranted", true); put("available", false) }
            val providers = lm.getProviders(true).ifEmpty { listOf("gps", "network", "passive") }
            var best: Location? = null
            for (p in providers) {
                val loc = runCatching { lm.getLastKnownLocation(p) }.getOrNull() ?: continue
                if (best == null || loc.time > best.time) best = loc
            }
            if (best == null) {
                buildJsonObject {
                    put("permissionGranted", true)
                    put("available", false)
                    put("enabledProviders", buildJsonArray { lm.getProviders(true).forEach { add(JsonPrimitive(it)) } })
                }
            } else {
                buildJsonObject {
                    put("permissionGranted", true)
                    put("available", true)
                    put("provider", best.provider.orEmpty())
                    put("latitude", best.latitude)
                    put("longitude", best.longitude)
                    put("altitudeM", best.altitude)
                    put("accuracyM", round4(best.accuracy))
                    put("speedMps", round4(best.speed))
                    put("bearingDeg", round4(best.bearing))
                    put("ageSec", ((System.currentTimeMillis() - best.time) / 1000L).coerceAtLeast(0L))
                }
            }
        }.getOrDefault(buildJsonObject { put("permissionGranted", true); put("available", false) })
    }

    private fun round4(v: Float): Double = ((v.toDouble() * 10000.0).roundToInt() / 10000.0)

    internal fun sensorShortName(type: Int): String = when (type) {
        Sensor.TYPE_ACCELEROMETER -> "accelerometer"
        Sensor.TYPE_MAGNETIC_FIELD -> "magnetometer"
        Sensor.TYPE_GYROSCOPE -> "gyroscope"
        Sensor.TYPE_LIGHT -> "light"
        Sensor.TYPE_PRESSURE -> "barometer"
        Sensor.TYPE_PROXIMITY -> "proximity"
        Sensor.TYPE_GRAVITY -> "gravity"
        Sensor.TYPE_LINEAR_ACCELERATION -> "linear_acceleration"
        Sensor.TYPE_ROTATION_VECTOR -> "rotation_vector"
        Sensor.TYPE_RELATIVE_HUMIDITY -> "humidity"
        Sensor.TYPE_AMBIENT_TEMPERATURE -> "ambient_temp"
        Sensor.TYPE_MAGNETIC_FIELD_UNCALIBRATED -> "magnetometer_uncal"
        Sensor.TYPE_GAME_ROTATION_VECTOR -> "game_rotation_vector"
        Sensor.TYPE_GYROSCOPE_UNCALIBRATED -> "gyroscope_uncal"
        Sensor.TYPE_STEP_COUNTER -> "step_counter"
        Sensor.TYPE_STEP_DETECTOR -> "step_detector"
        Sensor.TYPE_GEOMAGNETIC_ROTATION_VECTOR -> "geomag_rotation_vector"
        Sensor.TYPE_HEART_RATE -> "heart_rate"
        Sensor.TYPE_ACCELEROMETER_UNCALIBRATED -> "accelerometer_uncal"
        Sensor.TYPE_HINGE_ANGLE -> "hinge_angle"
        else -> "sensor_$type"
    }

    private fun sensorUnit(type: Int): String = when (type) {
        Sensor.TYPE_ACCELEROMETER, Sensor.TYPE_GRAVITY, Sensor.TYPE_LINEAR_ACCELERATION, Sensor.TYPE_ACCELEROMETER_UNCALIBRATED -> "m/s^2"
        Sensor.TYPE_GYROSCOPE, Sensor.TYPE_GYROSCOPE_UNCALIBRATED -> "rad/s"
        Sensor.TYPE_MAGNETIC_FIELD, Sensor.TYPE_MAGNETIC_FIELD_UNCALIBRATED -> "uT"
        Sensor.TYPE_LIGHT -> "lux"
        Sensor.TYPE_PRESSURE -> "hPa"
        Sensor.TYPE_PROXIMITY -> "cm"
        Sensor.TYPE_RELATIVE_HUMIDITY -> "%"
        Sensor.TYPE_AMBIENT_TEMPERATURE -> "degC"
        Sensor.TYPE_STEP_COUNTER -> "steps"
        Sensor.TYPE_ROTATION_VECTOR, Sensor.TYPE_GAME_ROTATION_VECTOR, Sensor.TYPE_GEOMAGNETIC_ROTATION_VECTOR -> "quat"
        Sensor.TYPE_HINGE_ANGLE -> "deg"
        else -> "si"
    }
}
