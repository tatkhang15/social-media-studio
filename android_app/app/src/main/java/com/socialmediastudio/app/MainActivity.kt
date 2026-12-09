package com.socialmediastudio.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import org.json.JSONObject

class MainActivity : AppCompatActivity() {

    private lateinit var rootContainer: FrameLayout
    private lateinit var webView: WebView
    private var pendingSharedUrl: String? = null
    private var pendingPairedUrl: String? = null
    private var pageLoaded = false

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        // Ensure clean status bar & navigation bar icon contrast on dark background by default
        WindowCompat.getInsetsController(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }

        requestRuntimePermissions()

        rootContainer = FrameLayout(this).apply {
            setBackgroundColor(0xFF0D1017.toInt())
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        webView = WebView(this).apply {
            setBackgroundColor(0xFF0D1017.toInt())
            layoutParams = FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                mediaPlaybackRequiresUserGesture = false
                cacheMode = WebSettings.LOAD_NO_CACHE
                allowFileAccess = true
                mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
            }
            addJavascriptInterface(AndroidBridge(), "AndroidBridge")
            webChromeClient = WebChromeClient()
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                    val u = request?.url?.toString() ?: return false
                    return !u.startsWith("http://127.0.0.1:")
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    super.onPageFinished(view, url)
                    pageLoaded = true
                    flushSharedUrl()
                }
            }
        }

        rootContainer.addView(webView)
        setContentView(rootContainer)

        // Respect Android 15 (SDK 35) edge-to-edge system bars, notch/cutout, and keyboard insets
        // so the top header & bottom 3-tab bar are NEVER covered by system bars!
        ViewCompat.setOnApplyWindowInsetsListener(rootContainer) { view, windowInsets ->
            val sysBars = windowInsets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            val ime = windowInsets.getInsets(WindowInsetsCompat.Type.ime())
            val bottomPad = maxOf(sysBars.bottom, ime.bottom)
            view.setPadding(sysBars.left, sysBars.top, sysBars.right, bottomPad)
            WindowInsetsCompat.CONSUMED
        }
        ViewCompat.requestApplyInsets(rootContainer)

        extractSharedUrl(intent)

        val port = StudioApp.instance.serverPort
        webView.loadUrl("http://127.0.0.1:$port/")

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                webView.evaluateJavascript("window.handleAndroidBack ? window.handleAndroidBack() : false") { res ->
                    if (res != "true") {
                        isEnabled = false
                        onBackPressedDispatcher.onBackPressed()
                        isEnabled = true
                    }
                }
            }
        })
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        extractSharedUrl(intent)
        flushSharedUrl()
    }

    private fun extractSharedUrl(intent: Intent?) {
        if (intent?.action == Intent.ACTION_SEND && intent.type == "text/plain") {
            val text = intent.getStringExtra(Intent.EXTRA_TEXT) ?: return
            val match = Regex("""https?://\S+""").find(text)?.value
            if (!match.isNullOrBlank()) {
                pendingSharedUrl = match
            }
        } else if (intent?.action == Intent.ACTION_VIEW && intent.data?.scheme == "smsstudio" && intent.data?.host == "pair") {
            val otaUrl = intent.data?.getQueryParameter("url")?.trim()
            val channelUrl = intent.data?.getQueryParameter("channel")?.trim()
            val lanUrl = intent.data?.getQueryParameter("lan")?.trim()
            if (!otaUrl.isNullOrBlank() || !channelUrl.isNullOrBlank()) {
                try {
                    StudioApp.instance.engine.savePcPairing(otaUrl, channelUrl, lanUrl)
                    pendingPairedUrl = channelUrl?.ifBlank { otaUrl } ?: otaUrl
                } catch (_: Exception) {
                }
            }
        }
    }

    private fun flushSharedUrl() {
        if (!pageLoaded) return
        val paired = pendingPairedUrl
        if (paired != null) {
            pendingPairedUrl = null
            val escPaired = JSONObject.quote(paired)
            webView.post {
                webView.evaluateJavascript("window.onPcPaired && window.onPcPaired($escPaired);", null)
            }
        }
        val url = pendingSharedUrl ?: return
        pendingSharedUrl = null
        val escaped = JSONObject.quote(url)
        webView.post {
            webView.evaluateJavascript("window.onSharedUrl && window.onSharedUrl($escaped);", null)
        }
    }

    private fun requestRuntimePermissions() {
        val perms = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                perms.add(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
        if (Build.VERSION.SDK_INT <= Build.VERSION_CODES.P) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
                perms.add(Manifest.permission.WRITE_EXTERNAL_STORAGE)
            }
        }
        if (perms.isNotEmpty()) {
            ActivityCompat.requestPermissions(this, perms.toTypedArray(), 101)
        }
    }

    inner class AndroidBridge {
        @JavascriptInterface
        fun readClipboard(): String {
            return try {
                val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                val clip = cm.primaryClip
                if (clip != null && clip.itemCount > 0) {
                    clip.getItemAt(0).coerceToText(this@MainActivity)?.toString() ?: ""
                } else ""
            } catch (_: Exception) {
                ""
            }
        }

        @JavascriptInterface
        fun setSystemBarTheme(bgHex: String, isLight: Boolean) {
            runOnUiThread {
                try {
                    val col = Color.parseColor(bgHex)
                    rootContainer.setBackgroundColor(col)
                    webView.setBackgroundColor(col)
                    @Suppress("DEPRECATION")
                    window.statusBarColor = col
                    @Suppress("DEPRECATION")
                    window.navigationBarColor = col
                    WindowCompat.getInsetsController(window, window.decorView).apply {
                        isAppearanceLightStatusBars = isLight
                        isAppearanceLightNavigationBars = isLight
                    }
                } catch (_: Exception) {
                }
            }
        }
    }
}
