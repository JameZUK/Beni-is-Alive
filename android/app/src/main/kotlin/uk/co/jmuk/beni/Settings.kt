package uk.co.jmuk.beni

import android.content.Context
import androidx.core.content.edit

/**
 * App settings, persisted in SharedPreferences. Everything the user can configure lives here:
 *  - the gateway URL the WebView loads,
 *  - the home Wi-Fi the onboarding flow pushes to Beni,
 *  - Beni's own hotspot creds, filled in by pairing and shown read-only (view/copy).
 *
 * The home-Wi-Fi password is the user's own, on their own device. Moving it to EncryptedSharedPreferences
 * is a worthwhile follow-up; kept plain here so the first build has no extra crypto dependency.
 */
class Settings(context: Context) {
    private val prefs = context.getSharedPreferences("beni", Context.MODE_PRIVATE)

    var gatewayUrl: String
        get() = prefs.getString(KEY_URL, null)?.takeIf { it.isNotBlank() } ?: BuildConfig.GATEWAY_URL
        set(v) = prefs.edit { putString(KEY_URL, v.trim()) }

    var homeSsid: String
        get() = prefs.getString(KEY_SSID, "") ?: ""
        set(v) = prefs.edit { putString(KEY_SSID, v.trim()) }

    var homePsk: String
        get() = prefs.getString(KEY_PSK, "") ?: ""
        set(v) = prefs.edit { putString(KEY_PSK, v) }

    /** Beni's SoftAP SSID, learned from pairing (read-only to the user). */
    var beniApSsid: String
        get() = prefs.getString(KEY_AP_SSID, "") ?: ""
        set(v) = prefs.edit { putString(KEY_AP_SSID, v) }

    var beniApPassword: String
        get() = prefs.getString(KEY_AP_PW, "") ?: ""
        set(v) = prefs.edit { putString(KEY_AP_PW, v) }

    val hasBeniAp: Boolean get() = beniApSsid.isNotBlank()

    /** Home Wi-Fi security sent to Beni (md.protocol enum: wpa2=3, wpa3=4, wpa2wpa3=5). */
    var homeSecurity: Int
        get() = prefs.getInt(KEY_SEC, 3)
        set(v) = prefs.edit { putInt(KEY_SEC, v) }

    /** MQTT endpoint Beni is provisioned with (its cloud link; required by provision_start). */
    var mqttEndpoint: String
        get() = prefs.getString(KEY_MQTT, null)?.takeIf { it.isNotBlank() } ?: DEFAULT_MQTT
        set(v) = prefs.edit { putString(KEY_MQTT, v.trim()) }

    /** This phone's id for the gateway's one-phone-at-a-time reconnect lease (random, made once). */
    val phoneId: String
        get() = prefs.getString(KEY_PHONE_ID, null) ?: java.util.UUID.randomUUID().toString().also { id ->
            prefs.edit { putString(KEY_PHONE_ID, id) }
        }

    companion object {
        const val DEFAULT_URL = BuildConfig.GATEWAY_URL
        private const val KEY_PHONE_ID = "phone_id"
        const val DEFAULT_MQTT = "cn-mqtttest.mondorobotics.com"
        private const val KEY_URL = "gateway_url"
        private const val KEY_SSID = "home_ssid"
        private const val KEY_PSK = "home_psk"
        private const val KEY_AP_SSID = "beni_ap_ssid"
        private const val KEY_AP_PW = "beni_ap_pw"
        private const val KEY_SEC = "home_security"
        private const val KEY_MQTT = "mqtt_endpoint"
    }
}
