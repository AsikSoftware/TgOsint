package kz.pintel.check

import android.Manifest
import android.bluetooth.BluetoothManager
import android.content.Context
import android.content.IntentFilter
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.ImageFormat
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.biometrics.BiometricManager
import android.hardware.camera2.CameraAccessException
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.CaptureResult
import android.hardware.camera2.TotalCaptureResult
import android.location.GnssStatus
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.Image
import android.media.ImageReader
import android.media.MediaRecorder
import android.net.wifi.WifiManager
import android.nfc.NfcAdapter
import android.os.BatteryManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.telephony.TelephonyManager
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Телефон проверяет себя сам — без клиента, около минуты.
 *
 * Ключи и три ответа те же, что в кассе (`pintel_core/phonetest.py`, АВТОТЕСТЫ): «ok» —
 * проверил и работает, «fail» — проверил и НЕ работает, «skip» — проверить не смог. Чего не
 * смог — честно «skip» с пояснением, а не «fail»: GPS без неба и слот без SIM — не дефект.
 *
 * Как проверяется то, что не видно снаружи:
 *  • вибромотор — включаем и смотрим на акселерометр: дрожь против покоя;
 *  • динамики и микрофоны — играем тон 1 кГц через громкий и разговорный динамик и слушаем
 *    нижним (MIC) и верхним (CAMCORDER) микрофоном: мощность тона против тишины до него;
 *  • камеры — открываем каждую, кадр не чёрный; задняя: автофокус навёлся и кадр посветлел
 *    от вспышки;
 *  • датчики — есть и показывают разумное (сила тяжести ~9.8, поле Земли, давление);
 *  • модули — есть и включены; GPS — спутники за 8 секунд;
 *  • зарядка — на нашем кабеле телефон видит питание; отпечаток и лицо — датчики есть;
 *    SIM — слот читает карту.
 *
 * Пороги (дрожь, мощность тона, яркость) подобраны по Galaxy S23 Ultra; на другой модели
 * сомнительный случай даёт «skip», а не «ok».
 */
class Autotests(private val ctx: Context, private val say: (String) -> Unit) {
    val results = LinkedHashMap<String, String>()
    val notes = LinkedHashMap<String, String>()

    fun run(): JSONObject {
        val t0 = System.currentTimeMillis()
        step(listOf("accelerometer", "gyroscope", "magnetometer", "barometer", "light", "proximity")) { sensors() }
        step(listOf("vibration")) { vibration() }
        step(listOf("speaker_loud", "speaker_ear", "mic_bottom", "mic_top")) { audio() }
        step(listOf("camera_back", "camera_front", "camera_extra", "autofocus", "flash")) { cameras() }
        step(listOf("wifi", "bluetooth", "nfc", "gps")) { radios() }
        step(listOf("charging")) { charging() }
        step(listOf("fingerprint", "face")) { biometrics() }
        step(listOf("sim")) { sim() }
        val o = JSONObject()
        o.put("results", JSONObject(results as Map<*, *>))
        o.put("notes", JSONObject(notes as Map<*, *>))
        o.put("seconds", (System.currentTimeMillis() - t0) / 1000)
        return o
    }

    private fun step(keys: List<String>, body: () -> Unit) {
        try {
            body()
        } catch (e: Throwable) {
            for (k in keys) if (!results.containsKey(k)) put(k, SKIP, "сбой проверки: " + e.javaClass.simpleName)
        }
    }

    private fun put(key: String, verdict: String, note: String? = null) {
        results[key] = verdict
        if (!note.isNullOrBlank()) notes[key] = note
        val mark = when (verdict) { OK -> "✓"; FAIL -> "✗"; else -> "—" }
        say("$mark ${NAMES[key] ?: key}" + (if (note.isNullOrBlank()) "" else " · $note"))
    }

    // ---------- датчики ----------

    private class Probe(val key: String, val type: Int, val mustHave: Boolean,
                        val judge: (FloatArray) -> Pair<String, String>)

