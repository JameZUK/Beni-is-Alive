package uk.co.jmuk.beni.pocket

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.core.content.edit
import org.json.JSONObject
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * What away mode needs that must not sit in plain text: the Claude API key and Beni's pairing identity (the
 * private key the phone opens Beni's secure session with). Each value is AES-256-GCM encrypted with a key that
 * lives in the Android Keystore and never leaves it; only the ciphertext is stored in SharedPreferences.
 *
 * Read from both the app and the :pocket process (each new process reads the file fresh).
 */
class PocketStore(context: Context) {
    private val prefs = context.getSharedPreferences("pocket_secure", Context.MODE_PRIVATE)

    /** The Anthropic API key the brain uses away from home: synced from the home gateway, or typed in here.
     *  Setting it is typing it in (a typed-in key wins over the synced one); null removes it. */
    var claudeKey: String?
        get() = read(K_CLAUDE)
        set(v) {
            val k = v?.trim()?.takeIf { it.isNotEmpty() }
            write(K_CLAUDE, k)
            prefs.edit { putBoolean(K_CLAUDE_TYPED, k != null) }
        }

    val hasClaudeKey: Boolean get() = prefs.contains(K_CLAUDE)

    /** True when the key was typed in on this phone (so syncing from home leaves it alone). */
    val claudeKeyTyped: Boolean get() = prefs.getBoolean(K_CLAUDE_TYPED, false)

    /** The home gateway's key, unless one was typed in here. True if it changed. */
    fun syncClaudeKey(key: String): Boolean {
        if (claudeKeyTyped || read(K_CLAUDE) == key) return false
        write(K_CLAUDE, key)
        return true
    }

    /** Beni's pairing (identity_priv, pair_id, device_pub as hex: the gateway's pair.json), saved at home. */
    var pairing: JSONObject?
        get() = read(K_PAIR)?.let { runCatching { JSONObject(it) }.getOrNull() }
        set(v) = write(K_PAIR, v?.toString())

    val hasPairing: Boolean get() = prefs.contains(K_PAIR)

    /** When the pairing was last refreshed from the home gateway (ms), 0 if never. */
    var pairingSavedAt: Long
        get() = prefs.getLong(K_PAIR_AT, 0)
        set(v) = prefs.edit { putLong(K_PAIR_AT, v) }

    private fun write(name: String, value: String?) {
        if (value == null) {
            prefs.edit { remove(name) }
            return
        }
        val c = Cipher.getInstance(TRANSFORM)
        c.init(Cipher.ENCRYPT_MODE, key())
        val ct = c.doFinal(value.toByteArray())
        prefs.edit { putString(name, Base64.encodeToString(c.iv + ct, Base64.NO_WRAP)) }
    }

    private fun read(name: String): String? {
        val blob = prefs.getString(name, null) ?: return null
        return try {
            val b = Base64.decode(blob, Base64.NO_WRAP)
            val c = Cipher.getInstance(TRANSFORM)
            c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, b, 0, IV_LEN))
            String(c.doFinal(b, IV_LEN, b.size - IV_LEN))
        } catch (e: Exception) {
            null                                           // key lost (restore to a new phone): ask again
        }
    }

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getEntry(ALIAS, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build())
        return gen.generateKey()
    }

    companion object {
        private const val ALIAS = "beni_pocket"
        private const val TRANSFORM = "AES/GCM/NoPadding"
        private const val IV_LEN = 12
        private const val K_CLAUDE = "claude_key"
        private const val K_CLAUDE_TYPED = "claude_key_typed"
        private const val K_PAIR = "pairing"
        private const val K_PAIR_AT = "pairing_at"
    }
}
