package uk.co.jmuk.beni.onboarding

/**
 * Minimal zenoh 1.x codec + the MZU framing (zenoh-over-UCP) that Beni speaks on its SoftAP, ported
 * byte-for-byte from scripts/beni/beni_ap_session.py. Pure functions (no I/O); validated against
 * ap_vectors.json in ProvisionTest. The reliable transport that carries these bytes is [UcpEndpoint];
 * the session state machine that drives them is [AppCore].
 */
object Zenoh {
    // ---- MZU framing (zenoh over UCP)
    const val MZ_OPEN = 1; const val MZ_READY = 2; const val MZ_CLOSE = 3; const val MZ_DATA = 4
    private val MZ_MAGIC = mapOf(1 to 0xA4, 2 to 0xA5, 3 to 0xA6)

    fun mzCtl(t: Int, gen: Long): ByteArray = byteArrayOf(MZ_MAGIC.getValue(t).toByte()) + u32be(gen)

    /** a7 | gen16 BE | u16 LE len | batch */
    fun mzData(gen: Long, batch: ByteArray): ByteArray {
        require(batch.isNotEmpty() && batch.size <= 0xFFFE)
        return byteArrayOf(0xA7.toByte()) + u16be(gen.toInt() and 0xFFFF) + u16le(batch.size) + batch
    }

    /** Byte-stream parser: feed() accumulates and yields (type, value, batch-or-null). */
    class MzParser {
        private var buf = ByteArray(0)
        fun feed(data: ByteArray): List<Triple<Int, Long, ByteArray?>> {
            buf += data
            val out = ArrayList<Triple<Int, Long, ByteArray?>>()
            while (buf.isNotEmpty()) {
                val mg = buf[0].toInt() and 0xFF
                if (mg == 0xA4 || mg == 0xA5 || mg == 0xA6) {
                    if (buf.size < 5) break
                    out.add(Triple(mg - 0xA3, u32From(buf, 1), null))
                    buf = buf.copyOfRange(5, buf.size)
                } else if (mg == 0xA7) {
                    if (buf.size < 5) break
                    val gen16 = ((buf[1].toInt() and 0xFF) shl 8) or (buf[2].toInt() and 0xFF)
                    val ln = (buf[3].toInt() and 0xFF) or ((buf[4].toInt() and 0xFF) shl 8)
                    if (ln == 0xFFFF) throw IllegalStateException("MZU bad length")
                    if (buf.size < 5 + ln) break
                    out.add(Triple(MZ_DATA, gen16.toLong(), buf.copyOfRange(5, 5 + ln)))
                    buf = buf.copyOfRange(5 + ln, buf.size)
                } else throw IllegalStateException("MZU bad magic %02x".format(mg))
            }
            return out
        }
    }

    // ---- zenoh 1.x codec
    private const val Z_PROTO = 0x09
    private const val T_INIT = 0x01; private const val T_OPEN = 0x02; private const val T_CLOSE = 0x03
    private const val T_KEEPALIVE = 0x04; private const val T_FRAME = 0x05
    private const val N_PUSH = 0x1D; private const val N_DECLARE = 0x1E
    private const val D_KEYEXPR = 0x00; private const val D_SUBSCRIBER = 0x02
    private const val PB_PUT = 0x01
    const val ENC_APP_PROTOBUF = 13
    private const val FA = 0x20; private const val FS = 0x40; private const val FZ = 0x80
    const val WAI_CLIENT = 2

    fun zint(n0: Long): ByteArray {
        var n = n0
        val out = ArrayList<Byte>()
        while (true) {
            val b = (n and 0x7F).toInt()
            n = n ushr 7
            if (n != 0L) out.add((b or 0x80).toByte()) else { out.add(b.toByte()); break }
        }
        return out.toByteArray()
    }

    fun zbytes(b: ByteArray): ByteArray = zint(b.size.toLong()) + b

