package uk.co.jmuk.beni.onboarding

import android.util.Log
import java.security.SecureRandom

/**
 * The AP session state machine, ported from AppCore in scripts/beni/beni_ap_session.py: everything the
 * phone does on Beni's SoftAP after joining it. Drives UCP -> MZU -> zenoh session open -> ch=2 secure
 * handshake (reusing [SecureChannel]/[derive]) -> ready, then carries sealed nm_* business requests.
 *
 * Pure state machine (no sockets, no threads): give it send(dgram), push inbound datagrams to [onDgram],
 * and call [tick] ~every 50 ms. [Provisioner] owns the socket/loop and drives the provisioning sequence.
 */
class AppCore(
    private val send: (ByteArray) -> Unit,
    private val idPriv: ByteArray,
    private val pairId: ByteArray,
    private val devicePub: ByteArray,
    private val gen: Long = 1,
) {
    private val rnd = SecureRandom()
    private val ucp = Ucp.Endpoint(send, { onStream(it, mz) }, { onHb(it) })
    private val mz = Zenoh.MzParser()
    private val mzHb = Zenoh.MzParser()
    private val appPub = Crypto.x25519Pub(idPriv)
    private val zid = ByteArray(16).also { rnd.nextBytes(it) }
    private val keymap = HashMap<Int, String>()
    private var txSn = u32() and 0x0FFFFFFFL
    private val leaseMs = 10000L
    private var lastKa = 0.0; private var lastCtl = 0.0
    private var chan: SecureChannel? = null
    private var reqId = 0L
    private var appNonce = ByteArray(0)
    private var helloMsg = ByteArray(0)
    private var seq = (u16() or 1).toLong()
    private val responses = HashMap<Long, Pair<String, Map<Int, Any>>>()

    @Volatile var state = "sync"; private set
    val connected get() = ucp.connected

    fun start() { ucp.clientSync(); lastCtl = now() }

    fun onDgram(d: ByteArray) {
        val was = ucp.connected
        ucp.onDgram(d)
        if (!was && ucp.connected) {
            Log.i(BleTransport.TAG, "prov: UCP connected (ucp:ack)")
            ucp.write(Zenoh.mzCtl(Zenoh.MZ_OPEN, gen))
            zsend(Zenoh.zInit(zid, Zenoh.WAI_CLIENT, 1457))
            state = "init"
        }
    }

    fun tick() {
        val t = now(); ucp.tick()
        if (state == "sync" && t - lastCtl > 0.3) start()
        if ((state == "hello" || state == "confirm") && t - lastCtl > 2.0) { if (state == "hello") hello(true) else confirm() }
        if ((state == "hello" || state == "confirm" || state == "ready") && t - lastKa > leaseMs / 4000.0) { zsend(Zenoh.zKeepalive()); lastKa = t }
    }

    /** Send a sealed nm_* request; returns its seq. Call only in state "ready". */
    fun request(path: String, data: ByteArray): Long {
        check(state == "ready")
        seq = (seq + 1) and 0xFFFFFFFFL; if (seq == 0L) seq = 1
        val topic = Provision.reqTopic(path)
        put(topic, Provision.envSealed(chan!!.seal(Provision.wrapReq(seq, data), Provision.aadSuffix(topic))))
        return seq
    }

    fun takeResponse(seq: Long): Pair<String, Map<Int, Any>>? = responses.remove(seq)

    fun close() {
        if (ucp.connected) { ucp.write(Zenoh.mzCtl(Zenoh.MZ_CLOSE, gen)); zsend(Zenoh.zClose()) }
        ucp.leave()
    }

    // ---- lower layers
    private fun zsend(batch: ByteArray) = ucp.write(Zenoh.mzData(gen, batch))
    private fun zframe(msgs: ByteArray) { zsend(Zenoh.zFrame(txSn, msgs)); txSn = (txSn + 1) and 0xFFFFFFFFL }
    private fun put(topic: String, payload: ByteArray) = zframe(Zenoh.nPut(topic, payload))

    private fun onHb(body: ByteArray) { if (body.isNotEmpty() && (body[0].toInt() and 0xFF) == 0xA7) onStream(body, mzHb) }

    private fun onStream(data: ByteArray, parser: Zenoh.MzParser) {
        for ((t, v, batch) in parser.feed(data)) {
            when {
                t == Zenoh.MZ_DATA -> { if (v != (gen and 0xFFFF)) continue; onBatch(batch!!) }
                t == Zenoh.MZ_READY && v == gen -> Log.i(BleTransport.TAG, "prov: device a5 READY")
                t == Zenoh.MZ_CLOSE && v == gen -> state = "closed"
            }
        }
    }

    private fun onBatch(batch: ByteArray) {
        val msgs = try { Zenoh.parseBatch(batch, keymap) } catch (e: Exception) { Log.w(BleTransport.TAG, "prov: zenoh parse ${e.message}"); return }
        for (m in msgs) when (m) {
            is Zenoh.ZMsg.Init -> if (m.ack && state == "init") { zsend(Zenoh.zOpen(leaseMs, txSn, m.cookie)); state = "open" }
            is Zenoh.ZMsg.Open -> if (m.ack && state == "open") {
                zframe(Zenoh.nDeclareSubscriber(1, "device/**")); ucp.write(Zenoh.mzCtl(Zenoh.MZ_READY, gen)); state = "hello"; hello(false)
            }
            is Zenoh.ZMsg.Put -> onSample(m.key, m.payload)
            is Zenoh.ZMsg.Close -> state = "closed"
            else -> {}
        }
    }

    // ---- security session (ch=2)
    private fun hello(resend: Boolean) {
        if (!resend) {
            reqId = newReqId(reqId); appNonce = ByteArray(32).also { rnd.nextBytes(it) }
            helloMsg = Provision.envCtl(Proto.ctlEncode(Proto.T_HELLO_APP, pairId, reqId, appNonce))
        }
        put(Provision.TOPIC_SEC_APP, helloMsg); lastCtl = now()
    }

    private fun confirm() {
        val msg = Proto.ctlEncode(Proto.T_CONFIRM_APP, pairId, reqId, chan!!.th)
        put(Provision.TOPIC_SEC_APP, Provision.envSealed(chan!!.seal(msg, Provision.aadSuffix(Provision.TOPIC_SEC_APP))))
        lastCtl = now()
    }

    private fun onSample(topic: String, payload: ByteArray) {
        val (kind, body) = Provision.envParse(payload)
        if (topic == Provision.TOPIC_SEC_DEV) {
            if (kind == "ctl") {
                val c = Proto.ctlDecode(body)
                if (!c.pairId.contentEquals(pairId) || c.reqId != reqId) return
                if (c.typ == Proto.T_HELLO_DEV && state == "hello") {
                    val dn = c.payload.copyOfRange(0, 32); val sid = c.payload.copyOfRange(32, c.payload.size)
                    val (k0, k1, th) = derive(Proto.CH_ZENOH, idPriv, pairId, reqId, appPub, devicePub, appNonce, dn, sid, devicePub)
                    chan = SecureChannel(Proto.CH_ZENOH, 0, pairId, reqId, sid, th, k0, k1)
                    Log.i(BleTransport.TAG, "prov: ch2 keys derived -> sealed confirm")
                    state = "confirm"; confirm()
                } else if (c.typ == Proto.T_STATUS) Log.w(BleTransport.TAG, "prov: status ${c.payload[0]} (pairing not approved?)")
                else if (c.typ == Proto.T_ERROR) Log.w(BleTransport.TAG, "prov: security error")
            } else chan?.let {
                val c = Proto.ctlDecode(it.open(body, Provision.aadSuffix(Provision.TOPIC_SEC_DEV)))
                if (c.typ == Proto.T_CONFIRM_DEV && c.payload.contentEquals(it.th) && c.reqId == reqId) {
                    state = "ready"; Log.i(BleTransport.TAG, "prov: secure session READY")
                }
            }
            return
        }
        val ch = chan
        if (kind != "sealed" || ch == null) return
        val (rseq, data) = Provision.parseRsp(ch.open(body, Provision.aadSuffix(topic)))
        responses[rseq] = topic to data
    }

    private fun newReqId(prev: Long): Long { while (true) { val r = u32(); if (r != 0L && r != prev) return r } }
    private fun u32() = ((rnd.nextInt().toLong()) and 0xFFFFFFFFL)
    private fun u16() = rnd.nextInt(0x10000)
    private fun now() = System.nanoTime() / 1e9
}
