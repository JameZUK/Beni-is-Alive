package uk.co.jmuk.beni.onboarding

/**
 * The ch=2 security envelope, the md.protocol protobufs, and the nm_* provisioning request builders,
 * ported byte-for-byte from scripts/beni/beni_ap_session.py. Pure functions; validated against
 * ap_vectors.json. The secure session itself reuses [SecureChannel]/[derive] with CH_ZENOH and the
 * topic-based AAD ([aadSuffix]).
 */
object Provision {
    const val TOPIC_SEC_APP = "app/security/session"
    const val TOPIC_SEC_DEV = "device/security/session"
    private val ENCODING = "application/protobuf".toByteArray()

    const val P_CONNECT = "/cmd/nm/wifi_connect"
    const val P_START = "/cmd/nm/wifi_provision_start"
    const val P_COMMIT = "/cmd/nm/wifi_provision_commit"
    const val P_RESULT = "/cmd/nm/wifi_provision_result"
    const val TRIGGER_SOURCE_APP = 2

    val SECURITY = mapOf("open" to 0, "wep" to 1, "wpa" to 2, "wpa2" to 3, "wpa3" to 4, "wpa2wpa3" to 5)
    val CONNECT_RESULT = mapOf(0 to "ok", 1 to "busy", 2 to "invalidArg")
    val PROVISION_RESULT = mapOf(0 to "ok", 1 to "busy", 2 to "noCredential", 3 to "schedFail", 4 to "uuidMismatch")
    val PROVISION_STATE = mapOf(0 to "idle", 1 to "pending", 2 to "running", 3 to "success", 4 to "failed")
    val FAIL_REASON = mapOf(0 to "ok", 1 to "busy", 2 to "invalidArg", 3 to "ifaceFail", 4 to "modeFail",
        5 to "confFail", 6 to "supplicantFail", 7 to "assocTimeout", 8 to "dhcpTimeout", 9 to "interrupted",
        10 to "wrongKey", 11 to "assocReject", 12 to "apNotFound", 13 to "cloudUnconfirmed")

    // ---- security envelope (ch=2)
    private fun lp16(b: ByteArray): ByteArray {
        require(b.isNotEmpty() && b.size <= 0xFFFF)
        return byteArrayOf(((b.size shr 8) and 0xFF).toByte(), (b.size and 0xFF).toByte()) + b
    }

    /** AAD suffix for ch=2: u16be|topic| topic u16be|enc| encoding. */
    fun aadSuffix(topic: String): ByteArray = lp16(topic.toByteArray()) + lp16(ENCODING)

    fun envCtl(ctl: ByteArray): ByteArray = byteArrayOf(0x2a) + Zenoh.zint(ctl.size.toLong()) + ctl
    fun envSealed(record: ByteArray): ByteArray =
        byteArrayOf(0x18, 0x01, 0x22) + Zenoh.zint(record.size.toLong()) + record

    /** -> Pair(kind, bytes): "sealed"+record or "ctl"+ctl. */
    fun envParse(p: ByteArray): Pair<String, ByteArray> {
        var i = 0; var ver: Int? = null; var rec: ByteArray? = null; var ctl: ByteArray? = null
        fun u8(): Int { val v = p[i].toInt() and 0xFF; i++; return v }
        fun zint(): Long { var v = 0L; var s = 0; while (true) { val c = u8(); v = v or ((c.toLong() and 0x7F) shl s); s += 7; if (c and 0x80 == 0) return v } }
        while (i < p.size) {
            when (val t = u8()) {
                0x18 -> { ver = u8(); require(ver == 1) { "envelope version" } }
                0x22, 0x2a -> { val n = zint().toInt(); val v = p.copyOfRange(i, i + n); i += n; if (t == 0x22) rec = v else ctl = v }
                else -> throw IllegalStateException("envelope tag %02x".format(t))
            }
        }
        if (rec != null && ver == 1 && ctl == null) return "sealed" to rec
        if (ctl != null && rec == null && ver == null) return "ctl" to ctl
        throw IllegalStateException("bad envelope")
    }

    // ---- protobuf (nanopb-style)
    private fun pbKey(tag: Int, wt: Int) = Zenoh.zint((tag.toLong() shl 3) or wt.toLong())
    fun pbU32(tag: Int, v: Long) = pbKey(tag, 0) + Zenoh.zint(v)
    fun pbBytes(tag: Int, b: ByteArray) = pbKey(tag, 2) + Zenoh.zint(b.size.toLong()) + b

