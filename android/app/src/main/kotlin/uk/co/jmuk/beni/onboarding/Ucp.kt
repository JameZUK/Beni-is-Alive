package uk.co.jmuk.beni.onboarding

/**
 * UCP (libmondo_native ucp_*): a KCP-lite reliable stream over UDP datagrams, ported from
 * scripts/beni/beni_ap_session.py. Client role only (the phone). Give it send(dgram) and push
 * inbound datagrams through onDgram(); ordered delivery of the reliable DDS substream (which carries
 * MZU/zenoh) goes to onStream, heartbeat bodies to onHb. Call tick() ~every 50-100 ms for retransmit
 * and the BAK keep-alive acks. ucpSegment/ucpParse are validated against ap_vectors.json.
 */
object Ucp {
    val UCP_SYNC = "ucp:sync".toByteArray()
    val UCP_ACK = "ucp:ack".toByteArray()
    val UCP_LEAVE = "ucp:leav".toByteArray()
    private const val SIG = 0x51
    private const val F_REL = 0x01; private const val F_CONST = 0x02; private const val F_HB = 0x10
    private const val SUB_DDS = 3
    const val FLAGS_DDS_REL = F_CONST or F_REL or (SUB_DDS shl 2) // 0x0F
    const val FLAGS_HB = F_CONST or F_HB                          // 0x12
    const val UCP_MSS = 1460
    const val UCP_RTO = 0.5

    fun u16lt(a: Int, b: Int) = ((a - b) and 0xFFFF) > 0x8000

    /** sig flags una(u16) sn(u16) len(u16) ts(u32) — all little-endian — then payload. */
    fun ucpSegment(payload: ByteArray, flags: Int, sn: Int, una: Int, ts: Long): ByteArray {
        val ln = 12 + payload.size
        return byteArrayOf(SIG.toByte(), flags.toByte()) + u16le(una and 0xFFFF) + u16le(sn and 0xFFFF) +
            u16le(ln) + u32le(ts) + payload
    }

    data class Seg(val flags: Int, val una: Int, val sn: Int, val body: ByteArray, val bak: Pair<Int, List<Int>>?)

    fun ucpParse(dgram: ByteArray): List<Seg> {
        val out = ArrayList<Seg>(); var i = 0
        while (i + 12 <= dgram.size) {
            val sig = dgram[i].toInt() and 0xFF
            val flags = dgram[i + 1].toInt() and 0xFF
            val una = u16(dgram, i + 2); val sn = u16(dgram, i + 4); val ln = u16(dgram, i + 6)
            if (sig != SIG || ln < 12 || i + ln > dgram.size) break
            var body = dgram.copyOfRange(i + 12, i + ln); var bak: Pair<Int, List<Int>>? = null
            if (flags and F_HB != 0 && ln > 23 && (body[body.size - 11].toInt() and 0xFF) == 5) {
                val base = u16(body, body.size - 10)
                val w1 = u32(body, body.size - 8); val w2 = u32(body, body.size - 4)
                val acked = ArrayList<Int>()
                for (b in 0 until 32) if ((w1 ushr b) and 1L != 0L) acked.add(base + 1 + b)
                for (b in 0 until 32) if ((w2 ushr b) and 1L != 0L) acked.add(base + 33 + b)
                bak = base to acked
                body = body.copyOfRange(0, body.size - 11)
            }
            out.add(Seg(flags, una, sn, body, bak))
            i += ln
        }
        return out
    }

