package uk.co.jmuk.beni.onboarding

import android.net.Network
import android.util.Log
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.security.SecureRandom

/**
 * Runs the full Wi-Fi provisioning on Beni's SoftAP, entirely on the phone (like the official app): opens a
 * UDP socket bound to Beni's AP, drives an [AppCore] through the UCP/zenoh/ch=2 handshake, then sends the
 * sealed wifi_connect -> provision_start -> provision_commit sequence. Blocking; call on a background thread.
 */
class Provisioner(private val idPriv: ByteArray, private val pairId: ByteArray, private val devicePub: ByteArray) {

    data class Result(val ok: Boolean, val message: String)

    fun provision(beniNet: Network, ssid: String, psk: String, security: Int, mqtt: String,
                  onLog: (String) -> Unit): Result {
        val sock = DatagramSocket()
        beniNet.bindSocket(sock)
        sock.connect(InetAddress.getByName(SoftAp.BENI_IP), SoftAp.UCP_PORT)
        sock.soTimeout = 50
        val uuid = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val core = AppCore({ d -> runCatching { sock.send(DatagramPacket(d, d.size)) } }, idPriv, pairId, devicePub)
        core.start()
        val buf = ByteArray(2048)
        val deadline = System.nanoTime() + 60_000_000_000L
        var phase = 0            // 0 wait-ready, 1 connect, 2 start, 3 commit, 4 done
        var seqN = 0L
        var result = Result(false, "timed out before Beni joined Wi-Fi")
        try {
            while (System.nanoTime() < deadline && phase < 4 && core.state != "closed") {
                try {
                    val p = DatagramPacket(buf, buf.size); sock.receive(p)
                    core.onDgram(buf.copyOf(p.length))
                } catch (_: java.net.SocketTimeoutException) {}
                core.tick()
                when (phase) {
                    0 -> if (core.state == "ready") {
                        onLog("secure session ready; sending wifi_connect")
                        seqN = core.request(Provision.P_CONNECT, Provision.nmWifiConnect(ssid.toByteArray(), psk.toByteArray(), security, uuid)); phase = 1
                    }
                    1 -> core.takeResponse(seqN)?.let { (_, d) ->
                        onLog(Provision.describeRsp(Provision.P_CONNECT, d))
                        if ((d[1] as? Long) == 0L) { seqN = core.request(Provision.P_START, Provision.nmProvisionStart(uuid, mqtt.toByteArray())); phase = 2 }
                        else { result = Result(false, "wifi_connect rejected: ${Provision.CONNECT_RESULT[(d[1] as? Long ?: -1).toInt()]}"); phase = 4 }
                    }
                    2 -> core.takeResponse(seqN)?.let { (_, d) ->
                        onLog(Provision.describeRsp(Provision.P_START, d))
                        if ((d[1] as? Long) == 0L) { seqN = core.request(Provision.P_COMMIT, Provision.nmProvisionCommit(uuid)); phase = 3 }
                        else { result = Result(false, "provision_start: ${Provision.PROVISION_RESULT[(d[1] as? Long ?: -1).toInt()]}"); phase = 4 }
                    }
                    3 -> core.takeResponse(seqN)?.let { (_, d) ->
                        onLog(Provision.describeRsp(Provision.P_COMMIT, d))
                        result = if ((d[1] as? Long) == 0L) Result(true, "Beni is joining the home Wi-Fi")
                        else Result(false, "provision_commit: ${Provision.PROVISION_RESULT[(d[1] as? Long ?: -1).toInt()]}")
                        phase = 4
                    }
                }
            }
        } catch (e: Exception) {
            Log.e(BleTransport.TAG, "prov: ${e.message}", e); result = Result(false, "error: ${e.message}")
        } finally {
            runCatching { core.close() }; runCatching { sock.close() }
        }
        return result
    }
}
