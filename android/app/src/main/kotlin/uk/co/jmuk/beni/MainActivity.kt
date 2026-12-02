package uk.co.jmuk.beni

import android.Manifest
import android.annotation.SuppressLint
import android.app.ActivityManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.google.android.material.button.MaterialButton
import org.json.JSONObject
import uk.co.jmuk.beni.pocket.PocketPrep
import uk.co.jmuk.beni.pocket.PocketService
import uk.co.jmuk.beni.pocket.PocketStore

/**
 * The native shell: a full-screen WebView onto the Beni gateway PWA, a load progress bar, a friendly error screen
 * when the gateway can't be reached, and persisted login cookies so a signed-in session (Authelia "remember me")
 * survives app restarts. The URL comes from [Settings].
 *
 * No floating button over the web app (it covered the tab bar and Drive's controls): the native settings open
 * from the web app's own Settings ("Phone app", through [NativeBridge]), from the error screen, and from the
 * launcher icon's long-press shortcuts (res/xml/shortcuts.xml).
 *
 * Away mode: the same web app served by the gateway running on this phone ([PocketService], over Beni's own
 * hotspot). The WebView then shows http://127.0.0.1:8770 with that run's access token as a cookie; while it
 * starts, a native status screen says what's happening. At home the app quietly keeps Beni's pairing and the
 * brain's Claude key synced ([refreshPairing]) so away mode is ready when it's needed.
 */
class MainActivity : ComponentActivity() {

    private lateinit var web: WebView
    private lateinit var loadbar: ProgressBar
    private lateinit var errorView: View
    private lateinit var settings: Settings
    private lateinit var statusView: View
    private var loadedUrl: String = ""
    @Volatile private var currentUrl: String = ""
    private var hadError = false
    private var onPocket = false

