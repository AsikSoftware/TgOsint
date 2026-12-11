package kz.pintel.check

import android.app.Activity
import android.content.Intent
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
 */
class MainActivity : Activity() {
    private var web: WebView? = null
    private var progress: TextView? = null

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
        }
        w.webViewClient = WebViewClient()
        w.addJavascriptInterface(Native(), "PintelNative")
        setContentView(w)
        w.loadUrl(url)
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
        super.onDestroy()
    }

    companion object {
        const val TAG = "PintelCheck"
        const val FRESH_MS = 10 * 60 * 1000L
        @Volatile var autotestsJson: String = ""
        @Volatile var autotestsAt: Long = 0L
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

    /** Samsung: номер One UI (SEM_PLATFORM_INT, 90000 = 9.0); у других марок поля нет. */
    private fun oneUi(): Int? = try {
        Build.VERSION::class.java.getField("SEM_PLATFORM_INT").getInt(null)
    } catch (_: Throwable) {
        null
    }
}
