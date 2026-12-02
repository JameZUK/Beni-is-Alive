package uk.co.jmuk.beni.onboarding

import android.content.Context
import android.net.ConnectivityManager
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import uk.co.jmuk.beni.Settings

/**
 * Drives the whole onboarding, entirely on the phone (like the official app): BLE pair with Beni (reusing the
 * verified [AppHandshake]), read its SoftAP creds, join that AP, then run the full UCP/zenoh ch=2 provisioning
 * ([Provisioner] -> [AppCore]) to push the home Wi-Fi to Beni. No gateway/relay: a single-radio phone leaves
 * home Wi-Fi when it joins Beni's AP, so the phone must speak the provisioning protocol itself.
 */
class Onboarding(private val context: Context, private val settings: Settings) {
    sealed class Progress {
        data object Idle : Progress()
        data object Scanning : Progress()
        data object Connecting : Progress()
        data object Pairing : Progress()
        data object PressPower : Progress()          // the user must long-press Beni's power button ~2 s
        data class GotCreds(val ssid: String) : Progress()
        data object JoiningAp : Progress()
        data object Provisioning : Progress()         // on Beni's AP, pushing home Wi-Fi over UCP/zenoh
        data class Done(val message: String) : Progress()
        data class Error(val message: String) : Progress()
    }

    val progress = MutableStateFlow<Progress>(Progress.Idle)

    private val ble = BleTransport(context)
    private val prefs = context.getSharedPreferences("beni_pair", Context.MODE_PRIVATE)
    private val handshake: AppHandshake = loadOrNew() // after `prefs`: loadOrNew() reads it
    private var pending: ByteArray? = null
    private var apCb: ConnectivityManager.NetworkCallback? = null

    private fun loadOrNew(): AppHandshake {
        // A saved pair row (identity priv + pair_id + device pub) lets later runs HELLO without a power-press.
        val priv = prefs.getString("priv", null)?.unhex()
        val pid = prefs.getString("pair_id", null)?.unhex()
        val dev = prefs.getString("device_pub", null)?.unhex()
        return if (priv != null && pid != null && dev != null) AppHandshake(priv, pid, dev) else AppHandshake()
    }

    private fun persistPairing() {
        prefs.edit()
            .putString("priv", handshake.priv.toHex())
            .putString("pair_id", handshake.pairId.toHex())
            .putString("device_pub", handshake.devicePub?.toHex())
            .apply()
    }

    private fun ByteArray.toHex() = joinToString("") { "%02x".format(it) }
    private fun String.unhex(): ByteArray? =
        if (length % 2 == 0) runCatching { ByteArray(length / 2) { ((this[it * 2].digitToInt(16) shl 4) or this[it * 2 + 1].digitToInt(16)).toByte() } }.getOrNull() else null

    private var leased = false

    /**
     * [reconnect]: "Reconnect Beni with this phone" from the app. Claims the gateway's lease first, so only one
     * phone at a time joins Beni's hotspot; the lease is released once this phone is back on the home Wi-Fi.
     */
    fun start(scope: CoroutineScope, reconnect: Boolean = false) {
        scope.launch {
            if (reconnect) {
                val c = withContext(Dispatchers.IO) { GatewayOnboard.claim(settings.gatewayUrl, settings.phoneId, android.os.Build.MODEL) }
                if (c is GatewayOnboard.Claim.Busy) {
                    progress.value = Progress.Error(c.message + " If Beni isn't back in a couple of minutes, try again.")
                    return@launch
                }
                leased = c is GatewayOnboard.Claim.Ok
            }
            // A complete shared bundle on the gateway lets us skip BLE entirely: join Beni's AP with the
            // shared hotspot creds and self-provision with the shared identity (no pairing, no power-press).
            val bundle = withContext(Dispatchers.IO) { runCatching { GatewayOnboard.fetch(settings.gatewayUrl) }.getOrNull() }
            // The gateway can also share the home Wi-Fi, so a phone with nothing typed in Settings still has
            // creds to give Beni. Only fill blanks — a user's own entry wins.
            if (bundle != null && bundle.hasHome && settings.homeSsid.isBlank()) {
                settings.homeSsid = bundle.homeSsid!!; settings.homePsk = bundle.homePsk!!
                bundle.homeSecurity?.let { settings.homeSecurity = it }
                Log.i(BleTransport.TAG, "adopted shared home Wi-Fi '${bundle.homeSsid}' from gateway")
            }
            if (bundle != null && bundle.complete) {
                Log.i(BleTransport.TAG, "using shared pairing from gateway; skipping BLE")
                settings.beniApSsid = bundle.apSsid!!; settings.beniApPassword = bundle.apPassword!!
                provision(scope, bundle.identity!!.priv, bundle.identity.pairId, bundle.identity.devicePub)
            } else startBle(scope)
        }
    }

    private fun startBle(scope: CoroutineScope) {
        scope.launch {
            launch {
                ble.state.collect { st ->
                    when (st) {
                        is BleTransport.State.Scanning -> progress.value = Progress.Scanning
                        is BleTransport.State.Connecting -> progress.value = Progress.Connecting
                        is BleTransport.State.Ready -> {
                            progress.value = Progress.Pairing
                            pending = handshake.start()
                            pending?.let { ble.send(it) }
                        }
                        is BleTransport.State.Error -> progress.value = Progress.Error(st.msg)
                        is BleTransport.State.Disconnected -> {
                            val p = progress.value
                            if (p !is Progress.GotCreds && p !is Progress.JoiningAp && p !is Progress.Provisioning && p !is Progress.Done)
                                progress.value = Progress.Error("Bluetooth disconnected")
                        }
                        else -> {}
                    }
                }
            }
            launch { // resend the current control frame every 2 s until it's answered (as the reference does)
                while (isActive) {
                    delay(2000)
                    pending?.let { ble.send(it) }
                }
            }
            launch { ble.frames.collect { onFrame(it, scope) } }
            ble.scanAndConnect()
        }
    }

