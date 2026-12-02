package uk.co.jmuk.beni.onboarding

/**
 * ProtocolV0 framing and the security-control messages, ported byte-for-byte from the reference model
 * app/gateway/beni/secure_session.py (itself reconstructed from libapp.so). Pure bytes, no Android deps,
 * so it unit-tests on the JVM.
 *
 *   V0 frame:  55 | len | flag | cmd | payload | crc8      (len = whole-frame length; crc8 poly 0x2F init 0x99)
 *   flag 0x00 = plaintext, 0x04 = AES-GCM record; cmd 0x55 = app->device, 0x56 = device->app.
 */
object Proto {
    const val SOF = 0x55
    const val FLAG_PLAIN = 0x00
    const val FLAG_SECURE = 0x04
    const val CMD_SEC_APP = 0x55
    const val CMD_SEC_DEV = 0x56
    const val CH_BLE = 1
    const val CH_ZENOH = 2
    const val DIR_APP = 0
    const val DIR_DEV = 1

    // security-control message types, and their fixed payload lengths
    const val T_KEY_APP = 1
    const val T_KEY_DEV = 2
    const val T_STATUS = 3
    const val T_HELLO_APP = 4
    const val T_HELLO_DEV = 5
    const val T_CONFIRM_APP = 6
    const val T_CONFIRM_DEV = 7
    const val T_ERROR = 0x7F
    val PLEN = mapOf(1 to 32, 2 to 32, 3 to 1, 4 to 32, 5 to 40, 6 to 32, 7 to 32, 0x7F to 2)

    private val CRC_TBL = IntArray(256).also { t ->
        for (i in 0..255) {
            var c = i
            repeat(8) { c = if (c and 0x80 != 0) ((c shl 1) xor 0x2F) and 0xFF else (c shl 1) and 0xFF }
            t[i] = c
        }
    }

    fun crc8(data: ByteArray, len: Int = data.size, init: Int = 0x99): Int {
        var c = init
        for (i in 0 until len) c = CRC_TBL[(c xor (data[i].toInt() and 0xFF)) and 0xFF]
        return c
    }

    fun v0Frame(cmd: Int, payload: ByteArray, secure: Boolean = false): ByteArray {
        val n = payload.size + 5
        require(n <= 255) { "V0 frame too long" }
        val head = byteArrayOf(SOF.toByte(), n.toByte(), (if (secure) FLAG_SECURE else FLAG_PLAIN).toByte(), cmd.toByte()) + payload
        return head + byteArrayOf(crc8(head).toByte())
    }

    class Frame(val cmd: Int, val flag: Int, val payload: ByteArray)

    fun v0Parse(buf: ByteArray): Frame {
        require(buf.size >= 5 && (buf[0].toInt() and 0xFF) == SOF && (buf[1].toInt() and 0xFF) == buf.size) { "bad V0 frame" }
        require(crc8(buf, buf.size - 1) == (buf[buf.size - 1].toInt() and 0xFF)) { "crc" }
        return Frame(buf[3].toInt() and 0xFF, buf[2].toInt() and 0xFF, buf.copyOfRange(4, buf.size - 1))
    }

    /** 4-byte header of a secure frame; also the AEAD AAD suffix on BLE. */
    fun v0SecureHeader(cmd: Int, plainLen: Int): ByteArray {
        require(cmd in 0..0xFF && plainLen in 0..0xDA) { "V0 secure frame out of range" }
        return byteArrayOf(SOF.toByte(), (plainLen + 37).toByte(), FLAG_SECURE.toByte(), cmd.toByte())
    }

    fun ctlEncode(typ: Int, pairId: ByteArray, reqId: Long, payload: ByteArray): ByteArray {
        require(PLEN[typ] == payload.size) { "unknown control type / length" }
        require(pairId.size == 16 && pairId.any { it.toInt() != 0 } && reqId in 1..0xFFFFFFFFL) { "invalid pair/req id" }
        return byteArrayOf(1, 1, typ.toByte()) + pairId + u32be(reqId) + payload
    }

    class Ctl(val typ: Int, val pairId: ByteArray, val reqId: Long, val payload: ByteArray)

    fun ctlDecode(b: ByteArray): Ctl {
        require(b.size in 23..63 && b[0].toInt() == 1 && b[1].toInt() == 1) { "invalid control header" }
        val typ = b[2].toInt() and 0xFF
        val plen = PLEN[typ] ?: throw IllegalArgumentException("unknown control type")
        require(b.size == 23 + plen) { "invalid control length" }
        return Ctl(typ, b.copyOfRange(3, 19), u32(b, 19), b.copyOfRange(23, b.size))
    }

    // big-endian helpers
    fun u32be(v: Long) = byteArrayOf((v ushr 24).toByte(), (v ushr 16).toByte(), (v ushr 8).toByte(), v.toByte())
    fun u64be(v: Long): ByteArray {
        val o = ByteArray(8)
        for (i in 0..7) o[i] = (v ushr (56 - i * 8)).toByte()
        return o
    }
    fun u32(b: ByteArray, off: Int): Long =
        ((b[off].toLong() and 0xFF) shl 24) or ((b[off + 1].toLong() and 0xFF) shl 16) or
            ((b[off + 2].toLong() and 0xFF) shl 8) or (b[off + 3].toLong() and 0xFF)
    fun u64(b: ByteArray, off: Int): Long {
        var v = 0L
        for (i in 0..7) v = (v shl 8) or (b[off + i].toLong() and 0xFF)
        return v
    }
}
