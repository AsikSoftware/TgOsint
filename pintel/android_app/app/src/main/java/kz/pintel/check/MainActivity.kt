package kz.pintel.check

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.provider.MediaStore
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.StatFs
import android.util.Log
import android.view.Gravity
import android.view.KeyEvent
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONObject
import java.io.File

/**
 * Один экран. Сначала телефон проверяет себя сам (`Autotests`, около минуты, экран
 * «не трогайте»), потом — страница теста с кассы во весь экран.
 *
 * Адрес страницы приходит из кассы по кабелю (`am start … --es url …`). Без адреса показываем
 * подсказку. Разрешения выданы при установке (`adb install -g`), поэтому запрос страницы на
 * камеру и микрофон подтверждаем сразу — клиенту нажимать нечего. Нажатия кнопок громкости
 * ловим здесь и пересылаем странице (`PintelKeys.press`): сама страница их не видит.
 *
 * Касса может открыть новый адрес («Другой код») — автотесты заново не гоняем, пока
 * прошлый прогон свежий (singleTask + onNewIntent).
 *
 * Запасной путь: если автотесты не отработали, страница идёт старыми семью шагами, и шаг
 * «камера» открывает штатную камеру через `<input capture>`. Встроенный браузер сам этого не
 * умеет (11.12.2026 на пробе обе камеры «не снимают»), поэтому камеру запускаем мы
 * (`onShowFileChooser` → ACTION_IMAGE_CAPTURE → `ShotProvider`).
 */
class MainActivity : Activity() {
    private var web: WebView? = null
    private var progress: TextView? = null
    private var shotCallback: ValueCallback<Array<Uri>>? = null
    private var shotUri: Uri? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val url = urlFrom(intent)
        if (url == null) { showHint(); return }
        start(url)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        val url = urlFrom(intent) ?: return
        start(url)
    }

    private fun urlFrom(intent: Intent?): String? {
        val url = intent?.getStringExtra("url")
        if (url.isNullOrBlank() || !(url.startsWith("https://") || url.startsWith("http://localhost"))) return null
        return url
    }

    private fun showHint() {
        val hint = TextView(this)
        hint.setText(R.string.open_from_kiosk)
        hint.textSize = 20f
        hint.gravity = Gravity.CENTER
        hint.setPadding(48, 48, 48, 48)
        setContentView(hint)
    }

    private fun start(url: String) {
        val fresh = autotestsJson.isNotEmpty() && System.currentTimeMillis() - autotestsAt < FRESH_MS
        if (fresh) { openPage(url); return }
        showProgress()
        Thread {
            val at = Autotests(this) { line -> runOnUiThread { progress?.append("\n" + line) } }
            val json = try {
                at.run().toString()
            } catch (e: Throwable) {
                JSONObject().put("results", JSONObject(at.results as Map<*, *>))
                    .put("notes", JSONObject(at.notes as Map<*, *>).put("error", e.javaClass.simpleName)).toString()
            }
            autotestsJson = json
            autotestsAt = System.currentTimeMillis()
            Log.i(TAG, "autotests $json")                    // касса может прочитать и через adb logcat
            runOnUiThread { openPage(url) }
        }.start()
    }

    private fun showProgress() {
        val box = LinearLayout(this)
        box.orientation = LinearLayout.VERTICAL
        box.setPadding(48, 96, 48, 48)
        val title = TextView(this)
        title.setText(R.string.selftest_title)
        title.textSize = 26f
        box.addView(title)
        val sub = TextView(this)
        sub.setText(R.string.selftest_hint)
        sub.textSize = 17f
        sub.setPadding(0, 16, 0, 32)
        box.addView(sub)
        val log = TextView(this)
        log.textSize = 16f
        log.text = ""
        progress = log
        box.addView(log)
        val scroll = ScrollView(this)
        scroll.addView(box)
        setContentView(scroll)
    }

    private fun openPage(url: String) {
        progress = null
        val existing = web
        if (existing != null) { existing.loadUrl(url); return }
        val w = WebView(this)
        web = w
        with(w.settings) {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            allowFileAccess = false
            cacheMode = WebSettings.LOAD_NO_CACHE
        }
        w.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(request: PermissionRequest) {
                request.grant(request.resources)
            }

            override fun onShowFileChooser(webView: WebView?, filePathCallback: ValueCallback<Array<Uri>>?,
                                           fileChooserParams: FileChooserParams?): Boolean {
                if (filePathCallback == null) return false
                return openCamera(filePathCallback)
            }
        }
        w.webViewClient = WebViewClient()
        w.addJavascriptInterface(Native(), "PintelNative")
        setContentView(w)
        w.loadUrl(url)
    }

    /** Штатная камера пишет снимок в наш кэш; результат вернём странице в onActivityResult. */
    private fun openCamera(callback: ValueCallback<Array<Uri>>): Boolean {
        shotCallback?.onReceiveValue(null)
        shotCallback = null
        val uri = ShotProvider.fresh(this)
        val i = Intent(MediaStore.ACTION_IMAGE_CAPTURE)
        i.putExtra(MediaStore.EXTRA_OUTPUT, uri)
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
        if (cameraFacing == "user") {
            // просьба открыть фронтальную: Samsung и Google её понимают, остальные — как получится
            i.putExtra("android.intent.extras.CAMERA_FACING", 1)
            i.putExtra("android.intent.extras.LENS_FACING_FRONT", 1)
            i.putExtra("android.intent.extra.USE_FRONT_CAMERA", true)
        }
        return try {
            startActivityForResult(i, REQ_SHOT)
            shotCallback = callback
            shotUri = uri
            true
        } catch (e: ActivityNotFoundException) {
            Log.w(TAG, "camera app not found: $e")
            false
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != REQ_SHOT) return
        val cb = shotCallback ?: return
        shotCallback = null
        val uri = shotUri
        val ok = resultCode == RESULT_OK && uri != null && ShotProvider.size(this, uri) > 0
        cb.onReceiveValue(if (ok && uri != null) arrayOf(uri) else null)
    }

    /** Кнопки громкости — страница их не видит, пересылаем ей; громкость при этом не меняем. */
    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val code = event.keyCode
        if (code == KeyEvent.KEYCODE_VOLUME_UP || code == KeyEvent.KEYCODE_VOLUME_DOWN) {
            if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) {
                val k = if (code == KeyEvent.KEYCODE_VOLUME_UP) "up" else "down"
                web?.evaluateJavascript("window.PintelKeys&&PintelKeys.press('$k')", null)
            }
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        // тест идёт — случайное «назад» его не прерывает; снимет приложение касса
    }

    override fun onDestroy() {
        web?.destroy()
        ShotProvider.clear(this)
        super.onDestroy()
    }

    companion object {
        const val TAG = "PintelCheck"
        const val FRESH_MS = 10 * 60 * 1000L
        const val REQ_SHOT = 41
        @Volatile var autotestsJson: String = ""
        @Volatile var autotestsAt: Long = 0L
        /** Какой камерой снимать на шаге «камера» страницы: "environment" (сзади) или "user" (спереди). */
        @Volatile var cameraFacing: String = "environment"
    }
}