    private fun sensors() {
        val sm = ctx.getSystemService(Context.SENSOR_SERVICE) as SensorManager
        val probes = listOf(
            Probe("accelerometer", Sensor.TYPE_ACCELEROMETER, true) { v ->
                val g = mag(v)
                if (g in 7f..13f) OK to "сила тяжести %.1f м/с²".format(g)
                else FAIL to "показывает %.1f м/с² вместо ~9.8".format(g)
            },
            Probe("gyroscope", Sensor.TYPE_GYROSCOPE, false) { v ->
                if (v.all { it.isFinite() }) OK to "отдаёт показания" else FAIL to "показания не числа"
            },
            Probe("magnetometer", Sensor.TYPE_MAGNETIC_FIELD, false) { v ->
                val b = mag(v)
                if (b in 5f..300f) OK to "поле %.0f мкТл".format(b) else FAIL to "поле %.0f мкТл — вне разумного".format(b)
            },
            Probe("barometer", Sensor.TYPE_PRESSURE, false) { v ->
                if (v[0] in 300f..1100f) OK to "давление %.0f гПа".format(v[0]) else FAIL to "давление %.0f гПа — вне разумного".format(v[0])
            },
            Probe("light", Sensor.TYPE_LIGHT, false) { v ->
                if (v[0] >= 0f && v[0].isFinite()) OK to "%.0f лк".format(v[0]) else FAIL to "показания не числа"
            },
            Probe("proximity", Sensor.TYPE_PROXIMITY, false) { v ->
                if (v[0].isFinite()) OK to "отдаёт показания (%.0f)".format(v[0]) else FAIL to "показания не числа"
            },
        )
        for (p in probes) {
            val sensor = sm.getDefaultSensor(p.type)
            if (sensor == null) {
                put(p.key, if (p.mustHave) FAIL else SKIP, "телефон говорит, что датчика нет")
                continue
            }
            val last = sample(sm, sensor, 1500L, 3)
            if (last == null) put(p.key, FAIL, "датчик есть, но молчит")
            else { val (v, note) = p.judge(last); put(p.key, v, note) }
        }
    }

    /** Ждёт `minEvents` событий (но не дольше `ms`) и отдаёт последние значения. */
    private fun sample(sm: SensorManager, sensor: Sensor, ms: Long, minEvents: Int): FloatArray? {
        val thread = HandlerThread("sensor-" + sensor.type).apply { start() }
        val handler = Handler(thread.looper)
        val latch = CountDownLatch(minEvents)
        var last: FloatArray? = null
        val listener = object : SensorEventListener {
            override fun onSensorChanged(e: SensorEvent) { last = e.values.clone(); latch.countDown() }
            override fun onAccuracyChanged(s: Sensor?, a: Int) {}
        }
        try {
            sm.registerListener(listener, sensor, SensorManager.SENSOR_DELAY_FASTEST, handler)
            latch.await(ms, TimeUnit.MILLISECONDS)
        } finally {
            sm.unregisterListener(listener)
            thread.quitSafely()
        }
        return last
    }

    private fun mag(v: FloatArray): Float =
        sqrt(v.getOrElse(0) { 0f } * v.getOrElse(0) { 0f } + v.getOrElse(1) { 0f } * v.getOrElse(1) { 0f }
             + v.getOrElse(2) { 0f } * v.getOrElse(2) { 0f })

    // ---------- вибромотор ----------

    private fun vibration() {
        val vib: Vibrator = if (Build.VERSION.SDK_INT >= 31)
            (ctx.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as VibratorManager).defaultVibrator
        else legacyVibrator()
        if (!vib.hasVibrator()) { put("vibration", FAIL, "телефон говорит, что вибромотора нет"); return }
        val sm = ctx.getSystemService(Context.SENSOR_SERVICE) as SensorManager
        val acc = sm.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        if (acc == null) { put("vibration", SKIP, "без акселерометра дрожь не измерить"); return }
        val quiet = jitter(sm, acc, 700L)
        val amp = if (vib.hasAmplitudeControl()) 255 else VibrationEffect.DEFAULT_AMPLITUDE
        vib.vibrate(VibrationEffect.createOneShot(1600L, amp))
        Thread.sleep(250L)
        val shaking = jitter(sm, acc, 900L)
        vib.cancel()
        val note = "дрожь %.2f против покоя %.2f".format(shaking, quiet)
        when {
            shaking >= 0.12f && shaking >= 2.5f * quiet -> put("vibration", OK, note)
            quiet > 0.6f -> put("vibration", SKIP, "телефон держали в руках, покоя не было: $note")
            else -> put("vibration", FAIL, note)
        }
    }

    @Suppress("DEPRECATION")
    private fun legacyVibrator(): Vibrator = ctx.getSystemService(Context.VIBRATOR_SERVICE) as Vibrator

    /** Разброс модуля ускорения за `ms` (среднеквадратичное отклонение), м/с². */
    private fun jitter(sm: SensorManager, acc: Sensor, ms: Long): Float {
        val thread = HandlerThread("jitter").apply { start() }
        val handler = Handler(thread.looper)
        val values = ArrayList<Float>(600)
        val listener = object : SensorEventListener {
            override fun onSensorChanged(e: SensorEvent) { synchronized(values) { values.add(mag(e.values)) } }
            override fun onAccuracyChanged(s: Sensor?, a: Int) {}
        }
        try {
            sm.registerListener(listener, acc, SensorManager.SENSOR_DELAY_FASTEST, handler)
            Thread.sleep(ms)
        } finally {
            sm.unregisterListener(listener)
            thread.quitSafely()
        }
        val xs = synchronized(values) { values.toFloatArray() }
        if (xs.size < 5) return 0f
        val mean = xs.sum() / xs.size
        var s = 0.0
        for (x in xs) s += (x - mean).toDouble() * (x - mean)
        return sqrt(s / xs.size).toFloat()
    }

