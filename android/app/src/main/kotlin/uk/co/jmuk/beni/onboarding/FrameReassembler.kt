package uk.co.jmuk.beni.onboarding

/**
 * Reassembles a byte stream of GATT notifications into whole ProtocolV0 frames. Mirrors the reference
 * Reassembler: a frame is `0x55 | len | …`, `len` is the whole-frame length. Junk before a 0x55 is dropped.
 */
class FrameReassembler {
    private var buf = ByteArray(0)

    fun feed(data: ByteArray): List<ByteArray> {
        buf += data
        val out = ArrayList<ByteArray>()
        while (buf.isNotEmpty()) {
            if ((buf[0].toInt() and 0xFF) != Proto.SOF) {
                buf = buf.copyOfRange(1, buf.size) // resync to the next start-of-frame
                continue
            }
            if (buf.size < 2) break
            val n = buf[1].toInt() and 0xFF
            if (n < 5 || buf.size < n) break
            out.add(buf.copyOfRange(0, n))
            buf = buf.copyOfRange(n, buf.size)
        }
        return out
    }

    fun reset() { buf = ByteArray(0) }
}