/** Что телефон говорит о себе сам — страница дописывает это к результату теста. */
class Native {
    /** Модель, версия, накопитель, признаки root (`PintelNative.info()`). */
    @JavascriptInterface
    fun info(): String {
        val o = JSONObject()
        o.put("manufacturer", Build.MANUFACTURER)
        o.put("model", Build.MODEL)
        o.put("device", Build.DEVICE)
        o.put("product", Build.PRODUCT)
        o.put("release", Build.VERSION.RELEASE)
        o.put("sdk", Build.VERSION.SDK_INT)
        o.put("security_patch", Build.VERSION.SECURITY_PATCH)
        o.put("display", Build.DISPLAY)
        o.put("bootloader", Build.BOOTLOADER)
        o.put("tags", Build.TAGS)
        try {
            val st = StatFs(Environment.getDataDirectory().path)
            o.put("storage_total", st.totalBytes)
            o.put("storage_free", st.availableBytes)
        } catch (_: Exception) {
        }
        val su = listOf(
            "/system/bin/su", "/system/xbin/su", "/sbin/su", "/su/bin/su",
            "/data/local/xbin/su", "/data/local/bin/su", "/system/sd/xbin/su"
        )
        o.put("su", su.any { File(it).exists() })
        o.put("test_keys", Build.TAGS?.contains("test-keys") == true)
        oneUi()?.let { o.put("oneui", it) }
        return o.toString()
    }

    /** Что телефон проверил сам (`PintelNative.autotests()`): {"results": {ключ: ok|fail|skip}, "notes": {...}}. */
    @JavascriptInterface
    fun autotests(): String = MainActivity.autotestsJson

    /** Страница перед шагом «камера» говорит, какой камерой снимать (`PintelNative.camera("user"|"environment")`). */
    @JavascriptInterface
    fun camera(facing: String?) {
        MainActivity.cameraFacing = if (facing == "user") "user" else "environment"
    }

    /** Samsung: номер One UI (SEM_PLATFORM_INT, 90000 = 9.0); у других марок поля нет. */
    private fun oneUi(): Int? = try {
        Build.VERSION::class.java.getField("SEM_PLATFORM_INT").getInt(null)
    } catch (_: Throwable) {
        null
    }
}
