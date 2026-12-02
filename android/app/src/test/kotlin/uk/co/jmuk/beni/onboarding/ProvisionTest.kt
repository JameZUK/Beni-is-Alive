package uk.co.jmuk.beni.onboarding

import org.junit.Assert.assertEquals
import org.junit.Test

/** Byte-exact checks of the AP self-provisioning codecs (UCP/MZU/zenoh/envelope/protobuf/nm_*) against
 *  vectors generated from scripts/beni/beni_ap_session.py (ApVectors, via scripts/beni/genvectors_ap.py).
 *  Matching these proves the Kotlin port interoperates with the real Beni. */
class ProvisionTest {
    private fun hx(s: String) = ByteArray(s.length / 2) { ((s[it * 2].digitToInt(16) shl 4) or s[it * 2 + 1].digitToInt(16)).toByte() }
    private fun ByteArray.hx() = joinToString("") { "%02x".format(it) }
    private fun cases(group: String) = ApVectors.v.getValue(group)
    private fun each(group: String, fn: (Map<String, String>) -> ByteArray) =
        cases(group).forEachIndexed { i, c -> assertEquals("$group[$i]", c.getValue("out"), fn(c).hx()) }

    @Test fun ucp_segment() = each("ucp_segment") {
        Ucp.ucpSegment(hx(it.getValue("payload")), it.getValue("flags").toInt(), it.getValue("sn").toInt(),
            it.getValue("una").toInt(), it.getValue("ts").toLong())
    }

    @Test fun mzu() {
        each("mz_ctl") { Zenoh.mzCtl(it.getValue("t").toInt(), it.getValue("gen").toLong()) }
        each("mz_data") { Zenoh.mzData(it.getValue("gen").toLong(), hx(it.getValue("batch"))) }
    }

    @Test fun zenoh_codec() {
        each("zint") { Zenoh.zint(it.getValue("n").toLong()) }
        each("zbytes") { Zenoh.zbytes(hx(it.getValue("b"))) }
        each("z_init") { Zenoh.zInit(hx(it.getValue("zid")), it.getValue("wai").toInt(), it.getValue("batch").toInt()) }
        each("z_open") { Zenoh.zOpen(it.getValue("lease_ms").toLong(), it.getValue("isn").toLong()) }
        each("z_keepalive") { Zenoh.zKeepalive() }
        each("z_close") { Zenoh.zClose() }
        each("z_frame") { Zenoh.zFrame(it.getValue("sn").toLong(), hx(it.getValue("msgs"))) }
        each("n_declare_subscriber") { Zenoh.nDeclareSubscriber(it.getValue("sub_id").toLong(), it.getValue("key")) }
        each("n_put") { Zenoh.nPut(it.getValue("key"), hx(it.getValue("payload"))) }
    }

    @Test fun envelope() {
        each("aad_suffix") { Provision.aadSuffix(it.getValue("topic")) }
        each("env_ctl") { Provision.envCtl(hx(it.getValue("ctl"))) }
        each("env_sealed") { Provision.envSealed(hx(it.getValue("record"))) }
    }

    @Test fun protobuf_and_nm() {
        each("pb_u32") { Provision.pbU32(it.getValue("tag").toInt(), it.getValue("val").toLong()) }
        each("pb_bytes") { Provision.pbBytes(it.getValue("tag").toInt(), hx(it.getValue("b"))) }
        each("wrap_req") { Provision.wrapReq(it.getValue("seq").toLong(), hx(it.getValue("data"))) }
        each("nm_wifi_connect_data") { Provision.nmWifiConnect(hx(it.getValue("ssid")), hx(it.getValue("psk")), it.getValue("security").toInt(), hx(it.getValue("uuid"))) }
        each("nm_provision_start_data") { Provision.nmProvisionStart(hx(it.getValue("uuid")), hx(it.getValue("mqtt"))) }
        each("nm_provision_commit_data") { Provision.nmProvisionCommit(hx(it.getValue("uuid"))) }
        each("nm_provision_result_data") { Provision.nmProvisionResult(hx(it.getValue("uuid"))) }
        each("nm_scan_data") { Provision.nmScan(it.getValue("max_count").toInt()) }
    }

    @Test fun topics() = cases("topics").forEach {
        assertEquals(it.getValue("req"), Provision.reqTopic(it.getValue("path")))
        assertEquals(it.getValue("rsp"), Provision.rspTopic(it.getValue("path")))
    }

    @Test fun security_ch2_derive_and_seal() {
        val d = cases("derive_ch2")[0]
        val (k0, k1, th) = derive(Proto.CH_ZENOH, hx(d.getValue("app_priv")), hx(d.getValue("pair_id")),
            d.getValue("req_id").toLong(), hx(d.getValue("app_pub")), hx(d.getValue("dev_pub")),
            hx(d.getValue("app_nonce")), hx(d.getValue("dev_nonce")), hx(d.getValue("sid")), hx(d.getValue("dev_pub")))
        assertEquals("k0", d.getValue("k0"), k0.hx()); assertEquals("k1", d.getValue("k1"), k1.hx()); assertEquals("th", d.getValue("th"), th.hx())

        val s = cases("seal_ch2")[0]
        val chan = SecureChannel(Proto.CH_ZENOH, 0, hx(s.getValue("pair_id")), s.getValue("req_id").toLong(),
            hx(s.getValue("sid")), hx(s.getValue("th")), hx(s.getValue("k0")), hx(s.getValue("k1")))
        val aad = Provision.aadSuffix(s.getValue("topic"))
        assertEquals("rec0", s.getValue("rec0"), chan.seal(hx(s.getValue("plain0")), aad).hx())
        assertEquals("rec1", s.getValue("rec1"), chan.seal(hx(s.getValue("plain1")), aad).hx())
    }
}
