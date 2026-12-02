package uk.co.jmuk.beni.onboarding

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

private fun hex(s: String): ByteArray = ByteArray(s.length / 2) { ((s[it * 2].digitToInt(16) shl 4) or s[it * 2 + 1].digitToInt(16)).toByte() }
private fun ByteArray.hex(): String = joinToString("") { "%02x".format(it) }

/** Vectors generated from the reference secure session (scripts/beni/genvectors.py). The Kotlin port must match
 *  these byte-for-byte, which proves it will interoperate with the real Beni. */
class SessionTest {
    private val appSeed = hex("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f")
    private val devSeed = hex("202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f")
    private val appPub = hex("8f40c5adb68f25624ae5b214ea767a6ec94d829d3d7b5e1ad1ba6f3e2138285f")
    private val devPub = hex("358072d6365880d1aeea329adf9121383851ed21a28e3b75e965d0d2cd166254")
    private val pairId = hex("0102030405060708090a0b0c0d0e0f10")
    private val reqId = 0x11223344L
    private val appNonce = hex("aa".repeat(32))
    private val devNonce = hex("bb".repeat(32))
    private val sid = hex("c1c2c3c4c5c6c7c8")
    private val keyFrame = hex("553c00550101010102030405060708090a0b0c0d0e0f10112233448f40c5adb68f25624ae5b214ea767a6ec94d829d3d7b5e1ad1ba6f3e2138285f24")
    private val helloFrame = hex("553c00550101040102030405060708090a0b0c0d0e0f1011223344" + "aa".repeat(32) + "78")
    private val k0 = hex("6b99ad9792e3c5c60bb09adf1639030a1681a75a53ee293e37bf1e6ac0ecc19b")
    private val k1 = hex("31f1fbce1e498bf9aa8e7238f790456e9a585290235fbb21a5b7338f9d1c8adf")
    private val th = hex("010a4afb1a1df962f680d4e5d11646b3aa276941e98589eff71eb7c7827b4bf5")
    private val confirm = hex("555c0455c1c2c3c4c5c6c7c800000000000000007debb22567dd9ad112ba60e325f9b404627fca26c46ad6ca55a9ffb20f46ae02f76e11d37b411e7e3d0ef70232ad5b3c71accb22279e5b1e394663005fccc49d16ceb64dced0fc32")
    private val biz50 = hex("55250450c1c2c3c4c5c6c7c800000000000000001c17d1407f6a38d8364f0fcf77040243bf")

    @Test fun crc8_matches() = assertEquals(0x6a, Proto.crc8(hex("55050055")))

    @Test fun x25519_public_keys_match() {
        assertArrayEquals(appPub, Crypto.x25519Pub(appSeed))
        assertArrayEquals(devPub, Crypto.x25519Pub(devSeed))
    }

    @Test fun control_frames_match() {
        assertEquals(keyFrame.hex(), Proto.v0Frame(Proto.CMD_SEC_APP, Proto.ctlEncode(Proto.T_KEY_APP, pairId, reqId, appPub)).hex())
        assertEquals(helloFrame.hex(), Proto.v0Frame(Proto.CMD_SEC_APP, Proto.ctlEncode(Proto.T_HELLO_APP, pairId, reqId, appNonce)).hex())
    }

    @Test fun key_schedule_matches() {
        val (dk0, dk1, dth) = derive(Proto.CH_BLE, appSeed, pairId, reqId, appPub, devPub, appNonce, devNonce, sid, devPub)
        assertEquals(k0.hex(), dk0.hex())
        assertEquals(k1.hex(), dk1.hex())
        assertEquals(th.hex(), dth.hex())
    }

    @Test fun secure_records_match() {
        assertEquals(confirm.hex(), SecureChannel(Proto.CH_BLE, 0, pairId, reqId, sid, th, k0, k1).frameConfirm().hex())
        assertEquals(biz50.hex(), SecureChannel(Proto.CH_BLE, 0, pairId, reqId, sid, th, k0, k1).frameBusiness(0x50, ByteArray(0)).hex())
    }