    private val pocketStatus = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            onPocketState(intent.getStringExtra(PocketService.EXTRA_STATE) ?: return,
                intent.getStringExtra(PocketService.EXTRA_DETAIL).orEmpty())
        }
    }

    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    /** Push-to-talk in the web app (getUserMedia) waiting for the Android microphone permission. */
    private var pendingMic: PermissionRequest? = null
    private val askMic = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        pendingMic?.let { if (ok) it.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) else it.deny() }
        pendingMic = null
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        settings = Settings(this)
        setContentView(R.layout.activity_main)
        preferSixtyHz()

        web = findViewById(R.id.web)
        loadbar = findViewById(R.id.loadbar)
        errorView = findViewById(R.id.errorView)
        statusView = findViewById(R.id.statusView)
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false // let the live video/earcons start on their own
            useWideViewPort = true
            loadWithOverviewMode = true
            builtInZoomControls = false
            textZoom = 100
        }
        CookieManager.getInstance().apply {
            setAcceptCookie(true)
            setAcceptThirdPartyCookies(web, true)
        }
        web.webChromeClient = object : WebChromeClient() {
            private var customView: View? = null
            private var customCb: CustomViewCallback? = null

            // The web app's push-to-talk: the microphone, for Beni's own pages only.
            override fun onPermissionRequest(request: PermissionRequest) {
                runOnUiThread {
                    if (!trusted(request.origin.toString()) || PermissionRequest.RESOURCE_AUDIO_CAPTURE !in request.resources) {
                        request.deny()
                    } else if (ContextCompat.checkSelfPermission(this@MainActivity, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                        request.grant(arrayOf(PermissionRequest.RESOURCE_AUDIO_CAPTURE))
                    } else {
                        pendingMic?.deny()
                        pendingMic = request
                        askMic.launch(Manifest.permission.RECORD_AUDIO)
                    }
                }
            }

            override fun onProgressChanged(view: WebView, p: Int) {
                loadbar.progress = p
                loadbar.visibility = if (p in 1..99) View.VISIBLE else View.GONE
            }

            // HTML5 fullscreen (the live-view full-screen button) routes through here in a WebView.
            override fun onShowCustomView(view: View, callback: CustomViewCallback) {
                if (customView != null) { callback.onCustomViewHidden(); return }
                customView = view
                customCb = callback
                (window.decorView as FrameLayout).addView(view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
                immersive(true)
            }

            override fun onHideCustomView() {
                val v = customView ?: return
                (window.decorView as FrameLayout).removeView(v)
                customView = null
                customCb?.onCustomViewHidden(); customCb = null
                immersive(false)
            }
        }
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean = false
            override fun onPageStarted(view: WebView, url: String, favicon: android.graphics.Bitmap?) {
                hadError = false
                currentUrl = url
            }
            override fun onPageFinished(view: WebView, url: String) {
                if (!hadError) errorView.visibility = View.GONE
            }
            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (request.isForMainFrame) showError()
            }
            override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, errorResponse: WebResourceResponse) {
                if (request.isForMainFrame && errorResponse.statusCode >= 500) showError()
            }
        }

        findViewById<MaterialButton>(R.id.retry).setOnClickListener { errorView.visibility = View.GONE; load() }
        findViewById<MaterialButton>(R.id.openSettings).setOnClickListener { startActivity(Intent(this, SettingsActivity::class.java)) }
        findViewById<MaterialButton>(R.id.awayStart).setOnClickListener { startPocket("live") }
        findViewById<MaterialButton>(R.id.demoStart).setOnClickListener { startPocket("sim") }
        findViewById<MaterialButton>(R.id.statusCancel).setOnClickListener { PocketService.stop(this) }
        ContextCompat.registerReceiver(this, pocketStatus, IntentFilter(PocketService.ACTION_STATUS),
            ContextCompat.RECEIVER_NOT_EXPORTED)
        web.addJavascriptInterface(NativeBridge(), "BeniNative")

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web.canGoBack()) web.goBack() else finish()
            }
        })

        if (savedInstanceState == null) load()
        handleShortcut(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleShortcut(intent)
    }

    /** The launcher's long-press shortcuts land here (an exported activity), then open the native screen. */
    private fun handleShortcut(intent: Intent?) {
        when (intent?.action) {
            ACTION_SETTINGS -> startActivity(Intent(this, SettingsActivity::class.java))
            ACTION_ONBOARD -> startActivity(Intent(this, OnboardingActivity::class.java))
            ACTION_AWAY -> startPocket("live")
            ACTION_DEMO -> startPocket("sim")
        }
    }

    /**
     * What the web app may ask of this shell, as window.BeniNative. Only pages from the configured gateway get an
     * answer (a link that navigated elsewhere must not drive the native screens).
     */
    inner class NativeBridge {
        @JavascriptInterface
        fun openSettings() = fromGateway { startActivity(Intent(this@MainActivity, SettingsActivity::class.java)) }

        @JavascriptInterface
        fun openOnboarding() = fromGateway { startActivity(Intent(this@MainActivity, OnboardingActivity::class.java)) }

        /** "Reconnect Beni with this phone": put Beni back on the home Wi-Fi now (the gateway's lease decides
         *  which phone, if several ask at once). */
        @JavascriptInterface
        fun reconnectBeni() = fromGateway {
            startActivity(Intent(this@MainActivity, OnboardingActivity::class.java).putExtra(OnboardingActivity.EXTRA_RECONNECT, true))
        }

        /** Away mode: the gateway on this phone, over Beni's hotspot ("live") or simulated ("sim"). */
        @JavascriptInterface
        fun startAway() = fromGateway { startPocket("live") }

        @JavascriptInterface
        fun startDemo() = fromGateway { startPocket("sim") }

        /** Back to the home gateway (stops the one on this phone). */
        @JavascriptInterface
        fun stopAway() = fromGateway { PocketService.stop(this@MainActivity) }

        /** {ready, claudeKey, active, mode}: what the web app needs to offer away mode (no secrets). */
        @JavascriptInterface
        fun awayInfo(): String {
            if (!trusted(currentUrl)) return "{}"
            val store = PocketStore(this@MainActivity)
            return JSONObject()
                .put("ready", store.hasPairing && settings.hasBeniAp)
                .put("claudeKey", store.hasClaudeKey)
                .put("active", onPocket)
                .put("mode", if (onPocket) PocketService.lastState(this@MainActivity)?.optString("mode") else null)
                .toString()
        }
    }

    /** Pages from the configured gateway or from the gateway on this phone; nothing a link navigated to. */
    private fun trusted(url: String): Boolean {
        val here = Uri.parse(url.ifEmpty { return false })
        return listOf(Uri.parse(settings.gatewayUrl), Uri.parse(PocketService.ORIGIN)).any { gw ->
            here.scheme == gw.scheme && here.host == gw.host && here.port == gw.port
        }
    }

    private fun fromGateway(fn: () -> Unit) {
        runOnUiThread {                                   // JavascriptInterface calls arrive on a binder thread
            if (trusted(web.url ?: return@runOnUiThread)) fn()
        }
    }

    companion object {
        const val ACTION_SETTINGS = "uk.co.jmuk.beni.OPEN_SETTINGS"
        const val ACTION_ONBOARD = "uk.co.jmuk.beni.OPEN_ONBOARDING"
        const val ACTION_AWAY = "uk.co.jmuk.beni.AWAY_MODE"
        const val ACTION_DEMO = "uk.co.jmuk.beni.DEMO_MODE"
        private const val PAIRING_REFRESH_MS = 6 * 3600_000L
    }

    // ---------------------------------------------------------------- away mode
    private fun startPocket(mode: String) {
        if (mode == "live") {
            if (!PocketPrep.ready(this)) {
                Toast.makeText(this, "Away mode isn't ready yet: open this app once on your home Wi-Fi so it can save Beni's pairing.", Toast.LENGTH_LONG).show()
                return
            }
        }
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)   // the "running" notification
        }
        errorView.visibility = View.GONE
        showStatus(if (mode == "sim") "Demo mode" else "Away mode", "Starting…")
        PocketService.start(this, mode)
    }

    private fun showStatus(title: String, detail: String) {
        findViewById<TextView>(R.id.statusTitle).text = title
        findViewById<TextView>(R.id.statusDetail).text = detail
        statusView.visibility = View.VISIBLE
    }

    private fun onPocketState(state: String, detail: String) {
        when (state) {
            "joining", "starting" -> if (!onPocket) {
                val sim = PocketService.lastState(this)?.optString("mode") == "sim"
                showStatus(if (sim) "Demo mode" else "Away mode", detail)
            }
            "running" -> {
                statusView.visibility = View.GONE
                if (!onPocket) loadPocket()
            }
            "error" -> {
                statusView.visibility = View.GONE
                Toast.makeText(this, detail, Toast.LENGTH_LONG).show()
                if (onPocket) loadHome()
            }
            "stopped" -> {
                statusView.visibility = View.GONE
                if (onPocket) loadHome()
            }
        }
    }

    /** True if the :pocket process is alive (its state file can outlive it after a crash). */
    private fun pocketAlive(): Boolean {
        val am = getSystemService(ActivityManager::class.java)
        return am.runningAppProcesses.orEmpty().any { it.processName == "$packageName:pocket" }
    }

    private fun loadPocket() {
        val token = PocketService.lastState(this)?.optString("token").orEmpty()
        val cm = CookieManager.getInstance()
        cm.setCookie(PocketService.ORIGIN, "beni_access=$token; Path=/; SameSite=Strict")
        cm.flush()
        onPocket = true
        hadError = false
        loadedUrl = PocketService.ORIGIN + "/"
        web.loadUrl(loadedUrl)
    }

    private fun loadHome() {
        onPocket = false
        hadError = false
        loadedUrl = settings.gatewayUrl
        web.loadUrl(loadedUrl)
    }

    /**
     * Keep Beni's pairing and hotspot details saved on this phone (Keystore-encrypted) while at home, from the
     * home gateway's shared onboarding bundle, so away mode works later without the home network.
     */
    private fun refreshPairing() {
        val store = PocketStore(this)
        if (onPocket || (store.hasClaudeKey && System.currentTimeMillis() - store.pairingSavedAt < PAIRING_REFRESH_MS)) return
        Thread { PocketPrep.syncFromHome(applicationContext) }.start()
    }

    private fun showError() {
        hadError = true
        errorView.visibility = View.VISIBLE
        loadbar.visibility = View.GONE
    }

    /**
     * Ask for the display's 60 Hz mode while the app is in front. Beni's video is 60 fps and the app's animations
     * are smooth at 60, but at 120 Hz Android and the WebView compose every frame twice: battery for nothing
     * (Drive with live video, OnePlus 9 Pro, live 2026-11-23).
     */
    private fun preferSixtyHz() {
        if (Build.VERSION.SDK_INT < 23) return
        @Suppress("DEPRECATION")
        val d = (if (Build.VERSION.SDK_INT >= 30) display else windowManager.defaultDisplay) ?: return
        val now = d.mode
        val sixty = d.supportedModes
            .filter { it.physicalWidth == now.physicalWidth && it.physicalHeight == now.physicalHeight }
            .minByOrNull { kotlin.math.abs(it.refreshRate - 60f) } ?: return
        if (kotlin.math.abs(sixty.refreshRate - 60f) > 1f) return
        window.attributes = window.attributes.also { it.preferredDisplayModeId = sixty.modeId }
    }

    private fun immersive(on: Boolean) {
        val c = WindowCompat.getInsetsController(window, window.decorView)
        if (on) {
            c.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            c.hide(WindowInsetsCompat.Type.systemBars())
        } else {
            c.show(WindowInsetsCompat.Type.systemBars())
        }
    }

    /** The gateway on this phone if away mode is running, else the home gateway. */
    private fun load() {
        val st = PocketService.lastState(this)
        when {
            st != null && pocketAlive() && st.optString("state") == "running" -> loadPocket()
            st != null && pocketAlive() && st.optString("state") in setOf("joining", "starting") -> {
                showStatus(if (st.optString("mode") == "sim") "Demo mode" else "Away mode", st.optString("detail"))
            }
            else -> loadHome()
        }
    }

    override fun onResume() {
        super.onResume()
        // if the gateway URL was changed in Settings, reload the new one
        if (!onPocket && loadedUrl.isNotEmpty() && settings.gatewayUrl != loadedUrl) loadHome()
        // away mode ended while we weren't looking (stopped from the notification, or its process died)
        if (onPocket && !pocketAlive()) loadHome()
        refreshPairing()
    }

    override fun onPause() {
        super.onPause()
        CookieManager.getInstance().flush() // persist the signed-in session across restarts
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        web.saveState(outState)
    }

    override fun onRestoreInstanceState(savedInstanceState: Bundle) {
        super.onRestoreInstanceState(savedInstanceState)
        web.restoreState(savedInstanceState)
        onPocket = web.url?.startsWith(PocketService.ORIGIN) == true && pocketAlive()
        loadedUrl = if (onPocket) PocketService.ORIGIN + "/" else settings.gatewayUrl
        if (web.url?.startsWith(PocketService.ORIGIN) == true && !onPocket) loadHome()
    }

    override fun onDestroy() {
        runCatching { unregisterReceiver(pocketStatus) }
        web.destroy()
        super.onDestroy()
    }
}