    fun zInit(zid: ByteArray, wai: Int, batch: Int): ByteArray {
        val hdr = T_INIT or FS // InitSyn with batch, no ack
        return byteArrayOf(hdr.toByte(), Z_PROTO.toByte(), (((zid.size - 1) shl 4) or wai).toByte()) + zid +
            byteArrayOf(0x0A) + u16le(batch)
    }

    fun zOpen(leaseMs: Long, isn: Long, cookie: ByteArray = ByteArray(0)): ByteArray =
        byteArrayOf(T_OPEN.toByte()) + zint(leaseMs) + zint(isn) + zbytes(cookie)

    fun zKeepalive(): ByteArray = byteArrayOf(T_KEEPALIVE.toByte())
    fun zClose(reason: Int = 0): ByteArray = byteArrayOf((T_CLOSE or FA).toByte(), reason.toByte())
    fun zFrame(sn: Long, msgs: ByteArray): ByteArray = byteArrayOf((T_FRAME or FA).toByte()) + zint(sn) + msgs

    fun nDeclareSubscriber(subId: Long, key: String): ByteArray =
        byteArrayOf(N_DECLARE.toByte(), (D_SUBSCRIBER or FA).toByte()) + zint(subId) + zint(0) + zbytes(key.toByteArray())

    fun nPut(key: String, payload: ByteArray, encId: Int = ENC_APP_PROTOBUF): ByteArray =
        byteArrayOf((N_PUSH or FA).toByte()) + zint(0) + zbytes(key.toByteArray()) +
            byteArrayOf((PB_PUT or 0x40).toByte()) + zint((encId shl 1).toLong()) + zbytes(payload)

    // ---- decode
    sealed class ZMsg {
        data class Init(val ack: Boolean, val zid: ByteArray, val batch: Int, val cookie: ByteArray) : ZMsg()
        data class Open(val ack: Boolean, val leaseMs: Long, val isn: Long, val cookie: ByteArray) : ZMsg()
        data object Keepalive : ZMsg()
        data class Close(val reason: Int) : ZMsg()
        data class Frame(val sn: Long, val reliable: Boolean) : ZMsg()
        data class Put(val key: String, val enc: Int, val payload: ByteArray) : ZMsg()
        data class DeclSub(val key: String) : ZMsg()
        data class Other(val id: Int) : ZMsg()
    }

    private class ZR(val b: ByteArray, var p: Int = 0) {
        fun more() = p < b.size
        fun u8(): Int { val v = b[p].toInt() and 0xFF; p++; return v }
        fun zint(): Long { var v = 0L; var s = 0; while (true) { val c = u8(); v = v or ((c.toLong() and 0x7F) shl s); s += 7; if (c and 0x80 == 0) return v } }
        fun raw(n: Int): ByteArray { val v = b.copyOfRange(p, p + n); p += n; return v }
        fun zbytes(): ByteArray = raw(zint().toInt())
        fun exts() { while (true) { if (!more()) return; val h = u8(); when ((h shr 5) and 3) { 1 -> zint(); 2 -> zbytes() }; if (h and 0x80 == 0) return } }
    }

    private fun wireExpr(r: ZR, h: Int, keymap: MutableMap<Int, String>): String {
        val scope = r.zint().toInt()
        val suffix = if (h and FA != 0) String(r.zbytes()) else ""
        return if (scope != 0) (keymap[scope] ?: "") + suffix else suffix
    }