    private fun onFrame(frame: ByteArray, scope: CoroutineScope) {
        val res = try {
            handshake.onFrame(frame)
        } catch (e: Exception) {
            Log.w(BleTransport.TAG, "frame decode: ${e.message}")
            return
        }
        Log.i(BleTransport.TAG, "handshake event=${res.event} state=${handshake.state}${res.business?.let { " biz=0x%02x".format(it.first) } ?: ""}")
        when {
            res.event == "status:1" -> progress.value = Progress.PressPower // waiting for the power-press
            res.event == "ready" -> pending = handshake.chan?.frameBusiness(0x50, ByteArray(0)) // ask for Wi-Fi creds
            res.event.startsWith("error") || res.event == "confirm-mismatch" ->
                progress.value = Progress.Error(res.event)
            res.business != null -> {
                val (cmd, pt) = res.business
                if (cmd == 0x51) {
                    pending = null
                    persistPairing() // proven-good pairing: save it so later runs HELLO without a power-press
                    parseCreds(pt)
                    val dev = handshake.devicePub
                    if (dev != null) scope.launch {
                        // Upload the bundle to the gateway WHILE still on home Wi-Fi (so later phones skip BLE),
                        // THEN join Beni's AP — which drops home Wi-Fi and would fail the upload.
                        withContext(Dispatchers.IO) {
                            if (GatewayOnboard.upload(settings.gatewayUrl, GatewayOnboard.Identity(handshake.priv, handshake.pairId, dev),
                                    settings.beniApSsid, settings.beniApPassword,
                                    settings.homeSsid, settings.homePsk, settings.homeSecurity))
                                Log.i(BleTransport.TAG, "shared pairing uploaded to gateway")
                        }
                        provision(scope, handshake.priv, handshake.pairId, dev)
                    } else progress.value = Progress.Error("no device key")
                }
            }
        }
        res.out?.let { pending = it; ble.send(it) }
    }

    private fun parseCreds(pt: ByteArray) {
        if (pt.size < 2) return
        val sl = pt[0].toInt() and 0xFF
        val ssid = String(pt.copyOfRange(1, 1 + sl))
        val pl = pt[1 + sl].toInt() and 0xFF
        val pw = String(pt.copyOfRange(2 + sl, 2 + sl + pl))
        settings.beniApSsid = ssid
        settings.beniApPassword = pw
        progress.value = Progress.GotCreds(ssid)
    }

    /** Join Beni's AP and self-provision with the given identity (from BLE pairing, or the shared bundle). */
    private fun provision(scope: CoroutineScope, priv: ByteArray, pid: ByteArray, dev: ByteArray) {
        ble.close()
        // Without home Wi-Fi creds we'd join Beni's AP and then have Beni reject a blank network (invalidArg).
        // Stop here with a clear message instead (the gateway didn't share them and the user typed none).
        if (settings.homeSsid.isBlank() || settings.homePsk.isBlank()) {
            progress.value = Progress.Error("No home Wi-Fi set. Open Settings, enter your Wi-Fi name and password, then try again.")
            scope.launch(Dispatchers.IO) { releaseLease() }
            return
        }
        progress.value = Progress.JoiningAp
        Log.i(BleTransport.TAG, "joining Beni's AP ${settings.beniApSsid}")
        apCb = SoftAp.joinBeniAp(context, settings.beniApSsid, settings.beniApPassword,
            onReady = { network ->
                Log.i(BleTransport.TAG, "joined Beni's AP; provisioning home Wi-Fi '${settings.homeSsid}' on-device")
                progress.value = Progress.Provisioning
                scope.launch(Dispatchers.IO) {
                    val r = Provisioner(priv, pid, dev).provision(
                        network, settings.homeSsid, settings.homePsk, settings.homeSecurity, settings.mqttEndpoint,
                    ) { Log.i(BleTransport.TAG, "prov: $it") }
                    Log.i(BleTransport.TAG, "prov result ok=${r.ok}: ${r.message}")
                    progress.value = if (r.ok) Progress.Done(r.message) else Progress.Error(r.message)
                    SoftAp.release(context, apCb) // drop Beni's AP so the phone falls back to home Wi-Fi
                    releaseLease()
                }
            },
            onError = { msg ->
                Log.e(BleTransport.TAG, "AP join failed: $msg"); progress.value = Progress.Error(msg)
                scope.launch(Dispatchers.IO) { releaseLease() }
            })
    }

    /** Back on the home Wi-Fi (give it a moment after leaving Beni's hotspot), free the lease for other phones. */
    private suspend fun releaseLease() {
        if (!leased) return
        for (i in 0 until 10) {                       // ~20 s for the phone to rejoin the home Wi-Fi
            delay(2000)
            if (GatewayOnboard.release(settings.gatewayUrl, settings.phoneId)) { leased = false; return }
        }                                             // otherwise the lease simply runs out on the gateway
    }

    fun cancel() {
        ble.close()
        SoftAp.release(context, apCb)
    }
}
