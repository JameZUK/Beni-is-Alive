package uk.co.jmuk.beni.pocket

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiNetworkSpecifier
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Process
import android.util.Log
import androidx.core.app.NotificationCompat
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import uk.co.jmuk.beni.MainActivity
import uk.co.jmuk.beni.R
import uk.co.jmuk.beni.Settings
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.SecureRandom

/**
 * Away mode: the gateway itself (app/gateway's Python, through Chaquopy) running on this phone, talking to Beni
 * over Beni's own hotspot, and serving the same web app on http://127.0.0.1:8770 for the WebView.
 *
 * Runs in its own process (":pocket"): Python can't be restarted inside a process and the gateway reads its
 * settings when it's imported, so every start is a fresh process and stopping ends it. A foreground service, so
 * the brain keeps listening and Beni stays connected while the screen is off or another app is in front.
 *
 * Modes: "live" (join Beni's hotspot, then start) and "sim" (the gateway's built-in simulator, no Beni needed).
 * Progress goes to the app as [ACTION_STATUS] broadcasts and into [stateFile] (read when the app comes back).
 */
class PocketService : Service() {

    private val main = Handler(Looper.getMainLooper())
    private var mode = "live"
    private var token = ""
    private var netCallback: ConnectivityManager.NetworkCallback? = null
    private var pyThread: Thread? = null
    @Volatile private var stopping = false
    @Volatile private var running = false
    private var apSsid = ""
    private var apPassword = ""
    private var everJoined = false                      // after the first join, a lost hotspot is waited for

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        PocketSpeech.init(this)                                // Beni's voice and ears (pocket_voice.py)
    }

    override fun onDestroy() {
        PocketSpeech.shutdown()
        super.onDestroy()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> shutdown("Away mode stopped")
            ACTION_START -> begin(intent.getStringExtra(EXTRA_MODE) ?: "live")
            else -> if (pyThread == null) stopSelf()       // restarted by the system with nothing to do
        }
        return START_NOT_STICKY
    }

    private fun begin(wanted: String) {
        if (pyThread != null || netCallback != null) {         // already going: just repeat where we are
            publish(if (running) "running" else "starting", null)
            return
        }
        mode = if (wanted == "sim") "sim" else "live"
        token = ByteArray(24).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
        startForeground(NOTE_ID, notification("Starting…"),
            if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE else 0)
        if (mode == "sim") {
            launchGateway(bind = false)
            return
        }
        val s = Settings(this)
        val store = PocketStore(this)
        when {
            !store.hasPairing -> fail("Beni's pairing isn't saved on this phone yet. Open the app once at home (or in Settings, tap Refresh from home gateway).")
            !s.hasBeniAp -> fail("Beni's hotspot name and password aren't saved on this phone yet. Open the app once at home.")
            Build.VERSION.SDK_INT < 29 -> fail("Away mode needs Android 10 or newer.")
            else -> joinHotspot(s.beniApSsid, s.beniApPassword)
        }
    }

    // ---------------------------------------------------------------- Beni's hotspot
    private fun joinHotspot(ssid: String, password: String) {
        apSsid = ssid; apPassword = password
        publish("joining", if (everJoined) "Lost Beni's hotspot, waiting for it to come back…" else "Joining $ssid…")
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val spec = WifiNetworkSpecifier.Builder().setSsid(ssid).setWpa3Passphrase(password).build()
        val req = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)   // Beni's hotspot has none
            .setNetworkSpecifier(spec)
            .build()
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                PocketNet.network = network
                everJoined = true
                main.post {
                    if (pyThread == null && !stopping) launchGateway(bind = true)
                    else if (!stopping) publish("running", "Connected through Beni's hotspot")
                }
            }

            // Beni restarted, or went out of range. Android then drops this request (the phone goes back to any
            // saved Wi-Fi) and never returns by itself (live 2026-11-23), so ask for the hotspot again.
            override fun onLost(network: Network) {
                if (PocketNet.network == network) PocketNet.network = null
                main.post { rejoin() }
            }

            override fun onUnavailable() {
                main.post { if (everJoined) rejoin() else fail("Couldn't join $ssid. Is Beni switched on and nearby?") }
            }
        }
        netCallback = cb
        cm.requestNetwork(req, cb, 180_000)                    // the first join asks the user to approve it
    }

    /** Request Beni's hotspot again in a few seconds; keeps going (each request waits up to 3 min) until Stop. */
    private fun rejoin() {
        if (stopping) return
        publish("joining", "Lost Beni's hotspot, waiting for it to come back…")
        netCallback?.let { cb ->
            runCatching { (getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager).unregisterNetworkCallback(cb) }
        }
        netCallback = null
        main.postDelayed({ if (!stopping && netCallback == null) joinHotspot(apSsid, apPassword) }, REJOIN_DELAY_MS)
    }

    // ---------------------------------------------------------------- the gateway (Python)
    private fun launchGateway(bind: Boolean) {
        publish("starting", "Starting Beni's gateway on this phone…")
        val settingsJson = try {
            prepareFiles()
            settingsFor(bind).toString()
        } catch (e: Exception) {
            fail("Couldn't prepare away mode: ${e.message}")
            return
        }
        pyThread = Thread({
            try {
                if (!Python.isStarted()) Python.start(AndroidPlatform(this))
                Python.getInstance().getModule("pocket").callAttr("run", settingsJson)   // blocks until stop()
                if (!stopping) main.post { fail("Beni's gateway stopped unexpectedly.") }
            } catch (e: Throwable) {
                Log.e(TAG, "gateway", e)
                if (!stopping) main.post { fail("Beni's gateway failed to start: ${e.message?.lineSequence()?.lastOrNull { it.isNotBlank() } ?: e}") }
            }
        }, "pocket-gateway").apply { start() }
        Thread({ waitHealthy() }, "pocket-health").start()
    }

    private fun waitHealthy() {
        val deadline = System.currentTimeMillis() + 60_000
        while (!stopping && System.currentTimeMillis() < deadline) {
            if (healthy()) {
                running = true
                main.post { publish("running", if (mode == "sim") "Demo mode (simulated Beni)" else "Connected through Beni's hotspot") }
                return
            }
            Thread.sleep(400)
        }
        if (!stopping) main.post { fail("Beni's gateway didn't start within a minute.") }
    }

    private fun healthy(): Boolean = try {
        val c = URL("$ORIGIN/api/health").openConnection() as HttpURLConnection
        c.connectTimeout = 1000; c.readTimeout = 2000
        c.setRequestProperty("x-beni-access", token)
        (c.responseCode == 200).also { c.disconnect() }
    } catch (e: Exception) { false }

    /** The web app (bundled as assets/web) unpacked for the gateway to serve, once per app install/update. */
    private fun prepareFiles() {
        val root = File(filesDir, "pocket").apply { mkdirs() }
        val web = File(root, "web")
        val stamp = File(root, "web.version")
        val version = packageManager.getPackageInfo(packageName, 0).lastUpdateTime.toString()
        val kws = File(root, "kws")
        if (!web.isDirectory || runCatching { stamp.readText() }.getOrNull() != version) {
            web.deleteRecursively()
            copyAssets("web", web)
            kws.deleteRecursively()
            if (assets.list("kws").orEmpty().isNotEmpty()) copyAssets("kws", kws)   // Beni's wake-word models
            stamp.writeText(version)
        }
        File(root, "data-$mode").mkdirs()
        val pair = pairFile()
        if (mode == "live") {
            val p = PocketStore(this).pairing ?: error("Beni's pairing couldn't be read")
            pair.writeText(p.toString())
            pair.setReadable(false, false); pair.setReadable(true, true)
        } else {
            pair.delete()
        }
    }

    private fun copyAssets(path: String, into: File) {
        val names = assets.list(path) ?: emptyArray()
        if (names.isEmpty()) {                              // a file
            into.parentFile?.mkdirs()
            assets.open(path).use { i -> into.outputStream().use { o -> i.copyTo(o) } }
            return
        }
        into.mkdirs()
        for (n in names) copyAssets("$path/$n", File(into, n))
    }

    private fun pairFile() = File(File(filesDir, "pocket"), "pair.json")

    private fun settingsFor(bind: Boolean): JSONObject {
        val root = File(filesDir, "pocket")
        val env = JSONObject()
            .put("BENI_GATEWAY_MODE", mode)
            .put("BENI_HOSTS", BENI_IP)
            .put("BENI_PORT", "9007")
            .put("BENI_PAIR_FILE", pairFile().path)
            .put("BENI_DATA_DIR", File(root, "data-$mode").path)
            .put("BENI_GATEWAY_BIND", "127.0.0.1")
            .put("BENI_GATEWAY_PORT", PORT.toString())
            .put("BENI_WEB_DIST", File(root, "web").path)
            .put("BENI_ACCESS_TOKEN", token)
            .put("BENI_ONBOARD_SHARE", "0")                    // never hand out the pairing from the phone
            .put("BENI_SHARE_CLAUDE_KEY", "0")                 // ... nor the Claude key
            .put("BENI_WIFI_PERSIST", "0")                     // keep Beni on its hotspot
            .put("BENI_ANTHROPIC_KEY_FILE", File(root, "no-key-file").path)
            .put("TMPDIR", cacheDir.path)
            .put("HOME", root.path)
        File(root, "kws").takeIf { it.isDirectory }?.let { env.put("BENI_OWW_MODELS", it.path) }
        val ffmpeg = File(applicationInfo.nativeLibraryDir, "libffmpeg.so")
        if (ffmpeg.exists()) env.put("BENI_FFMPEG", ffmpeg.path)
        PocketStore(this).claudeKey?.let { env.put("ANTHROPIC_API_KEY", it) }   // memory only, never a file
        return JSONObject().put("bind_network", bind).put("phone_voice", true).put("env", env)
    }

    // ---------------------------------------------------------------- status, stop
    private fun publish(state: String, detail: String?) {
        val o = JSONObject().put("state", state).put("mode", mode).put("token", token)
            .put("detail", detail ?: "").put("at", System.currentTimeMillis())
        runCatching { stateFile(this).writeText(o.toString()) }
        sendBroadcast(Intent(ACTION_STATUS).setPackage(packageName)
            .putExtra(EXTRA_STATE, state).putExtra(EXTRA_DETAIL, detail ?: "").putExtra(EXTRA_MODE, mode))
        if (state != "stopped" && state != "error") {
            val nm = getSystemService(NotificationManager::class.java)
            nm.notify(NOTE_ID, notification(detail?.takeIf { it.isNotBlank() } ?: state))
        }
    }

    private fun fail(why: String) {
        Log.w(TAG, why)
        publish("error", why)
        shutdown(null)
    }

    private fun shutdown(why: String?) {
        if (stopping) return
        stopping = true
        runCatching { if (Python.isStarted()) Python.getInstance().getModule("pocket").callAttr("stop") }
        Thread {
            pyThread?.join(6000)
            pairFile().delete()
            main.post {
                netCallback?.let { cb ->
                    runCatching { (getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager).unregisterNetworkCallback(cb) }
                }
                netCallback = null
                PocketNet.network = null
                if (why != null) publish("stopped", why)
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                // A fresh process for the next start (see the class comment).
                main.postDelayed({ Process.killProcess(Process.myPid()) }, 300)
            }
        }.start()
    }

    private fun notification(text: String): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CHANNEL) == null) {
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Away mode", NotificationManager.IMPORTANCE_LOW)
                .apply { description = "Beni's gateway running on this phone" })
        }
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 1, Intent(this, PocketService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(if (mode == "sim") "Beni demo mode" else "Beni away mode")
            .setContentText(text)
            .setOngoing(true)
            .setContentIntent(open)
            .addAction(0, "Stop", stop)
            .build()
    }

    companion object {
        private const val TAG = "BeniPocket"
        const val ACTION_START = "uk.co.jmuk.beni.pocket.START"
        const val ACTION_STOP = "uk.co.jmuk.beni.pocket.STOP"
        const val ACTION_STATUS = "uk.co.jmuk.beni.pocket.STATUS"
        const val EXTRA_MODE = "mode"
        const val EXTRA_STATE = "state"
        const val EXTRA_DETAIL = "detail"
        const val PORT = 8770
        const val ORIGIN = "http://127.0.0.1:8770"
        const val BENI_IP = "192.168.7.1"
        private const val CHANNEL = "pocket"
        private const val NOTE_ID = 77
        private const val REJOIN_DELAY_MS = 3000L

        fun stateFile(ctx: Context) = File(File(ctx.filesDir, "pocket").apply { mkdirs() }, "state.json")

        /** The last state the service wrote (may be stale if its process died: check health before trusting it). */
        fun lastState(ctx: Context): JSONObject? =
            runCatching { JSONObject(stateFile(ctx).readText()) }.getOrNull()

        fun start(ctx: Context, mode: String) {
            ctx.startForegroundService(Intent(ctx, PocketService::class.java).setAction(ACTION_START).putExtra(EXTRA_MODE, mode))
        }

        fun stop(ctx: Context) {
            ctx.startService(Intent(ctx, PocketService::class.java).setAction(ACTION_STOP))
        }
    }
}
