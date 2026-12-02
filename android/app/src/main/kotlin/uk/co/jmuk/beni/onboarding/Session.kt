package uk.co.jmuk.beni.onboarding

import uk.co.jmuk.beni.onboarding.Proto.CH_BLE
import uk.co.jmuk.beni.onboarding.Proto.CMD_SEC_APP
import uk.co.jmuk.beni.onboarding.Proto.CMD_SEC_DEV
import uk.co.jmuk.beni.onboarding.Proto.DIR_APP
import uk.co.jmuk.beni.onboarding.Proto.FLAG_SECURE
import uk.co.jmuk.beni.onboarding.Proto.T_CONFIRM_APP
import uk.co.jmuk.beni.onboarding.Proto.T_CONFIRM_DEV
import uk.co.jmuk.beni.onboarding.Proto.T_ERROR
import uk.co.jmuk.beni.onboarding.Proto.T_HELLO_APP
import uk.co.jmuk.beni.onboarding.Proto.T_HELLO_DEV
import uk.co.jmuk.beni.onboarding.Proto.T_KEY_APP
import uk.co.jmuk.beni.onboarding.Proto.T_KEY_DEV
import uk.co.jmuk.beni.onboarding.Proto.T_STATUS

// label strings from the key schedule (0x13061a8): "MD-TS-HS\0", "MD-TS-KEY\0", "MD-TS-AAD\0"
private val L_HS = "MD-TS-HS".toByteArray() + 0
private val L_KEY = "MD-TS-KEY".toByteArray() + 0
private val L_AAD = "MD-TS-AAD".toByteArray() + 0

private fun transcript(ch: Int, pairId: ByteArray, reqId: Long, appPub: ByteArray, devPub: ByteArray,
                       appNonce: ByteArray, devNonce: ByteArray, sid: ByteArray): ByteArray =
    L_HS + byteArrayOf(1, 1, ch.toByte()) + pairId + Proto.u32be(reqId) + appPub + devPub + appNonce + devNonce + sid

/** X25519 ECDH -> HKDF-SHA256 -> the two directional AES-256-GCM keys and the transcript hash (confirm payload). */
fun derive(ch: Int, myPriv: ByteArray, pairId: ByteArray, reqId: Long, appPub: ByteArray, devPub: ByteArray,
           appNonce: ByteArray, devNonce: ByteArray, sid: ByteArray, peerPub: ByteArray): Triple<ByteArray, ByteArray, ByteArray> {
    val shared = Crypto.x25519Shared(myPriv, peerPub)
    require(shared.any { it.toInt() != 0 }) { "all-zero ECDH" }
    val salt = Crypto.sha256(appNonce + devNonce)
    val th = Crypto.sha256(transcript(ch, pairId, reqId, appPub, devPub, appNonce, devNonce, sid))
    val k0 = Crypto.hkdfSha256(shared, salt, L_KEY + byteArrayOf(1, 1, ch.toByte(), DIR_APP.toByte()) + th)
    val k1 = Crypto.hkdfSha256(shared, salt, L_KEY + byteArrayOf(1, 1, ch.toByte(), 1) + th)
    return Triple(k0, k1, th)
}

/** An authenticated-encryption channel (XNb), role 0 = app, 1 = device. */
class SecureChannel(
    val ch: Int, val role: Int, val pairId: ByteArray, val reqId: Long, val sessionId: ByteArray,
    val th: ByteArray, private val kApp: ByteArray, private val kDev: ByteArray,
) {
    private var txSeq = 0L
    private val rxSeen = HashSet<Long>()
    private fun key(d: Int) = if (d == DIR_APP) kApp else kDev
    private fun nonce(seq: Long) = ByteArray(8) + Proto.u32be(seq)
    private fun aadPrefix(d: Int, sid: ByteArray, seq: Long) =
        L_AAD + byteArrayOf(1, 1, ch.toByte(), d.toByte(), 1) + sid + Proto.u64be(seq)

    fun seal(plain: ByteArray, v0hdr: ByteArray): ByteArray {
        val d = role
        val seq = txSeq++
        val aad = aadPrefix(d, sessionId, seq) + v0hdr
        val ct = Crypto.aesGcmSeal(key(d), nonce(seq), plain, aad)
        return sessionId + Proto.u64be(seq) + ct
    }

    fun open(rec: ByteArray, v0hdr: ByteArray): ByteArray {
        val d = 1 - role
        val sid = rec.copyOfRange(0, 8)
        val seq = Proto.u64(rec, 8)
        require(Crypto.ct(sid, sessionId) && seq !in rxSeen) { "session id / replay" }
        val aad = aadPrefix(d, sid, seq) + v0hdr
        val pt = Crypto.aesGcmOpen(key(d), nonce(seq), rec.copyOfRange(16, rec.size), aad)
        rxSeen.add(seq)
        return pt
    }

    fun frameBusiness(cmd: Int, plain: ByteArray): ByteArray =
        Proto.v0Frame(cmd, seal(plain, Proto.v0SecureHeader(cmd, plain.size)), secure = true)

    fun frameConfirm(): ByteArray {
        val (typ, cmd) = if (role == 0) T_CONFIRM_APP to CMD_SEC_APP else T_CONFIRM_DEV to CMD_SEC_DEV
        val msg = Proto.ctlEncode(typ, pairId, reqId, th)
        return Proto.v0Frame(cmd, seal(msg, Proto.v0SecureHeader(cmd, msg.size)), secure = true)
    }

    fun openFrame(frame: ByteArray): Pair<Int, ByteArray> {
        val f = Proto.v0Parse(frame)
        require(f.flag == FLAG_SECURE) { "not a secure frame" }
        return f.cmd to open(f.payload, frame.copyOfRange(0, 4))
    }
}