    /** End-to-end: a fresh app pairs with a Kotlin fake device and reads the SoftAP creds (0x50 -> 0x51). */
    @Test fun full_handshake_and_wifi_creds() {
        val app = AppHandshake()
        val dev = FakeDevice()
        val q = ArrayDeque<ByteArray>()
        q.add(app.start())
        while (q.isNotEmpty()) {
            for (r in dev.handle(q.removeFirst())) app.onFrame(r).out?.let { q.add(it) }
        }
        assertEquals("active", app.state)
        val resp = dev.handle(app.chan!!.frameBusiness(0x50, ByteArray(0)))
        val res = app.onFrame(resp[0])
        val (cmd, pt) = res.business!!
        assertEquals(0x51, cmd)
        val sl = pt[0].toInt() and 0xFF
        val ssid = String(pt.copyOfRange(1, 1 + sl))
        val pl = pt[1 + sl].toInt() and 0xFF
        val pw = String(pt.copyOfRange(2 + sl, 2 + sl + pl))
        assertEquals("Beni-TEST", ssid)
        assertEquals("passw0rd", pw)
    }

    /** Mirrors the reference FakeDevice: the robot side of the handshake, for the self-test. */
    private class FakeDevice {
        private val priv: ByteArray
        private val pub: ByteArray
        private var appPub: ByteArray = ByteArray(0)
        private var pairId: ByteArray = ByteArray(0)
        private var chan: SecureChannel? = null

        init { val kp = Crypto.x25519New(); priv = kp.first; pub = kp.second }

        fun handle(frame: ByteArray): List<ByteArray> {
            val f = Proto.v0Parse(frame)
            if (f.flag == Proto.FLAG_SECURE) {
                val c = chan!!
                if (f.cmd == Proto.CMD_SEC_APP) {                 // the app's confirm (type 6)
                    val ctl = Proto.ctlDecode(c.openFrame(frame).second)
                    assertTrue(ctl.typ == Proto.T_CONFIRM_APP && Crypto.ct(ctl.payload, c.th))
                    return listOf(c.frameConfirm())
                }
                val (cmd, _) = c.openFrame(frame)                 // a business request
                if (cmd == 0x50) {
                    val ssid = "Beni-TEST".toByteArray(); val pw = "passw0rd".toByteArray()
                    return listOf(c.frameBusiness(0x51, byteArrayOf(ssid.size.toByte()) + ssid + byteArrayOf(pw.size.toByte()) + pw))
                }
                return emptyList()
            }
            val ctl = Proto.ctlDecode(f.payload)
            return when (ctl.typ) {
                Proto.T_KEY_APP -> {
                    appPub = ctl.payload; pairId = ctl.pairId
                    listOf(
                        Proto.v0Frame(Proto.CMD_SEC_DEV, Proto.ctlEncode(Proto.T_STATUS, ctl.pairId, ctl.reqId, byteArrayOf(1))),
                        Proto.v0Frame(Proto.CMD_SEC_DEV, Proto.ctlEncode(Proto.T_KEY_DEV, ctl.pairId, ctl.reqId, pub)),
                    )
                }
                Proto.T_HELLO_APP -> {
                    val dn = Crypto.random(32); val s = Crypto.random(8)
                    val (dk0, dk1, dth) = derive(Proto.CH_BLE, priv, ctl.pairId, ctl.reqId, appPub, pub, ctl.payload, dn, s, appPub)
                    chan = SecureChannel(Proto.CH_BLE, 1, ctl.pairId, ctl.reqId, s, dth, dk0, dk1)
                    listOf(Proto.v0Frame(Proto.CMD_SEC_DEV, Proto.ctlEncode(Proto.T_HELLO_DEV, ctl.pairId, ctl.reqId, dn + s)))
                }
                else -> emptyList()
            }
        }
    }
}
