package kz.pintel.check

import android.app.Activity
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.os.StatFs
import android.view.Gravity
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.TextView
import org.json.JSONObject
import java.io.File

/**
 * Один экран: страница теста с кассы во весь экран.
 *
 * Адрес страницы приходит из кассы по кабелю (`am start … --es url …`). Без адреса показываем
 * подсказку: приложение само ничего не проверяет, оно лишь окно для той же страницы, что и QR.
 * Разрешения на камеру и микрофон выданы при установке (`adb install -g`), поэтому запрос
 * страницы подтверждаем сразу — клиенту нажимать нечего.
 */
class MainActivity : Activity() {
    private var web: WebView? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val url = intent?.getStringExtra("url")
        if (url.isNullOrBlank() || !(url.startsWith("https://") || url.startsWith("http://localhost"))) {
            val hint = TextView(this)
            hint.setText(R.string.open_from_kiosk)
            hint.textSize = 20f
            hint.gravity = Gravity.CENTER
            hint.setPadding(48, 48, 48, 48)
            setContentView(hint)
            return
        }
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

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        // тест идёт — случайное «назад» его не прерывает; снимет приложение касса
    }

    override fun onDestroy() {
        web?.destroy()
        super.onDestroy()
    }
}

/** Что телефон говорит о себе сам — страница дописывает это к результату теста (`PintelNative.info()`). */
class Native {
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

    /** Samsung: номер One UI (SEM_PLATFORM_INT, 90000 = 9.0); у других марок поля нет. */
    private fun oneUi(): Int? = try {
        Build.VERSION::class.java.getField("SEM_PLATFORM_INT").getInt(null)
    } catch (_: Throwable) {
        null
    }
}
