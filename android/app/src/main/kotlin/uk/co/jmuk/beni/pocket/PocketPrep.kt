package uk.co.jmuk.beni.pocket

import android.content.Context
import org.json.JSONObject
import uk.co.jmuk.beni.Settings
import uk.co.jmuk.beni.onboarding.GatewayOnboard

/** Getting away mode ready while at home: save Beni's pairing, hotspot and the Claude key from the home gateway. */
object PocketPrep {
    class Synced(val pairing: Boolean, val claudeKey: Boolean)

    /**
     * Everything away mode needs from the home gateway, kept on this phone: Beni's pairing (and hotspot) and the
     * brain's Claude key (unless one was typed in here). Blocking (network): call off the main thread.
     */
    fun syncFromHome(context: Context): Synced {
        val pairing = savePairing(context)
        val key = runCatching { GatewayOnboard.fetchClaudeKey(Settings(context).gatewayUrl) }.getOrNull()
        val store = PocketStore(context)
        key?.let { store.syncClaudeKey(it) }
        return Synced(pairing, key != null && !store.claudeKeyTyped)
    }

    /**
     * Fetch the home gateway's shared onboarding bundle and keep what away mode needs: the pairing identity
     * (Keystore-encrypted, [PocketStore]) and Beni's hotspot name and password ([Settings]). Blocking (network).
     * False if the gateway can't be reached or has no complete bundle.
     */
    private fun savePairing(context: Context): Boolean {
        val settings = Settings(context)
        val b = runCatching { GatewayOnboard.fetch(settings.gatewayUrl) }.getOrNull() ?: return false
        if (!b.complete) return false
        val id = b.identity!!
        val store = PocketStore(context)
        store.pairing = JSONObject()
            .put("identity_priv", id.priv.hex())
            .put("pair_id", id.pairId.hex())
            .put("device_pub", id.devicePub.hex())
        store.pairingSavedAt = System.currentTimeMillis()
        settings.beniApSsid = b.apSsid!!
        settings.beniApPassword = b.apPassword!!
        return true
    }

    fun ready(context: Context): Boolean = PocketStore(context).hasPairing && Settings(context).hasBeniAp

    private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }
}
