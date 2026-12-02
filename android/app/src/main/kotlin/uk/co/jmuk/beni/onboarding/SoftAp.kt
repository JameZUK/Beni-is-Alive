package uk.co.jmuk.beni.onboarding

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiNetworkSpecifier
import android.os.Build
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress

/**
 * Join Beni's SoftAP (Beni-XXXXXX, WPA3, gateway 192.168.7.1) with its creds from pairing, as a *bound*
 * network (not the phone's default), so the phone keeps its home Wi-Fi + the gateway reachable at the same time.
 *
 * Provisioning itself (`nm/wifi_connect_req`) is the UCP/MZU/zenoh app protocol, which the gateway already
 * speaks (beni_ap_session.py). Rather than re-port that whole stack, [ApRelay] turns the phone into a UDP relay
 * on the bound network, so the gateway drives provisioning through the phone. Needs API 29+.
 */
object SoftAp {
    const val BENI_IP = "192.168.7.1"
    const val UCP_PORT = 9007

    fun joinBeniAp(context: Context, ssid: String, passphrase: String,
                   onReady: (Network) -> Unit, onError: (String) -> Unit): ConnectivityManager.NetworkCallback? {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            onError("Joining Beni's hotspot needs Android 10+")
            return null
        }
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val spec = WifiNetworkSpecifier.Builder().setSsid(ssid).setWpa3Passphrase(passphrase).build()
        val req = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) // Beni's AP has no internet
            .setNetworkSpecifier(spec)
            .build()
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = onReady(network)
            override fun onUnavailable() = onError("couldn't join ${ssid}")
        }
        cm.requestNetwork(req, cb, 180_000) // generous: the join approval is a manual system prompt
        return cb
    }

    fun release(context: Context, cb: ConnectivityManager.NetworkCallback?) {
        if (cb == null) return
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        runCatching { cm.unregisterNetworkCallback(cb) }
    }
}