    /** -> tag -> list of entries (Long for varint/fixed, ByteArray for length-delimited). */
    fun pbDecode(b: ByteArray): Map<Int, List<Any>> {
        var i = 0; val out = HashMap<Int, MutableList<Any>>()
        fun u8(): Int { val v = b[i].toInt() and 0xFF; i++; return v }
        fun zint(): Long { var v = 0L; var s = 0; while (true) { val c = u8(); v = v or ((c.toLong() and 0x7F) shl s); s += 7; if (c and 0x80 == 0) return v } }
        while (i < b.size) {
            val k = zint(); val tag = (k shr 3).toInt(); val wt = (k and 7).toInt()
            val v: Any = when (wt) {
                0 -> zint()
                2 -> { val n = zint().toInt(); val r = b.copyOfRange(i, i + n); i += n; r }
                1 -> { val r = b.copyOfRange(i, i + 8); i += 8; r }
                5 -> { val r = b.copyOfRange(i, i + 4); i += 4; r }
                else -> throw IllegalStateException("wire type $wt")
            }
            out.getOrPut(tag) { ArrayList() }.add(v)
        }
        return out
    }

    fun reqTopic(path: String) = "app$path" + "_req"
    fun rspTopic(path: String) = "device$path" + "_rsp"

    fun wrapReq(seq: Long, data: ByteArray): ByteArray {
        require(seq != 0L) { "sequence must be non-zero" }
        return pbBytes(1, pbU32(1, seq)) + pbBytes(2, data)
    }

    fun nmWifiConnect(ssid: ByteArray, psk: ByteArray, security: Int, uuid: ByteArray): ByteArray {
        require(uuid.size == 16) { "uuid must be 16 bytes" }
        require(!(psk.isNotEmpty() && psk.size < 8 && security != 0)) { "WiFi password must be >= 8 chars" }
        require(ssid.size <= 32 && psk.size <= 64) { "ssid/psk too long" }
        return pbU32(1, ssid.size.toLong()) + pbBytes(2, ssid) + pbU32(3, psk.size.toLong()) +
            pbBytes(4, psk) + pbU32(5, security.toLong()) + pbU32(6, 0) +
            pbBytes(7, uuid) + pbBytes(8, ByteArray(4))
    }

    fun nmProvisionStart(uuid: ByteArray, mqtt: ByteArray, trigger: Int = TRIGGER_SOURCE_APP): ByteArray {
        require(mqtt.isNotEmpty() && mqtt.size <= 128) { "mqtt endpoint required / too long" }
        return pbU32(1, trigger.toLong()) + pbBytes(2, ByteArray(7)) + pbBytes(3, uuid) +
            pbU32(4, mqtt.size.toLong()) + pbBytes(5, mqtt) + pbBytes(6, ByteArray(7))
    }

    fun nmProvisionCommit(uuid: ByteArray, trigger: Int = TRIGGER_SOURCE_APP): ByteArray =
        pbU32(1, trigger.toLong()) + pbBytes(2, ByteArray(7)) + pbBytes(3, uuid)

    fun nmProvisionResult(uuid: ByteArray): ByteArray = pbBytes(1, uuid) + pbBytes(2, ByteArray(8))

    fun nmScan(maxCount: Int = 4): ByteArray = pbU32(1, 0) + pbU32(2, maxCount.toLong()) + pbBytes(3, ByteArray(6))

    /** -> Pair(seqNum, data: tag -> first value). */
    fun parseRsp(payload: ByteArray): Pair<Long, Map<Int, Any>> {
        val top = pbDecode(payload)
        val seq = if (top.containsKey(1)) (pbDecode(top[1]!![0] as ByteArray)[1]?.get(0) as? Long ?: 0L) else 0L
        val inner = (top[2]?.get(0) as? ByteArray) ?: ByteArray(0)
        val data = pbDecode(inner).mapValues { it.value[0] }
        return seq to data
    }

    fun describeRsp(path: String, d: Map<Int, Any>): String {
        fun i(tag: Int) = (d[tag] as? Long)?.toInt() ?: 0
        fun bytes(tag: Int) = (d[tag] as? ByteArray) ?: ByteArray(0)
        fun str(lenTag: Int, bTag: Int) = String(bytes(bTag).copyOfRange(0, minOf(i(lenTag), bytes(bTag).size)))
        return when (path) {
            P_CONNECT -> "wifi_connect result=${CONNECT_RESULT[i(1)]} ssid=${str(2, 3)}"
            P_START, P_COMMIT -> "${path.substringAfterLast('/')} result=${PROVISION_RESULT[i(1)]} uuid=${bytes(5).toHex()}"
            P_RESULT -> {
                val ipv4 = bytes(8); val ip = if (ipv4.size >= 4) (0..3).joinToString(".") { (ipv4[it].toInt() and 0xFF).toString() } else ""
                "result=${i(1)} state=${PROVISION_STATE[i(3)]} failReason=${FAIL_REASON[i(4)]} ssid=${str(6, 7)} ipv4=$ip"
            }
            else -> d.toString()
        }
    }

    private fun ByteArray.toHex() = joinToString("") { "%02x".format(it) }
}
