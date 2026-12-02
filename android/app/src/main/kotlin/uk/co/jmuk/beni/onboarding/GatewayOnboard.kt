package uk.co.jmuk.beni.onboarding

import android.util.Log
import android.webkit.CookieManager
import java.net.HttpURLConnection
import java.net.URL

/**
 * Talks to the gateway's shared-onboarding endpoint (`/api/onboard/pairing`), so a phone can put Beni on the
 * home Wi-Fi WITHOUT its own BLE pairing: the first phone BLE-pairs once and [upload]s the bundle (pairing
 * identity + Beni's hotspot creds); later phones [fetch] it and go straight to joining Beni's AP.
 *
 * Auth reuses the WebView's logged-in session (the app's TLS config already trusts your internal CA). Call off
 * the main thread. Any failure (not logged in, gateway unreachable) just returns null/false -> fall back to BLE.
 */
object GatewayOnboard {
    class Identity(val priv: ByteArray, val pairId: ByteArray, val devicePub: ByteArray)
    class Bundle(val identity: Identity?, val apSsid: String?, val apPassword: String?,
                 val homeSsid: String?, val homePsk: String?, val homeSecurity: Int?) {
        val complete get() = identity != null && !apSsid.isNullOrBlank() && !apPassword.isNullOrBlank()
        val hasHome get() = !homeSsid.isNullOrBlank() && !homePsk.isNullOrBlank()
    }

    fun fetch(baseUrl: String): Bundle? = try {
        val conn = open(baseUrl, "GET")
        if (conn.responseCode != 200) { conn.disconnect(); null } else {
            val o = org.json.JSONObject(conn.inputStream.bufferedReader().use { it.readText() })
            val id = o.optJSONObject("identity")?.let {
                Identity(it.getString("identity_priv").unhex(), it.getString("pair_id").unhex(), it.getString("device_pub").unhex())
            }
            val ap = o.optJSONObject("ap")
            val home = o.optJSONObject("home")
            Bundle(id, ap?.optString("ssid"), ap?.optString("password"),
                home?.optString("ssid"), home?.optString("psk"), home?.optInt("security", 3))
        }
    } catch (e: Exception) { Log.w(BleTransport.TAG, "gateway fetch: ${e.message}"); null }

    /** The home gateway's Claude API key (GET /api/pocket/claude-key, behind its sign-in), for away mode. */
    fun fetchClaudeKey(baseUrl: String): String? = try {
        val conn = open(baseUrl, "GET", "/api/pocket/claude-key")
        if (conn.responseCode != 200) { conn.disconnect(); null } else {
            org.json.JSONObject(conn.inputStream.bufferedReader().use { it.readText() }).optString("key").takeIf { it.isNotBlank() }
        }
    } catch (e: Exception) { Log.w(BleTransport.TAG, "claude key fetch: ${e.message}"); null }

    fun upload(baseUrl: String, identity: Identity?, apSsid: String?, apPassword: String?,
               homeSsid: String? = null, homePsk: String? = null, homeSecurity: Int = 3): Boolean = try {
        val conn = open(baseUrl, "PUT")
        conn.doOutput = true; conn.setRequestProperty("Content-Type", "application/json")
        val o = org.json.JSONObject()
        identity?.let {
            o.put("identity", org.json.JSONObject()
                .put("identity_priv", it.priv.hex()).put("pair_id", it.pairId.hex()).put("device_pub", it.devicePub.hex()))
        }
        if (!apSsid.isNullOrBlank() && !apPassword.isNullOrBlank())
            o.put("ap", org.json.JSONObject().put("ssid", apSsid).put("password", apPassword))
        if (!homeSsid.isNullOrBlank() && !homePsk.isNullOrBlank())
            o.put("home", org.json.JSONObject().put("ssid", homeSsid).put("psk", homePsk).put("security", homeSecurity))
        conn.outputStream.use { it.write(o.toString().toByteArray()) }
        val ok = conn.responseCode == 200; conn.disconnect(); ok
    } catch (e: Exception) { Log.w(BleTransport.TAG, "gateway upload: ${e.message}"); false }

    sealed class Claim {
        data object Ok : Claim()
        data class Busy(val message: String) : Claim()
        data object Unavailable : Claim()            // an older gateway, or not reachable: go ahead anyway
    }

    /** Ask the gateway for the reconnect lease: only one phone at a time puts Beni back on the home Wi-Fi. */
    fun claim(baseUrl: String, client: String, name: String): Claim = try {
        val conn = open(baseUrl, "POST", "/api/onboard/reconnect/claim")
        conn.doOutput = true; conn.setRequestProperty("Content-Type", "application/json")
        conn.outputStream.use { it.write(org.json.JSONObject().put("client", client).put("name", name).toString().toByteArray()) }
        when (conn.responseCode) {
            200 -> Claim.Ok
            409 -> Claim.Busy(runCatching {
                org.json.JSONObject(conn.errorStream.bufferedReader().use { it.readText() }).optString("detail")
            }.getOrNull()?.takeIf { it.isNotBlank() } ?: "Another phone is already reconnecting Beni.")
            else -> Claim.Unavailable
        }.also { conn.disconnect() }
    } catch (e: Exception) { Log.w(BleTransport.TAG, "reconnect claim: ${e.message}"); Claim.Unavailable }

    fun release(baseUrl: String, client: String): Boolean = try {
        val conn = open(baseUrl, "POST", "/api/onboard/reconnect/release")
        conn.doOutput = true; conn.setRequestProperty("Content-Type", "application/json")
        conn.outputStream.use { it.write(org.json.JSONObject().put("client", client).toString().toByteArray()) }
        (conn.responseCode == 200).also { conn.disconnect() }
    } catch (e: Exception) { false }

    private fun open(baseUrl: String, method: String, path: String = "/api/onboard/pairing"): HttpURLConnection {
        val url = URL(baseUrl.trimEnd('/') + path)
        val conn = url.openConnection() as HttpURLConnection
        conn.requestMethod = method; conn.connectTimeout = 5000; conn.readTimeout = 5000; conn.instanceFollowRedirects = false
        CookieManager.getInstance().getCookie(url.toString())?.let { conn.setRequestProperty("Cookie", it) }
        return conn
    }

    private fun String.unhex() = ByteArray(length / 2) { ((this[it * 2].digitToInt(16) shl 4) or this[it * 2 + 1].digitToInt(16)).toByte() }
    private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }
}