    /** Parse one MZU batch into zenoh messages, mutating keymap with any keyexpr declarations. */
    fun parseBatch(batch: ByteArray, keymap: MutableMap<Int, String>): List<ZMsg> {
        val r = ZR(batch); val out = ArrayList<ZMsg>()
        while (r.more()) {
            val h = r.u8(); val mid = h and 0x1F
            when (mid) {
                T_INIT -> {
                    val ver = r.u8(); val cb = r.u8(); val zid = r.raw((cb shr 4) + 1)
                    var batchSz = 65535; var cookie = ByteArray(0)
                    if (h and FS != 0) { r.u8(); batchSz = (r.raw(2).let { (it[0].toInt() and 0xFF) or ((it[1].toInt() and 0xFF) shl 8) }) }
                    if (h and FA != 0) cookie = r.zbytes()
                    if (h and FZ != 0) r.exts()
                    out.add(ZMsg.Init(h and FA != 0, zid, batchSz, cookie))
                }
                T_OPEN -> {
                    val lease = r.zint(); val isn = r.zint()
                    val leaseMs = lease * (if (h and FS != 0) 1000 else 1)
                    var cookie = ByteArray(0)
                    if (h and FA == 0) cookie = r.zbytes()
                    if (h and FZ != 0) r.exts()
                    out.add(ZMsg.Open(h and FA != 0, leaseMs, isn, cookie))
                }
                T_KEEPALIVE -> { if (h and FZ != 0) r.exts(); out.add(ZMsg.Keepalive) }
                T_CLOSE -> out.add(ZMsg.Close(r.u8()))
                T_FRAME -> {
                    val sn = r.zint(); if (h and FZ != 0) r.exts()
                    out.add(ZMsg.Frame(sn, h and FA != 0))
                    parseNet(r, keymap, out)
                }
                else -> { out.add(ZMsg.Other(mid)); break }
            }
        }
        return out
    }

    private fun parseNet(r: ZR, keymap: MutableMap<Int, String>, out: ArrayList<ZMsg>) {
        while (r.more()) {
            val h = r.u8(); val mid = h and 0x1F
            when (mid) {
                N_PUSH -> {
                    val key = wireExpr(r, h, keymap)
                    if (h and FZ != 0) r.exts()
                    val bh = r.u8()
                    if (bh and 0x1F != PB_PUT) { out.add(ZMsg.Other(bh)); break }
                    if (bh and 0x20 != 0) { r.zint(); r.zbytes() }
                    var enc = 0
                    if (bh and 0x40 != 0) { val e = r.zint(); enc = (e shr 1).toInt(); if (e and 1L != 0L) r.zbytes() }
                    if (bh and FZ != 0) r.exts()
                    out.add(ZMsg.Put(key, enc, r.zbytes()))
                }
                N_DECLARE -> {
                    if (h and FA != 0) r.zint()
                    if (h and FZ != 0) r.exts()
                    val dh = r.u8(); val did = dh and 0x1F
                    when (did) {
                        D_KEYEXPR -> { val eid = r.zint().toInt(); keymap[eid] = wireExpr(r, dh, keymap) }
                        D_SUBSCRIBER -> { r.zint(); out.add(ZMsg.DeclSub(wireExpr(r, dh, keymap))) }
                        else -> { out.add(ZMsg.Other(did)); return }
                    }
                    if (dh and FZ != 0) r.exts()
                }
                else -> { out.add(ZMsg.Other(mid)); break }
            }
        }
    }

    // ---- little-endian / big-endian helpers (zenoh uses LE for batch, BE for MZU gen)
    private fun u16le(v: Int) = byteArrayOf((v and 0xFF).toByte(), ((v shr 8) and 0xFF).toByte())
    private fun u16be(v: Int) = byteArrayOf(((v shr 8) and 0xFF).toByte(), (v and 0xFF).toByte())
    private fun u32be(v: Long) = byteArrayOf((v ushr 24).toByte(), (v ushr 16).toByte(), (v ushr 8).toByte(), v.toByte())
    private fun u32From(b: ByteArray, off: Int): Long =
        ((b[off].toLong() and 0xFF) shl 24) or ((b[off + 1].toLong() and 0xFF) shl 16) or
            ((b[off + 2].toLong() and 0xFF) shl 8) or (b[off + 3].toLong() and 0xFF)
}