    class Endpoint(
        private val send: (ByteArray) -> Unit,
        private val onStream: (ByteArray) -> Unit,
        private val onHb: ((ByteArray) -> Unit)? = null,
    ) {
        var connected = false; private set
        private var sndNxt = 0; private var rcvNxt = 0
        private val unacked = LinkedHashMap<Int, Pair<ByteArray, Double>>() // sn -> (chunk, lastTx s)
        private val rxHold = HashMap<Int, Pair<Int, ByteArray>>()            // sn -> (sub, body)
        private var needAck = false
        private var lastAck = 0.0

        private fun now() = System.nanoTime() / 1e9

        fun clientSync() = send(UCP_SYNC)

        fun onDgram(d: ByteArray) {
            if (d.contentEquals(UCP_LEAVE)) { connected = false; return }
            if (!connected) {
                if (d.size >= 7 && d.copyOfRange(0, 4).contentEquals("ucp:".toByteArray()) &&
                    d.copyOfRange(3, 7).contentEquals(":ack".toByteArray())) {
                    connected = true; sndNxt = 0; rcvNxt = 0
                }
                return
            }
            for (s in ucpParse(d)) {
                val una = s.una
                unacked.keys.filter { u16lt(it, una) }.toList().forEach { unacked.remove(it) }
                s.bak?.second?.forEach { unacked.remove(it and 0xFFFF) }
                if (s.flags and F_HB != 0) { if (s.body.isNotEmpty()) onHb?.invoke(s.body); continue }
                if (s.flags and F_REL == 0) { if (s.body.isNotEmpty() && (s.flags shr 2) and 3 == SUB_DDS) onStream(s.body); continue }
                val sub = (s.flags shr 2) and 3
                when {
                    s.sn == rcvNxt -> {
                        deliver(sub, s.body)
                        rcvNxt = (rcvNxt + 1) and 0xFFFF
                        while (rxHold.containsKey(rcvNxt)) { val (su, bo) = rxHold.remove(rcvNxt)!!; deliver(su, bo); rcvNxt = (rcvNxt + 1) and 0xFFFF }
                    }
                    u16lt(rcvNxt, s.sn) -> rxHold[s.sn] = sub to s.body
                    else -> {}
                }
                needAck = true
            }
        }

        private fun deliver(sub: Int, body: ByteArray) { if (body.isNotEmpty() && sub == SUB_DDS) onStream(body) }

        /** reliable, ordered; split at MSS (the far-side MZU parser is a stream parser). */
        fun write(data: ByteArray) {
            var i = 0
            while (i < data.size) {
                val chunk = data.copyOfRange(i, minOf(i + UCP_MSS, data.size))
                val sn = sndNxt; sndNxt = (sn + 1) and 0xFFFF
                unacked[sn] = chunk to now()
                send(ucpSegment(chunk, FLAGS_DDS_REL, sn, rcvNxt, stamp()))
                i += UCP_MSS
            }
            needAck = false
        }

        /** ack exactly as Beni does: an hb segment, sn 0, body 0xae + 11-byte BAK trailer. */
        fun ack() {
            send(ucpSegment(byteArrayOf(0xae.toByte()) + bakTrailer(), FLAGS_HB, 0, rcvNxt, stamp()))
            needAck = false; lastAck = now()
        }

        private fun bakTrailer(): ByteArray {
            var w1 = 0L; var w2 = 0L
            for (s in rxHold.keys) {
                val dd = (s - rcvNxt) and 0xFFFF
                if (dd in 1..32) w1 = w1 or (1L shl (dd - 1)) else if (dd in 33..64) w2 = w2 or (1L shl (dd - 33))
            }
            return byteArrayOf(5) + u16le(rcvNxt and 0xFFFF) + u32le(w1) + u32le(w2)
        }

        fun tick() {
            val t = now()
            for ((sn, ent) in unacked.toList()) {
                if (t - ent.second >= UCP_RTO) {
                    unacked[sn] = ent.first to t
                    send(ucpSegment(ent.first, FLAGS_DDS_REL, sn, rcvNxt, stamp()))
                }
            }
            val since = t - lastAck
            if ((needAck && since >= 0.02) || (connected && since >= 0.1)) ack()
        }

        fun leave() = send(UCP_LEAVE)
    }

    private fun stamp(): Long = (System.nanoTime() / 1000) and 0xFFFFFFFFL
    private fun u16le(v: Int) = byteArrayOf((v and 0xFF).toByte(), ((v shr 8) and 0xFF).toByte())
    private fun u32le(v: Long) = byteArrayOf((v and 0xFF).toByte(), ((v shr 8) and 0xFF).toByte(),
        ((v shr 16) and 0xFF).toByte(), ((v shr 24) and 0xFF).toByte())
    private fun u16(b: ByteArray, off: Int) = (b[off].toInt() and 0xFF) or ((b[off + 1].toInt() and 0xFF) shl 8)
    private fun u32(b: ByteArray, off: Int): Long = (b[off].toLong() and 0xFF) or ((b[off + 1].toLong() and 0xFF) shl 8) or
        ((b[off + 2].toLong() and 0xFF) shl 16) or ((b[off + 3].toLong() and 0xFF) shl 24)
}