    // ---------- звук: динамики ↔ микрофоны ----------

    private class Hear(val heard: Boolean, val ratio: Float)

    private fun audio() {
        if (ctx.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            for (k in listOf("speaker_loud", "speaker_ear", "mic_bottom", "mic_top")) put(k, SKIP, "нет разрешения на микрофон")
            return
        }
        val am = ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val savedMusic = am.getStreamVolume(AudioManager.STREAM_MUSIC)
        val savedCall = am.getStreamVolume(AudioManager.STREAM_VOICE_CALL)
        val savedMode = am.mode
        val savedSpeaker = speakerOn(am)
        try {
            am.setStreamVolume(AudioManager.STREAM_MUSIC, am.getStreamMaxVolume(AudioManager.STREAM_MUSIC), 0)
            am.setStreamVolume(AudioManager.STREAM_VOICE_CALL, am.getStreamMaxVolume(AudioManager.STREAM_VOICE_CALL), 0)
            val loudBottom = hear(am, MediaRecorder.AudioSource.MIC, false)
            val loudTop = hear(am, MediaRecorder.AudioSource.CAMCORDER, false)
            val earTop = hear(am, MediaRecorder.AudioSource.CAMCORDER, true)
            val earBottom = hear(am, MediaRecorder.AudioSource.MIC, true)
            val all = listOf(loudBottom, loudTop, earTop, earBottom)
            if (all.all { it == null }) {
                for (k in listOf("speaker_loud", "speaker_ear", "mic_bottom", "mic_top")) put(k, SKIP, "запись с микрофона не началась")
                return
            }
            fun h(x: Hear?) = x?.heard == true
            fun r(x: Hear?) = if (x == null) "—" else "%.0f×".format(x.ratio)
            val anyLoud = h(loudBottom) || h(loudTop)
            val anyEar = h(earTop) || h(earBottom)
            put("speaker_loud", if (anyLoud) OK else FAIL,
                "тон 1 кГц: нижний микрофон ${r(loudBottom)}, верхний ${r(loudTop)} от тишины")
            put("speaker_ear", if (anyEar) OK else FAIL,
                "тон 1 кГц: верхний микрофон ${r(earTop)}, нижний ${r(earBottom)} от тишины")
            val micB = h(loudBottom) || h(earBottom)
            val micT = h(loudTop) || h(earTop)
            put("mic_bottom", if (micB) OK else if (anyLoud || anyEar) FAIL else SKIP,
                if (micB) "слышит динамики" else if (anyLoud || anyEar) "другой микрофон слышит, этот — нет"
                else "ни один микрофон не услышал ни один динамик — кто молчит, не разобрать")
            put("mic_top", if (micT) OK else if (anyLoud || anyEar) FAIL else SKIP,
                if (micT) "слышит динамики" else if (anyLoud || anyEar) "другой микрофон слышит, этот — нет"
                else "ни один микрофон не услышал ни один динамик — кто молчит, не разобрать")
        } finally {
            try {
                am.setStreamVolume(AudioManager.STREAM_MUSIC, savedMusic, 0)
                am.setStreamVolume(AudioManager.STREAM_VOICE_CALL, savedCall, 0)
                if (Build.VERSION.SDK_INT >= 31) am.clearCommunicationDevice()
                setSpeaker(am, savedSpeaker)
                am.mode = savedMode
            } catch (_: Throwable) {
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun speakerOn(am: AudioManager): Boolean = am.isSpeakerphoneOn

    @Suppress("DEPRECATION")
    private fun setSpeaker(am: AudioManager, on: Boolean) { am.isSpeakerphoneOn = on }

    /**
     * Пишем 1.4 с с микрофона `source`; через 0.35 с играем тон 1 кГц 0.7 с через громкий
     * динамик или разговорный (`ear`). Ответ: мощность тона во время звука против мощности
     * на той же частоте в тишине до него. null — запись не удалась.
     */
    private fun hear(am: AudioManager, source: Int, ear: Boolean): Hear? {
        val rate = 16000
        val minBuf = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        if (minBuf <= 0) return null
        val total = (rate * 1.4).toInt()
        val pcm = ShortArray(total)
        val rec = try {
            AudioRecord(source, rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf * 2, 8192))
        } catch (_: Throwable) { return null }
        if (rec.state != AudioRecord.STATE_INITIALIZED) { rec.release(); return null }
        var got = 0
        val reader = Thread {
            try {
                rec.startRecording()
                while (got < total) {
                    val n = rec.read(pcm, got, total - got)
                    if (n <= 0) break
                    got += n
                }
            } catch (_: Throwable) {
            } finally {
                try { rec.stop() } catch (_: Throwable) {}
                rec.release()
            }
        }
        reader.start()
        Thread.sleep(350L)
        try { tone(am, 1000.0, 700, ear) } catch (_: Throwable) {}
        reader.join(2500L)
        if (got < rate) return null
        val quiet = goertzel(pcm, 0, (rate * 0.30).toInt(), rate, 1000.0)
        val loud = goertzel(pcm, (rate * 0.45).toInt(), (rate * 1.00).toInt(), rate, 1000.0)
        val ratio = ((loud + 1.0) / (quiet + 1.0)).toFloat()
        val heard = ratio >= (if (ear) 4f else 8f) && loud > 2e5
        return Hear(heard, ratio)
    }

    /** Мощность частоты `f` на отрезке [from, to) — алгоритм Гёрцеля, нормирован на длину. */
    private fun goertzel(pcm: ShortArray, from: Int, to: Int, rate: Int, f: Double): Double {
        val n = to - from
        if (n <= 0) return 0.0
        val coeff = 2.0 * cos(2.0 * PI * f / rate)
        var s1 = 0.0; var s2 = 0.0
        for (i in from until to) {
            val s0 = pcm[i].toDouble() + coeff * s1 - s2
            s2 = s1; s1 = s0
        }
        val power = s1 * s1 + s2 * s2 - coeff * s1 * s2
        return power / n
    }

    /** Тон `hz` длиной `ms` через громкий динамик, либо через разговорный (`ear`). */
    private fun tone(am: AudioManager, hz: Double, ms: Int, ear: Boolean) {
        val rate = 44100
        val n = rate * ms / 1000
        val data = ShortArray(n)
        for (i in 0 until n) {
            val env = minOf(1.0, i / (rate * 0.02), (n - i) / (rate * 0.02))
            data[i] = (sin(2.0 * PI * hz * i / rate) * env * 26000).toInt().toShort()
        }
        if (ear) {
            am.mode = AudioManager.MODE_IN_COMMUNICATION
            setSpeaker(am, false)
            if (Build.VERSION.SDK_INT >= 31) {
                val piece = am.availableCommunicationDevices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_EARPIECE }
                if (piece != null) am.setCommunicationDevice(piece)
            }
        } else {
            am.mode = AudioManager.MODE_NORMAL
            if (Build.VERSION.SDK_INT >= 31) am.clearCommunicationDevice()
            setSpeaker(am, false)
        }
        val attrs = AudioAttributes.Builder()
            .setUsage(if (ear) AudioAttributes.USAGE_VOICE_COMMUNICATION else AudioAttributes.USAGE_MEDIA)
            .setContentType(if (ear) AudioAttributes.CONTENT_TYPE_SPEECH else AudioAttributes.CONTENT_TYPE_MUSIC)
            .build()
        val fmt = AudioFormat.Builder().setSampleRate(rate)
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build()
        val track = AudioTrack.Builder().setAudioAttributes(attrs).setAudioFormat(fmt)
            .setBufferSizeInBytes(n * 2).setTransferMode(AudioTrack.MODE_STATIC).build()
        try {
            track.write(data, 0, n)
            track.play()
            Thread.sleep(ms.toLong() + 80L)
        } finally {
            try { track.stop() } catch (_: Throwable) {}
            track.release()
        }
    }

    // ---------- камеры ----------

    private class Shot(val brightOff: Double?, val brightOn: Double?, val af: Boolean?, val error: String?)

    private fun cameras() {
        if (ctx.checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            for (k in listOf("camera_back", "camera_front", "camera_extra", "autofocus", "flash")) put(k, SKIP, "нет разрешения на камеру")
            return
        }
        val cm = ctx.getSystemService(Context.CAMERA_SERVICE) as CameraManager
        val ids = try { cm.cameraIdList.toList() } catch (_: Throwable) { emptyList() }
        fun facing(id: String): Int? = try { cm.getCameraCharacteristics(id).get(CameraCharacteristics.LENS_FACING) } catch (_: Throwable) { null }
        val back = ids.filter { facing(it) == CameraCharacteristics.LENS_FACING_BACK }
        val front = ids.filter { facing(it) == CameraCharacteristics.LENS_FACING_FRONT }

        if (back.isEmpty()) {
            put("camera_back", FAIL, "задней камеры телефон не показывает")
            put("autofocus", SKIP, "задней камеры нет"); put("flash", SKIP, "задней камеры нет")
        } else {
            val id = back[0]
            val ch = cm.getCameraCharacteristics(id)
            val hasFlash = ch.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
            val minFocus = ch.get(CameraCharacteristics.LENS_INFO_MINIMUM_FOCUS_DISTANCE) ?: 0f
            val s = shoot(cm, id, torch = hasFlash, af = minFocus > 0f)
            val bright = listOfNotNull(s.brightOff, s.brightOn).maxOrNull()
            val err = s.error
            if (err != null) put("camera_back", if (err.startsWith("занята")) SKIP else FAIL, err)
            else if (bright == null) put("camera_back", FAIL, "кадров не пришло")
            else if (bright > 10.0) put("camera_back", OK, "кадр %.0f из 255".format(bright))
            else put("camera_back", FAIL, "кадр чёрный (%.0f из 255)".format(bright))
            when {
                s.error != null -> put("autofocus", SKIP, "камера не открылась")
                minFocus <= 0f -> put("autofocus", SKIP, "фокус у камеры фиксированный")
                s.af == true -> put("autofocus", OK, "навёлся")
                s.af == false -> put("autofocus", SKIP, "не навёлся — объектив вплотную к столу?")
                else -> put("autofocus", SKIP, "не ответил за отведённое время")
            }
            val off = s.brightOff
            val on = s.brightOn
            if (!hasFlash) put("flash", SKIP, "вспышки у камеры нет")
            else if (s.error != null || off == null || on == null) put("flash", SKIP, "кадры со вспышкой не пришли")
            else if (on - off >= 12.0 || on >= off * 1.4 + 5.0) put("flash", OK, "кадр посветлел с %.0f до %.0f".format(off, on))
            else put("flash", SKIP, "кадр не посветлел (%.0f → %.0f): камера смотрела на яркое?".format(off, on))
        }
        if (front.isEmpty()) put("camera_front", FAIL, "фронтальной камеры телефон не показывает")
        else {
            val s = shoot(cm, front[0], torch = false, af = false)
            val err = s.error
            val b = s.brightOff
            if (err != null) put("camera_front", if (err.startsWith("занята")) SKIP else FAIL, err)
            else if (b == null) put("camera_front", FAIL, "кадров не пришло")
            else if (b > 10.0) put("camera_front", OK, "кадр %.0f из 255".format(b))
            else put("camera_front", FAIL, "кадр чёрный (%.0f из 255)".format(b))
        }
        // остальные задние: сверхширокая, зум — те, что телефон показывает отдельными камерами
        val extra = LinkedHashSet<String>()
        back.drop(1).forEach { extra.add(it) }
        if (back.isNotEmpty() && Build.VERSION.SDK_INT >= 28) {
            try { cm.getCameraCharacteristics(back[0]).physicalCameraIds.forEach { if (it != back[0]) extra.add(it) } } catch (_: Throwable) {}
        }
        if (extra.isEmpty()) put("camera_extra", SKIP, "других камер телефон отдельно не показывает")
        else {
            val dark = ArrayList<String>(); val fine = ArrayList<String>(); val broken = ArrayList<String>()
            for (id in extra) {
                val s = shoot(cm, id, torch = false, af = false)
                when {
                    s.error != null -> broken.add(id)
                    (s.brightOff ?: 0.0) > 10.0 -> fine.add(id)
                    else -> dark.add(id)
                }
            }
            when {
                dark.isNotEmpty() -> put("camera_extra", FAIL, "чёрный кадр у камеры " + dark.joinToString(", "))
                fine.isEmpty() -> put("camera_extra", SKIP, "не открылись: " + broken.joinToString(", "))
                else -> put("camera_extra", OK, "${fine.size} шт., кадры не чёрные" + (if (broken.isEmpty()) "" else "; не открылись: " + broken.joinToString(", ")))
            }
        }
    }

    /** Открыть камеру, снять кадры без вспышки (и со вспышкой-фонарём, если `torch`). */
    @Suppress("DEPRECATION")
    private fun shoot(cm: CameraManager, id: String, torch: Boolean, af: Boolean): Shot {
        val thread = HandlerThread("cam-$id").apply { start() }
        val handler = Handler(thread.looper)
        var device: CameraDevice? = null
        var session: CameraCaptureSession? = null
        var reader: ImageReader? = null
        var error: String? = null
        val bright = java.util.concurrent.atomic.AtomicReference<Double>(-1.0)
        val afState = java.util.concurrent.atomic.AtomicReference<Int?>(null)
        try {
            val ch = cm.getCameraCharacteristics(id)
            val map = ch.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
            val sizes = map?.getOutputSizes(ImageFormat.YUV_420_888)?.toList() ?: emptyList()
            val size = sizes.filter { it.width in 320..1280 }.minByOrNull { it.width * it.height }
                ?: sizes.minByOrNull { it.width * it.height }
                ?: return Shot(null, null, null, "камера не отдаёт кадры")
            val r = ImageReader.newInstance(size.width, size.height, ImageFormat.YUV_420_888, 2)
            reader = r
            r.setOnImageAvailableListener({ rd ->
                val img = rd.acquireLatestImage() ?: return@setOnImageAvailableListener
                try { bright.set(meanY(img)) } finally { img.close() }
            }, handler)

            val opened = CountDownLatch(1)
            cm.openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(d: CameraDevice) { device = d; opened.countDown() }
                override fun onDisconnected(d: CameraDevice) { error = error ?: "занята или отключилась"; d.close(); opened.countDown() }
                override fun onError(d: CameraDevice, code: Int) {
                    error = if (code == CameraDevice.StateCallback.ERROR_CAMERA_IN_USE
                                || code == CameraDevice.StateCallback.ERROR_MAX_CAMERAS_IN_USE) "занята другим приложением ($code)"
                            else "камера не открылась (код $code)"
                    d.close(); opened.countDown()
                }
            }, handler)
            if (!opened.await(4, TimeUnit.SECONDS)) return Shot(null, null, null, "камера не открылась за 4 с")
            val dev = device ?: return Shot(null, null, null, error ?: "камера не открылась")

            val ready = CountDownLatch(1)
            dev.createCaptureSession(listOf(r.surface), object : CameraCaptureSession.StateCallback() {
                override fun onConfigured(s: CameraCaptureSession) { session = s; ready.countDown() }
                override fun onConfigureFailed(s: CameraCaptureSession) { error = "сессия камеры не настроилась"; ready.countDown() }
            }, handler)
            if (!ready.await(4, TimeUnit.SECONDS)) return Shot(null, null, null, "камера не ответила за 4 с")
            val ses = session ?: return Shot(null, null, null, error ?: "сессия камеры не настроилась")

            fun request(torchOn: Boolean): CaptureRequest {
                val b = dev.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW)
                b.addTarget(r.surface)
                b.set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_AUTO)
                if (af) b.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
                b.set(CaptureRequest.FLASH_MODE, if (torchOn) CaptureRequest.FLASH_MODE_TORCH else CaptureRequest.FLASH_MODE_OFF)
                return b.build()
            }
            val watcher = object : CameraCaptureSession.CaptureCallback() {
                override fun onCaptureCompleted(s: CameraCaptureSession, rq: CaptureRequest, res: TotalCaptureResult) {
                    res.get(CaptureResult.CONTROL_AF_STATE)?.let { afState.set(it) }
                }
            }
            ses.setRepeatingRequest(request(false), watcher, handler)
            Thread.sleep(1400L)
            val b0 = bright.get()
            val off: Double? = if (b0 >= 0) b0 else null
            val afOk: Boolean? = when (afState.get()) {
                CaptureResult.CONTROL_AF_STATE_FOCUSED_LOCKED, CaptureResult.CONTROL_AF_STATE_PASSIVE_FOCUSED -> true
                CaptureResult.CONTROL_AF_STATE_NOT_FOCUSED_LOCKED, CaptureResult.CONTROL_AF_STATE_PASSIVE_UNFOCUSED -> false
                else -> null
            }
            var on: Double? = null
            if (torch) {
                bright.set(-1.0)
                ses.setRepeatingRequest(request(true), watcher, handler)
                Thread.sleep(1100L)
                val b1 = bright.get()
                on = if (b1 >= 0) b1 else null
            }
            try { ses.stopRepeating() } catch (_: Throwable) {}
            return Shot(off, on, afOk, null)
        } catch (e: CameraAccessException) {
            return Shot(null, null, null, if (e.reason == CameraAccessException.CAMERA_IN_USE) "занята другим приложением" else "камера недоступна (${e.reason})")
        } catch (e: SecurityException) {
            return Shot(null, null, null, "нет разрешения на камеру")
        } catch (e: Throwable) {
            return Shot(null, null, null, "сбой камеры: " + e.javaClass.simpleName)
        } finally {
            try { session?.close() } catch (_: Throwable) {}
            try { device?.close() } catch (_: Throwable) {}
            try { reader?.close() } catch (_: Throwable) {}
            thread.quitSafely()
        }
    }

    /** Средняя яркость кадра по плоскости Y (0..255), с прореживанием. */
    private fun meanY(img: Image): Double {
        val plane = img.planes[0]
        val buf = plane.buffer
        val rowStride = plane.rowStride
        val pixStride = plane.pixelStride
        var sum = 0L; var count = 0L
        var y = 0
        while (y < img.height) {
            var x = 0
            while (x < img.width) {
                val idx = y * rowStride + x * pixStride
                if (idx < buf.limit()) { sum += (buf.get(idx).toInt() and 0xFF); count++ }
                x += 8
            }
            y += 8
        }
        return if (count == 0L) 0.0 else sum.toDouble() / count
    }

    // ---------- модули ----------

    private fun radios() {
        val pm = ctx.packageManager
        val locationOn = try { (ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager).isLocationEnabled } catch (_: Throwable) { false }
        val fine = ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED

        // Wi-Fi
        if (!pm.hasSystemFeature(PackageManager.FEATURE_WIFI)) put("wifi", SKIP, "в модели нет Wi-Fi")
        else {
            val wm = ctx.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
            when {
                wm == null -> put("wifi", FAIL, "служба Wi-Fi не отвечает")
                !wm.isWifiEnabled -> put("wifi", SKIP, "выключен — не проверить")
                else -> {
                    val seen = if (fine && locationOn) scanCount(wm) else -1
                    put("wifi", OK, if (seen > 0) "включён, видит сетей: $seen" else if (seen == 0) "включён, сетей рядом не видит" else "включён (сети не считали: геолокация выключена)")
                }
            }
        }
        // Bluetooth
        val bt = try { (ctx.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager)?.adapter } catch (_: Throwable) { null }
        when {
            bt == null -> put("bluetooth", FAIL, "модуля Bluetooth телефон не видит")
            bt.isEnabled -> put("bluetooth", OK, "включён")
            else -> put("bluetooth", SKIP, "выключен — не проверить")
        }
        // NFC
        val nfc = try { NfcAdapter.getDefaultAdapter(ctx) } catch (_: Throwable) { null }
        if (nfc == null) put("nfc", SKIP, "модуля нет или он не отвечает")
        else put("nfc", OK, if (nfc.isEnabled) "включён" else "есть, выключен")
        // GPS
        when {
            !pm.hasSystemFeature(PackageManager.FEATURE_LOCATION_GPS) -> put("gps", SKIP, "в модели нет GPS")
            !fine -> put("gps", SKIP, "нет разрешения на геолокацию")
            !locationOn -> put("gps", SKIP, "геолокация выключена — не проверить")
            else -> {
                val n = satellites(8000L)
                if (n > 0) put("gps", OK, "видит спутников: $n") else put("gps", SKIP, "спутников не видно — в помещении не проверить")
            }
        }
    }

    @Suppress("DEPRECATION", "MissingPermission")
    private fun scanCount(wm: WifiManager): Int = try { wm.scanResults.size } catch (_: Throwable) { -1 }

    /** Сколько спутников видит приёмник за `ms` (наибольшее число). */
    @Suppress("DEPRECATION", "MissingPermission")
    private fun satellites(ms: Long): Int {
        val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        val thread = HandlerThread("gnss").apply { start() }
        val handler = Handler(thread.looper)
        var best = 0
        val done = CountDownLatch(1)
        val cb = object : GnssStatus.Callback() {
            override fun onSatelliteStatusChanged(status: GnssStatus) {
                if (status.satelliteCount > best) best = status.satelliteCount
                if (best > 0) done.countDown()
            }
        }
        val listener = object : LocationListener {
            override fun onLocationChanged(location: Location) {}
            override fun onStatusChanged(provider: String?, status: Int, extras: android.os.Bundle?) {}
            override fun onProviderEnabled(provider: String) {}
            override fun onProviderDisabled(provider: String) {}
        }
        try {
            if (Build.VERSION.SDK_INT >= 30) lm.registerGnssStatusCallback(ctx.mainExecutor, cb)
            else lm.registerGnssStatusCallback(cb, handler)
            lm.requestLocationUpdates(LocationManager.GPS_PROVIDER, 0L, 0f, listener, thread.looper)
            done.await(ms, TimeUnit.MILLISECONDS)
        } catch (_: Throwable) {
        } finally {
            try { lm.removeUpdates(listener) } catch (_: Throwable) {}
            try { lm.unregisterGnssStatusCallback(cb) } catch (_: Throwable) {}
            thread.quitSafely()
        }
        return best
    }

    // ---------- зарядка, биометрия, SIM ----------

    private fun charging() {
        val i: Intent? = ctx.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        if (i == null) { put("charging", SKIP, "телефон не отдал состояние батареи"); return }
        val plugged = i.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0)
        val level = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
        val status = i.getIntExtra(BatteryManager.EXTRA_STATUS, 0)
        val how = when (plugged) {
            BatteryManager.BATTERY_PLUGGED_USB -> "USB"
            BatteryManager.BATTERY_PLUGGED_AC -> "сеть"
            BatteryManager.BATTERY_PLUGGED_WIRELESS -> "беспроводная"
            else -> ""
        }
        val state = when (status) {
            BatteryManager.BATTERY_STATUS_CHARGING -> "заряжается"
            BatteryManager.BATTERY_STATUS_FULL -> "заряжена"
            BatteryManager.BATTERY_STATUS_NOT_CHARGING -> "питание есть, не заряжается (защита батареи?)"
            else -> "питание есть"
        }
        if (plugged != 0) put("charging", OK, "$how, $state, $level%")
        else put("charging", FAIL, "на кабеле, а питания телефон не видит ($level%)")
    }

    private fun biometrics() {
        val pm = ctx.packageManager
        if (!pm.hasSystemFeature(PackageManager.FEATURE_FINGERPRINT)) put("fingerprint", SKIP, "в модели нет сканера")
        else {
            val bm = ctx.getSystemService(BiometricManager::class.java)
            val code = try {
                if (bm == null) -1
                else if (Build.VERSION.SDK_INT >= 30) bm.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG)
                else legacyCanAuthenticate(bm)
            } catch (_: Throwable) { -1 }
            when (code) {
                BiometricManager.BIOMETRIC_SUCCESS -> put("fingerprint", OK, "датчик отвечает, отпечаток записан")
                BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED -> put("fingerprint", OK, "датчик отвечает, отпечатков не записано")
                BiometricManager.BIOMETRIC_ERROR_HW_UNAVAILABLE -> put("fingerprint", FAIL, "датчик есть, но не отвечает")
                BiometricManager.BIOMETRIC_ERROR_NO_HARDWARE -> put("fingerprint", SKIP, "телефон говорит, что датчика нет")
                else -> put("fingerprint", SKIP, "служба биометрии ответила кодом $code")
            }
        }
        if (pm.hasSystemFeature(PackageManager.FEATURE_FACE)) put("face", OK, "есть")
        else put("face", SKIP, "в модели нет разблокировки лицом")
    }

    @Suppress("DEPRECATION")
    private fun legacyCanAuthenticate(bm: BiometricManager): Int = bm.canAuthenticate()

    private fun sim() {
        val tm = ctx.getSystemService(Context.TELEPHONY_SERVICE) as? TelephonyManager
        if (tm == null) { put("sim", SKIP, "служба телефонии не отвечает"); return }
        val op = try { tm.simOperatorName ?: "" } catch (_: Throwable) { "" }
        when (tm.simState) {
            TelephonyManager.SIM_STATE_READY -> put("sim", OK, if (op.isBlank()) "карта читается" else "карта читается: $op")
            TelephonyManager.SIM_STATE_ABSENT -> put("sim", SKIP, "SIM не вставлена — слот не проверить")
            TelephonyManager.SIM_STATE_PIN_REQUIRED, TelephonyManager.SIM_STATE_PUK_REQUIRED -> put("sim", OK, "карта читается, заперта PIN")
            TelephonyManager.SIM_STATE_NETWORK_LOCKED -> put("sim", OK, "карта читается, телефон привязан к оператору")
            TelephonyManager.SIM_STATE_CARD_IO_ERROR, TelephonyManager.SIM_STATE_CARD_RESTRICTED -> put("sim", FAIL, "карта вставлена, а слот её не читает")
            else -> put("sim", SKIP, "карта ещё не прочиталась")
        }
    }

    companion object {
        const val OK = "ok"
        const val FAIL = "fail"
        const val SKIP = "skip"
        val NAMES = mapOf(
            "vibration" to "Вибромотор", "speaker_loud" to "Громкий динамик", "speaker_ear" to "Разговорный динамик",
            "mic_bottom" to "Микрофон нижний", "mic_top" to "Микрофон верхний", "camera_back" to "Камера сзади",
            "camera_front" to "Камера спереди", "camera_extra" to "Другие камеры", "autofocus" to "Автофокус",
            "flash" to "Вспышка", "accelerometer" to "Акселерометр", "gyroscope" to "Гироскоп",
            "magnetometer" to "Компас", "barometer" to "Барометр", "light" to "Датчик света",
            "proximity" to "Датчик приближения", "wifi" to "Wi-Fi", "bluetooth" to "Bluetooth", "nfc" to "NFC",
            "gps" to "GPS", "charging" to "Зарядка по проводу", "fingerprint" to "Сканер отпечатка",
            "face" to "Разблокировка лицом", "sim" to "SIM-карта", "buttons" to "Кнопки громкости",
        )
    }
}