/** What onFrame reports: an event name, optional bytes to write back, and (after ready) a decrypted business msg. */
class HsResult(val event: String, val out: ByteArray? = null, val business: Pair<Int, ByteArray>? = null)

/**
 * App-side pairing state machine (mirror of _fzb). Persist the identity key and the pair row
 * {pairId, devicePub} so a later run starts at HELLO (no power-press).
 */
class AppHandshake(
    idPriv: ByteArray? = null,
    pairId: ByteArray? = null,
    var devicePub: ByteArray? = null,
    private val ch: Int = CH_BLE,
) {
    val priv: ByteArray
    val pub: ByteArray
    val pairId: ByteArray
    var reqId: Long = 0
    var state: String = "idle"
    var chan: SecureChannel? = null
    private var appNonce: ByteArray = ByteArray(0)

    init {
        if (idPriv != null) { priv = idPriv; pub = Crypto.x25519Pub(idPriv) }
        else { val kp = Crypto.x25519New(); priv = kp.first; pub = kp.second }
        this.pairId = pairId ?: Crypto.random(16).also { if (it.all { b -> b.toInt() == 0 }) it[0] = 1 }
    }

    private fun newReqId(): Long {
        while (true) {
            val r = Proto.u32(Crypto.random(4), 0)
            if (r != 0L && r != reqId) return r
        }
    }

    fun start(): ByteArray = if (devicePub == null) key() else hello()

    private fun key(): ByteArray {
        state = "key"; reqId = newReqId()
        return Proto.v0Frame(CMD_SEC_APP, Proto.ctlEncode(T_KEY_APP, pairId, reqId, pub))
    }
    private fun hello(): ByteArray {
        state = "hello"; reqId = newReqId(); appNonce = Crypto.random(32)
        return Proto.v0Frame(CMD_SEC_APP, Proto.ctlEncode(T_HELLO_APP, pairId, reqId, appNonce))
    }

    fun onFrame(frame: ByteArray): HsResult {
        val f = Proto.v0Parse(frame)
        if (f.cmd != CMD_SEC_DEV) {
            val c = chan
            if (f.flag == FLAG_SECURE && c != null) return HsResult("business", business = c.openFrame(frame))
            return HsResult("ignored(plaintext non-0x56)")
        }
        if (f.flag == FLAG_SECURE) {                      // encrypted type 7 (ready)
            val c = chan ?: return HsResult("secure-before-ready")
            val msg = c.openFrame(frame).second
            val ctl = Proto.ctlDecode(msg)
            val ok = ctl.typ == T_CONFIRM_DEV && ctl.reqId == c.reqId &&
                Crypto.ct(ctl.pairId, pairId) && Crypto.ct(ctl.payload, c.th)
            state = if (ok) "active" else "failed"
            return HsResult(if (ok) "ready" else "confirm-mismatch")
        }
        val ctl = Proto.ctlDecode(f.payload)
        if (ctl.reqId != reqId || !Crypto.ct(ctl.pairId, pairId)) return HsResult("ignored(stale reqId/pairId)")
        when (ctl.typ) {
            T_ERROR -> {
                val code = ((ctl.payload[0].toInt() and 0xFF) shl 8) or (ctl.payload[1].toInt() and 0xFF)
                if (code == 3 && state == "hello" && ch == CH_BLE) return HsResult("error3->rekey", out = key())
                return HsResult("error:$code")
            }
            T_STATUS -> {
                val v = ctl.payload[0].toInt() and 0xFF
                if (v == 1 && state == "hello") return HsResult("pending->rekey", out = key())
                return HsResult("status:$v")             // v==1 in "key" state = waiting for the power-press
            }
            T_KEY_DEV -> if (state == "key") { devicePub = ctl.payload; return HsResult("approved", out = hello()) }
            T_HELLO_DEV -> if (state == "hello") {
                val devNonce = ctl.payload.copyOfRange(0, 32)
                val sid = ctl.payload.copyOfRange(32, ctl.payload.size)
                val (k0, k1, th) = derive(ch, priv, pairId, reqId, pub, devicePub!!, appNonce, devNonce, sid, devicePub!!)
                chan = SecureChannel(ch, 0, pairId, reqId, sid, th, k0, k1)
                state = "ready"
                return HsResult("derived", out = chan!!.frameConfirm())   // resend every 2 s until type 7
            }
        }
        return HsResult("unexpected type ${ctl.typ} in $state")
    }
}
