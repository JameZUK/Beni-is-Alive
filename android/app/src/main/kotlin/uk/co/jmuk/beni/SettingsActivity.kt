package uk.co.jmuk.beni

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.widget.TextView
import android.widget.Toast
import androidx.activity.ComponentActivity
import com.google.android.material.appbar.MaterialToolbar
import com.google.android.material.button.MaterialButton
import com.google.android.material.textfield.TextInputEditText
import com.google.android.material.textfield.TextInputLayout
import uk.co.jmuk.beni.pocket.PocketPrep
import uk.co.jmuk.beni.pocket.PocketStore
import java.text.DateFormat
import java.util.Date

/**
 * Configure the gateway URL and the home Wi-Fi, view/copy Beni's hotspot creds, and get away mode ready: the
 * Claude API key (Keystore-encrypted, [PocketStore]) and Beni's pairing saved from the home gateway.
 */
class SettingsActivity : ComponentActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_settings)
        val s = Settings(this)

        findViewById<MaterialToolbar>(R.id.toolbar).setNavigationOnClickListener { finish() }
        findViewById<MaterialButton>(R.id.onboard).setOnClickListener {
            startActivity(android.content.Intent(this, OnboardingActivity::class.java))
        }

        val url = findViewById<TextInputEditText>(R.id.url).apply { setText(s.gatewayUrl) }
        val ssid = findViewById<TextInputEditText>(R.id.ssid).apply { setText(s.homeSsid) }
        val psk = findViewById<TextInputEditText>(R.id.psk).apply { setText(s.homePsk) }

        // Beni hotspot block — read-only, with copy
        val apBlock = findViewById<android.view.View>(R.id.apBlock)
        val apEmpty = findViewById<android.view.View>(R.id.apEmpty)
        if (s.hasBeniAp) {
            apBlock.visibility = android.view.View.VISIBLE
            apEmpty.visibility = android.view.View.GONE
            findViewById<TextView>(R.id.apSsid).text = s.beniApSsid
            findViewById<TextView>(R.id.apPw).text = s.beniApPassword
            findViewById<MaterialButton>(R.id.copySsid).setOnClickListener { copy("Beni network", s.beniApSsid) }
            findViewById<MaterialButton>(R.id.copyPw).setOnClickListener { copy("Beni password", s.beniApPassword) }
        }

        // Away from home
        val store = PocketStore(this)
        val keyBox = findViewById<TextInputLayout>(R.id.claudeKeyBox)
        val key = findViewById<TextInputEditText>(R.id.claudeKey)
        val removeKey = findViewById<MaterialButton>(R.id.removeKey)
        fun showAway() {
            val st = findViewById<TextView>(R.id.awayStatus)
            val at = store.pairingSavedAt
            st.text = when {
                PocketPrep.ready(this) -> "Ready: Beni's pairing saved " +
                    (if (at > 0) DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date(at)) else "") +
                    ". Away mode connects straight to Beni over its hotspot, with Beni's gateway running on this phone."
                else -> "Not ready yet: open this app on your home Wi-Fi (or tap Refresh) so it can save Beni's pairing."
            }
            keyBox.placeholderText = when {
                !store.hasClaudeKey -> "Synced from home, or type one in"
                store.claudeKeyTyped -> "Typed in on this phone (type a new one to replace it)"
                else -> "Synced from the home gateway"
            }
            keyBox.helperText = when {
                !store.hasClaudeKey -> "Opening this app at home syncs the home gateway's key, or type one in. Stored encrypted on this phone."
                store.claudeKeyTyped -> "This key wins over the home gateway's. Remove it to go back to syncing. Stored encrypted on this phone."
                else -> "Kept in step with the home gateway's key. Type one in to use a different key. Stored encrypted on this phone."
            }
            removeKey.isEnabled = store.hasClaudeKey
        }
        showAway()
        removeKey.setOnClickListener {
            store.claudeKey = null
            key.setText("")
            showAway()
            Toast.makeText(this, "Claude key removed: the next sync from home brings the home gateway's back", Toast.LENGTH_LONG).show()
        }
        findViewById<MaterialButton>(R.id.refreshPairing).setOnClickListener { b ->
            b.isEnabled = false
            Thread {
                val r = PocketPrep.syncFromHome(applicationContext)
                runOnUiThread {
                    b.isEnabled = true
                    showAway()
                    val what = listOfNotNull("Beni's pairing".takeIf { r.pairing }, "the Claude key".takeIf { r.claudeKey })
                    Toast.makeText(this, if (what.isEmpty()) "Couldn't reach the home gateway" else "Saved ${what.joinToString(" and ")} for away mode",
                        Toast.LENGTH_SHORT).show()
                }
            }.start()
        }
        fun saveKey() {
            key.text?.toString()?.trim()?.takeIf { it.isNotEmpty() }?.let { store.claudeKey = it }
        }
        findViewById<MaterialButton>(R.id.startAway).setOnClickListener {
            saveKey()
            startActivity(Intent(this, MainActivity::class.java).setAction(MainActivity.ACTION_AWAY)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP))
            finish()
        }
        findViewById<MaterialButton>(R.id.startDemo).setOnClickListener {
            saveKey()
            startActivity(Intent(this, MainActivity::class.java).setAction(MainActivity.ACTION_DEMO)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP))
            finish()
        }

        findViewById<MaterialButton>(R.id.save).setOnClickListener {
            saveKey()
            s.gatewayUrl = url.text?.toString().orEmpty().ifBlank { Settings.DEFAULT_URL }
            s.homeSsid = ssid.text?.toString().orEmpty()
            s.homePsk = psk.text?.toString().orEmpty()
            Toast.makeText(this, "Saved", Toast.LENGTH_SHORT).show()
            finish()
        }
    }

    private fun copy(label: String, value: String) {
        val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        cm.setPrimaryClip(ClipData.newPlainText(label, value))
        Toast.makeText(this, "$label copied", Toast.LENGTH_SHORT).show()
    }
}
