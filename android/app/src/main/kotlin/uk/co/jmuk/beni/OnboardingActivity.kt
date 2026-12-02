package uk.co.jmuk.beni

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.google.android.material.appbar.MaterialToolbar
import com.google.android.material.button.MaterialButton
import com.google.android.material.progressindicator.CircularProgressIndicator
import kotlinx.coroutines.launch
import uk.co.jmuk.beni.onboarding.Onboarding

/** The onboarding flow: pair with Beni over BLE, read its hotspot creds, join it, relay provisioning. */
class OnboardingActivity : ComponentActivity() {

    private lateinit var status: TextView
    private lateinit var detail: TextView
    private lateinit var spinner: CircularProgressIndicator
    private lateinit var action: MaterialButton
    private var onboarding: Onboarding? = null
    private var done = false

    private val permissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { grants ->
        if (grants.values.all { it }) begin() else status.text = "Bluetooth & location permission is needed to find Beni."
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_onboarding)
        findViewById<MaterialToolbar>(R.id.toolbar).setNavigationOnClickListener { finish() }
        status = findViewById(R.id.status)
        detail = findViewById(R.id.detail)
        spinner = findViewById(R.id.spinner)
        action = findViewById(R.id.action)
        action.setOnClickListener { if (done) finish() else ensurePermissionsThenBegin() }
        if (reconnect) {
            findViewById<MaterialToolbar>(R.id.toolbar).title = "Reconnect Beni"
            if (savedInstanceState == null) ensurePermissionsThenBegin()   // asked for from the app: start now
        }
    }

    /** Started by "Reconnect Beni with this phone": claims the gateway's lease and runs straight away. */
    private val reconnect get() = intent.getBooleanExtra(EXTRA_RECONNECT, false)

    private fun neededPermissions(): Array<String> =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S)
            arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)
        else
            arrayOf(Manifest.permission.ACCESS_FINE_LOCATION)

    private fun ensurePermissionsThenBegin() {
        val missing = neededPermissions().filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isEmpty()) begin() else permissions.launch(missing.toTypedArray())
    }

    private fun begin() {
        action.visibility = View.GONE
        spinner.visibility = View.VISIBLE
        val ob = Onboarding(applicationContext, Settings(this))
        onboarding = ob
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                ob.progress.collect { render(it) }
            }
        }
        ob.start(lifecycleScope, reconnect)
    }

    private fun render(p: Onboarding.Progress) = when (p) {
        is Onboarding.Progress.Idle -> set("Put Beni next to your phone and tap Start.", null, false)
        is Onboarding.Progress.Scanning -> set("Looking for Beni…", "Make sure Beni is switched on.", true)
        is Onboarding.Progress.Connecting -> set("Connecting to Beni…", null, true)
        is Onboarding.Progress.Pairing -> set("Pairing…", "Setting up a secure link with Beni.", true)
        is Onboarding.Progress.PressPower -> set("Press and hold Beni's power button for ~2 seconds", "This lets Beni approve the pairing.", true)
        is Onboarding.Progress.GotCreds -> set("Paired with Beni", "Found its hotspot (${p.ssid}). Joining it…", true)
        is Onboarding.Progress.JoiningAp -> set("Joining Beni's hotspot…", null, true)
        is Onboarding.Progress.Provisioning -> set("Almost there", "Putting Beni on your home Wi-Fi…", true)
        is Onboarding.Progress.Done -> { done = true; spinner.visibility = View.GONE; action.visibility = View.VISIBLE; action.text = "Done"; set("Beni is on your Wi-Fi 🎉", p.message, false) }
        is Onboarding.Progress.Error -> { done = false; spinner.visibility = View.GONE; action.visibility = View.VISIBLE; action.text = "Try again"; set("Something went wrong", p.message, false) }
    }

    private fun set(title: String, sub: String?, busy: Boolean) {
        status.text = title
        detail.visibility = if (sub == null) View.GONE else View.VISIBLE
        sub?.let { detail.text = it }
        spinner.visibility = if (busy) View.VISIBLE else View.GONE
    }

    override fun onDestroy() {
        onboarding?.cancel()
        super.onDestroy()
    }

    companion object {
        const val EXTRA_RECONNECT = "reconnect"
    }
}
