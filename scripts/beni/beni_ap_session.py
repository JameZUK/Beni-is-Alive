#!/usr/bin/env python3
"""
beni_ap_session.py - reference model of what the Mondo app does on Beni's own SoftAP
(Beni-<SN>, gateway 192.168.7.1) to put the robot on a home Wi-Fi network.
Reconstructed statically from the Mondo app; the [C] tags below are the addresses it was read from.

Stack, bottom-up (tags: [C] read from disassembly, [I] inferred, [S] public zenoh 1.x spec):
  UDP 192.168.7.1:9007, connect()ed client socket                      [C] socket_client(0,ip,0x232f)@0x75490
  raw b"ucp:sync" -> raw b"ucp:ack"   (teardown raw b"ucp:leav")         [C] 0x74f50 / server 0x74da0
  UCP segments  51|flags|una u16|sn u16|len u16|ts u32 (LE) + payload    [C] ucp_send 0x72ad8, ucp_input 0x73468
     zenoh traffic: flags 0x0F (reliable, substream 3), MSS 1460        [C] port send 0xe8494 (type 0x103), __ucp_init 0x71b5c
  "MZU" stream inside the UCP byte stream (Mondo zenoh-over-UCP)        [C] mdZenohOverUcpFrameEncode 0xe5c24 / ParserAppend 0xe5dd8
     a4|u32be gen  = open attempt, a5|gen = ready, a6|gen = close
     a7|u16be gen16|u16le len|batch  = one zenoh batch (TCP-style stream framing)
  zenoh-pico 1.9.0 session, app = client, default config               [C] version str 0x32fa0, zp_open_with_external_link 0xe78c0
     subscribe "device/**"; put "app/<path>" with encoding application/protobuf (id 13)   [C] 0x76830, 0x767d4, table 0x132f28
     wire codec below (INIT/OPEN/FRAME/PUSH/DECLARE) is the zenoh 1.x spec, NOT read from the binary   [S]
  security session ch=2 on app/security/session <-> device/security/session   [C] 0x15e2234, 0x11c72e8
     public ctl (HELLO type 4 / reply type 5): payload = 2a varint(len) ctl   [C] 0x11c73f8
     sealed (confirm 6/7 + ALL business):    payload = 18 01 22 varint(len) record   [C] 0x664524, decoder 0x6e0684
     record = sid8|seq u64be|AES-256-GCM ct|tag  (same as BLE)              [C] XNb.seal 0x12d3144
     AAD    = "MD-TS-AAD\0" 01 01 02 dir 01 sid seq | u16be len topic | u16be 20 "application/protobuf"  [C] 0x667b34
  business: topic "app" + "/cmd/nm/wifi_connect_req", plaintext = <Name>Req{1:WireHeader{1:seqNum},2:data}  [C] 0x6603c0, 0xdd4b78
  provisioning flow: wifi_connect(creds+uuid) -> wifi_provision_start(uuid,mqtt) -> wifi_provision_commit(uuid)
     -> robot drops its AP and joins the network; if the AP comes back: wifi_provision_result(uuid)   [C] 0x151a518/0x15192dc/0x151a120

Self-test (offline, two in-process parties through a fake datagram pipe):  python3 beni_ap_session.py
Live use (verified 2026-11-16; needs the pairing file from beni_secure_pair.py):
  python3 beni_ap_session.py live --only-session            # UCP + zenoh + secure HELLO only
  python3 beni_ap_session.py live --ssid S --psk P --security wpa2 --mqtt cn-mqtttest.mondorobotics.com --yes
  python3 beni_ap_session.py bridge                         # expose Beni's zenoh as tcp/127.0.0.1:7447
"""
from __future__ import annotations
import hashlib, hmac, json, os, socket, struct, sys, time
from dataclasses import dataclass, field

# The secure session (SecureChannel, derive, ctl_encode/decode): a beni_secure_session.py copied alongside this
# file, otherwise the gateway's module in this repository (app/gateway/beni/secure_session.py).
try:
    import beni_secure_session as ss
except ImportError:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "app", "gateway"))
    from beni import secure_session as ss
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives import serialization

BENI_IP, UCP_PORT = "192.168.7.1", 9007
BENI_DIR = os.path.expanduser(os.environ.get("BENI_DIR", "~/beni"))   # pairing + state files

# ============================================================== UCP (libmondo_native ucp_*)
UCP_SYNC, UCP_ACK, UCP_LEAVE = b"ucp:sync", b"ucp:ack", b"ucp:leav"
UCP_SIG = 0x51
F_REL, F_CONST, F_HB = 0x01, 0x02, 0x10
SUB_MSG, SUB_DDS = 0, 3
FLAGS_DDS_REL = F_CONST | F_REL | (SUB_DDS << 2)     # 0x0F  = ucp type 0x103 (reliable zenoh)  [C]
FLAGS_DDS_UNREL = F_CONST | (SUB_DDS << 2)            # 0x0E  pure ACK carrier (empty)          [I]
FLAGS_HB = F_CONST | F_HB                             # 0x12  = ucp type 0x800 (hb, +BAK trailer) [C]
UCP_MSS = 1460                                        # [C] __ucp_init: mtu 0x5b4, wnd 0x190, rto 0x1f4
UCP_RTO = 0.5                                         # [I] 0x1f4 = 500 (ms?)
UCP_HDR = struct.Struct("<BBHHHI")                    # sig flags una sn len ts


def _u16lt(a, b):                                     # a < b in 16-bit serial arithmetic
    return ((a - b) & 0xFFFF) > 0x8000


def ucp_segment(payload: bytes, *, flags: int, sn: int, una: int, ts: int = None) -> bytes:
    if ts is None:
        ts = int(time.monotonic() * 1e6) & 0xFFFFFFFF  # app stamps a microsecond clock [C] 0x729c0
    return UCP_HDR.pack(UCP_SIG, flags, una & 0xFFFF, sn & 0xFFFF, 12 + len(payload), ts) + payload


def ucp_parse(dgram: bytes):
    """-> list of (flags, una, sn, payload, bak).  hb segments (bit4) end with an 11-byte BAK
    trailer 05|una u16|bitmap u32|bitmap u32 and must be > 23 bytes  [C] 0x73704."""
    out, i = [], 0
    while i + 12 <= len(dgram):
        sig, flags, una, sn, ln, ts = UCP_HDR.unpack_from(dgram, i)
        if sig != UCP_SIG or ln < 12 or i + ln > len(dgram):
            break
        body, bak = dgram[i + 12:i + ln], None
        if flags & F_HB and ln > 23 and body[-11] == 5:
            base = struct.unpack_from("<H", body, len(body) - 10)[0]
            w1, w2 = struct.unpack_from("<II", body, len(body) - 8)
            bak = (base, [base + 1 + b for b in range(32) if w1 >> b & 1] + [base + 33 + b for b in range(32) if w2 >> b & 1])
            body = body[:-11]
        out.append((flags, una, sn, body, bak))
        i += ln
    return out


class UcpEndpoint:
    """KCP-lite reliable stream over datagrams (both roles).  Transport-agnostic: give it
    send(dgram) and push inbound datagrams through on_dgram().  Ordered delivery of the
    reliable dds substream goes to on_stream(bytes); hb payloads go to on_hb(bytes)."""

    def __init__(self, send, on_stream, on_hb=None, server=False):
        self.send, self.on_stream, self.on_hb, self.server = send, on_stream, on_hb, server
        self.connected = False
        self.snd_nxt = self.rcv_nxt = 0
        self.unacked = {}                              # sn -> [segment payload, last_tx]
        self.rx_hold = {}
        self.need_ack = False
        self.last_rx = time.monotonic()
        self.st = {"dgrams": 0, "segs": 0, "in_order": 0, "held": 0, "dup": 0, "unrel": 0, "hb": 0,
                   "bak_rx": 0, "acks_tx": 0, "rexmit_tx": 0}
        self.peer_una = None                           # how far the peer says it has received from us
        self.flag_counts = {}

    # -- handshake (raw, not segmented)
    def client_sync(self):
        self.send(UCP_SYNC)

    def on_dgram(self, d: bytes):
        self.last_rx = time.monotonic()
        if d == UCP_LEAVE:
            if os.environ.get("BENI_DEBUG_UCP"):
                print(time.strftime("%H:%M:%S"), "[ucp] <- ucp:leav (peer closed the link)", flush=True)
            self.st["leave_rx"] = self.st.get("leave_rx", 0) + 1
            self.connected = False
            return
        if os.environ.get("BENI_DEBUG_UCP"):
            dbg = self.st.setdefault("_dbg", 0)
            if d[:1] != bytes([UCP_SIG]) and dbg < 20:
                self.st["_dbg"] = dbg + 1
                print(time.strftime("%H:%M:%S"), "[ucp] <- non-segment dgram %r" % d[:40], flush=True)
            elif len(d) >= 12 and d[1] & F_HB and self.st.get("_dbg_hb", 0) < 6:
                self.st["_dbg_hb"] = self.st.get("_dbg_hb", 0) + 1
                sig, fl, una, sn, ln, ts = UCP_HDR.unpack_from(d, 0)
                print(time.strftime("%H:%M:%S"), "[ucp] <- hb dgram len=%d seg_len=%d flags=%02x una=%d sn=%d body=%s"
                      % (len(d), ln, fl, una, sn, d[12:ln].hex()), flush=True)
        if self.server and d == UCP_SYNC:              # server: reset + answer
            self.connected, self.snd_nxt, self.rcv_nxt = True, 0, 0
            self.unacked.clear(); self.rx_hold.clear()
            self.send(UCP_ACK)
            return
        if not self.server and not self.connected:
            if len(d) >= 7 and d[:4] == b"ucp:" and d[3:7] == b":ack":   # [C] 0x75034
                self.connected, self.snd_nxt, self.rcv_nxt = True, 0, 0
            return
        self.st["dgrams"] += 1
        for flags, una, sn, body, bak in ucp_parse(d):
            self.st["segs"] += 1
            self.flag_counts[flags] = self.flag_counts.get(flags, 0) + 1
            self.peer_una = una
            for s in [s for s in self.unacked if _u16lt(s, una)]:
                del self.unacked[s]
            if bak:
                self.st["bak_rx"] += 1
                for s in bak[1]:
                    self.unacked.pop(s & 0xFFFF, None)
            if flags & F_HB:
                self.st["hb"] += 1
                if body and self.on_hb:
                    self.on_hb(body)
                continue
            if not flags & F_REL:
                self.st["unrel"] += 1
                if body and (flags >> 2) & 3 == SUB_DDS:
                    self.on_stream(body)
                continue
            sub = (flags >> 2) & 3                     # ONE sn space for all substreams (video too)
            if sn == self.rcv_nxt:
                self.st["in_order"] += 1
                self._deliver(sub, body)
                self.rcv_nxt = (self.rcv_nxt + 1) & 0xFFFF
                while self.rcv_nxt in self.rx_hold:
                    self._deliver(*self.rx_hold.pop(self.rcv_nxt))
                    self.rcv_nxt = (self.rcv_nxt + 1) & 0xFFFF
            elif _u16lt(self.rcv_nxt, sn):
                self.st["held"] += 1
                self.rx_hold[sn] = (sub, body)
            else:
                self.st["dup"] += 1                    # peer re-sent something we already have
            self.need_ack = True

    def stats(self) -> str:
        return ("rx dgram=%(dgrams)d seg=%(segs)d inorder=%(in_order)d held=%(held)d dup=%(dup)d unrel=%(unrel)d "
                "hb=%(hb)d bak=%(bak_rx)d | tx acks=%(acks_tx)d rexmit=%(rexmit_tx)d" % self.st +
                " | rcv_nxt=%d hold=%d unacked=%d peer_una=%s flags=%s" % (
                    self.rcv_nxt, len(self.rx_hold), len(self.unacked), self.peer_una,
                    {"%02x" % k: v for k, v in sorted(self.flag_counts.items())}))

    def _deliver(self, sub, body):
        """only the dds substream (3) carries MZU/zenoh; reliable video (live log shows ~880
        reliable segs/s, RXVid ~10 Mbit/s) and msg substreams are consumed + acked, then dropped"""
        if body and sub == SUB_DDS:
            self.on_stream(body)

    # -- tx
    def write(self, data: bytes):
        """reliable, ordered; split at MSS (the MZU parser on the far side is a stream parser)"""
        for i in range(0, len(data), UCP_MSS):
            chunk, sn = data[i:i + UCP_MSS], self.snd_nxt
            self.snd_nxt = (sn + 1) & 0xFFFF
            self.unacked[sn] = [chunk, time.monotonic()]
            self.send(ucp_segment(chunk, flags=FLAGS_DDS_REL, sn=sn, una=self.rcv_nxt))
        self.need_ack = False

    def ack(self):
        """pure ACK: empty unreliable dds segment carrying una  [I] (RX reads una from every
        segment first, 0x73544; an empty dds payload is a no-op for the MZU parser)"""
        """LIVE 2026-11-16: ack exactly the way Beni acks us — an hb segment (flags 0x12 from the client,
        0x10 from the robot), sn 0, body = 0xae (no-data marker) + 11-byte BAK 05|una u16|bm1 u32|bm2 u32
        (24 B total). The real app sends ~50 of these per second ("SEND BAK cnt" +50/s in the sysdump).
        The earlier empty-0x0E-segment ack was a guess; with it Beni sent ucp:leav ~5 s after connect."""
        self.send(ucp_segment(b"\xae" + self.bak_trailer(), flags=FLAGS_HB, sn=0, una=self.rcv_nxt))
        self.need_ack = False
        self.last_ack = time.monotonic()
        self.st["acks_tx"] += 1

    def bak_trailer(self) -> bytes:
        w1 = w2 = 0                                    # bit b of w1 -> una+1+b held, w2 -> una+33+b
        for s in self.rx_hold:
            d = (s - self.rcv_nxt) & 0xFFFF
            if 1 <= d <= 32:
                w1 |= 1 << (d - 1)
            elif 33 <= d <= 64:
                w2 |= 1 << (d - 33)
        return struct.pack("<BHII", 5, self.rcv_nxt & 0xFFFF, w1, w2)

    def tick(self):
        now = time.monotonic()
        for sn, ent in list(self.unacked.items()):
            if now - ent[1] >= UCP_RTO:
                ent[1] = now
                self.st["rexmit_tx"] += 1
                self.send(ucp_segment(ent[0], flags=FLAGS_DDS_REL, sn=sn, una=self.rcv_nxt))
        since = now - getattr(self, "last_ack", 0.0)
        if (self.need_ack and since >= 0.02) or (self.connected and not self.server and since >= 0.1):
            self.ack()                                 # app: ~50 BAK/s; keep-alive BAK at least every 100 ms


# ============================================================== MZU framing (zenoh over UCP)
MZ_OPEN, MZ_READY, MZ_CLOSE, MZ_DATA = 1, 2, 3, 4
_MZ_MAGIC = {1: 0xA4, 2: 0xA5, 3: 0xA6, 4: 0xA7}


def mz_ctl(t: int, gen: int) -> bytes:
    assert t in (1, 2, 3) and 0 < gen <= 0xFFFFFFFF
    return bytes([_MZ_MAGIC[t]]) + struct.pack(">I", gen)


def mz_data(gen: int, batch: bytes) -> bytes:
    """a7 | gen16 BE | u16 LE len | batch   (FrameEncode type 4 requires the LE prefix == len-2)"""
    assert 0 < len(batch) <= 0xFFFE
    return b"\xa7" + struct.pack(">H", gen & 0xFFFF) + struct.pack("<H", len(batch)) + batch


class MzParser:
    """byte-stream parser (mdZenohOverUcpFrameParserAppend 0xe5dd8): -> (type, value, batch|None)"""

    def __init__(self):
        self.buf = b""

    def feed(self, data: bytes):
        self.buf += data
        out = []
        while self.buf:
            m = self.buf[0]
            if m in (0xA4, 0xA5, 0xA6):
                if len(self.buf) < 5:
                    break
                out.append((m - 0xA3, struct.unpack(">I", self.buf[1:5])[0], None))
                self.buf = self.buf[5:]
            elif m == 0xA7:
                if len(self.buf) < 5:
                    break
                gen16, ln = struct.unpack(">H", self.buf[1:3])[0], struct.unpack("<H", self.buf[3:5])[0]
                if ln == 0xFFFF:
                    raise ValueError("MZU bad length")
                if len(self.buf) < 5 + ln:
                    break
                out.append((MZ_DATA, gen16, self.buf[5:5 + ln]))
                self.buf = self.buf[5 + ln:]
            else:                                     # app resyncs by dropping (returns -5)
                raise ValueError("MZU bad magic %02x" % m)
        return out


# ============================================================== minimal zenoh 1.x codec  [S]
Z_PROTO = 0x09
T_INIT, T_OPEN, T_CLOSE, T_KEEPALIVE, T_FRAME, T_FRAGMENT = 0x01, 0x02, 0x03, 0x04, 0x05, 0x06
N_INTEREST, N_RFINAL, N_RESPONSE, N_REQUEST, N_PUSH, N_DECLARE, N_OAM = 0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E, 0x1F
D_KEYEXPR, D_SUBSCRIBER = 0x00, 0x02
PB_PUT = 0x01
ENC_APP_PROTOBUF = 13                                  # [C] ENCODING_VALUES_ID_TO_STR[13]
FA, FS_, FZ = 0x20, 0x40, 0x80                         # flag bits 5/6/7
WAI_ROUTER, WAI_PEER, WAI_CLIENT = 0, 1, 2


def zint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zbytes(b: bytes) -> bytes:
    return zint(len(b)) + b


class ZR:
    def __init__(self, b, pos=0):
        self.b, self.p = b, pos

    def more(self):
        return self.p < len(self.b)

    def u8(self):
        v = self.b[self.p]; self.p += 1; return v

    def zint(self):
        v = s = 0
        while True:
            c = self.u8()
            v |= (c & 0x7F) << s
            s += 7
            if not c & 0x80:
                return v

    def raw(self, n):
        v = self.b[self.p:self.p + n]; self.p += n; return v

    def zbytes(self):
        return self.raw(self.zint())

    def exts(self):
        """skip a zenoh extension chain: |Z|ENC(2)|M|ID(4)|, ENC 0 unit, 1 zint, 2 zbuf.
        LIVE 2026-11-16: Beni's InitAck sets the Z flag yet ends with no extension bytes
        (e1 09 f1 <zid16> 09 b105 00) - treat end-of-buffer as an empty chain."""
        while True:
            if not self.more():
                return
            h = self.u8()
            enc = (h >> 5) & 3
            if enc == 1:
                self.zint()
            elif enc == 2:
                self.zbytes()
            if not h & 0x80:
                return


def z_init(zid: bytes, wai: int, *, ack=False, batch=None, cookie=b"") -> bytes:
    hdr = T_INIT | (FA if ack else 0) | (FS_ if batch else 0)
    out = bytes([hdr, Z_PROTO, ((len(zid) - 1) << 4) | wai]) + zid
    if batch:
        out += bytes([0x0A]) + struct.pack("<H", batch)   # fsn 32b | rid 32b, batch u16 LE
    if ack:
        out += zbytes(cookie)
    return out


def z_open(lease_ms: int, isn: int, *, ack=False, cookie=b"") -> bytes:
    out = bytes([T_OPEN | (FA if ack else 0)]) + zint(lease_ms) + zint(isn)
    return out if ack else out + zbytes(cookie)


def z_keepalive() -> bytes:
    return bytes([T_KEEPALIVE])


def z_close(reason=0) -> bytes:
    return bytes([T_CLOSE | FA, reason])               # S flag(bit5): close session


def z_frame(sn: int, msgs: bytes, reliable=True) -> bytes:
    return bytes([T_FRAME | (FA if reliable else 0)]) + zint(sn) + msgs


def n_declare_subscriber(sub_id: int, key: str) -> bytes:
    return bytes([N_DECLARE, D_SUBSCRIBER | FA]) + zint(sub_id) + zint(0) + zbytes(key.encode())


def n_put(key: str, payload: bytes, enc_id=ENC_APP_PROTOBUF) -> bytes:
    return (bytes([N_PUSH | FA]) + zint(0) + zbytes(key.encode()) +
            bytes([PB_PUT | 0x40]) + zint(enc_id << 1) + zbytes(payload))


def z_parse_batch(batch: bytes, keymap: dict):
    """-> list of ('init', dict) / ('open', dict) / ('keepalive',) / ('close', r) /
    ('frame', sn, reliable) / ('put', key, encoding_id, payload) / ('decl_sub', key) / ('other', id)"""
    r, out = ZR(batch), []
    while r.more():
        h = r.u8(); mid = h & 0x1F
        if mid == T_INIT:
            ver = r.u8(); cb = r.u8(); zid = r.raw((cb >> 4) + 1)
            d = {"ack": bool(h & FA), "ver": ver, "wai": cb & 3, "zid": zid, "batch": 65535}
            if h & FS_:
                d["res"] = r.u8(); d["batch"] = struct.unpack("<H", r.raw(2))[0]
            if h & FA:
                d["cookie"] = r.zbytes()
            if h & FZ:
                r.exts()
            out.append(("init", d))
        elif mid == T_OPEN:
            lease = r.zint(); isn = r.zint()
            d = {"ack": bool(h & FA), "lease_ms": lease * (1000 if h & FS_ else 1), "isn": isn}
            if not h & FA:
                d["cookie"] = r.zbytes()
            if h & FZ:
                r.exts()
            out.append(("open", d))
        elif mid == T_KEEPALIVE:
            if h & FZ:
                r.exts()
            out.append(("keepalive",))
        elif mid == T_CLOSE:
            out.append(("close", r.u8()))
        elif mid == T_FRAME:
            sn = r.zint()
            if h & FZ:
                r.exts()
            out.append(("frame", sn, bool(h & FA)))
            out += _n_parse(r, keymap)
        else:
            out.append(("other", mid))
            break
    return out


def _wire_expr(r: ZR, h: int, keymap: dict) -> str:
    scope = r.zint()
    suffix = r.zbytes().decode() if h & FA else ""
    return keymap.get(scope, "") + suffix if scope else suffix


def _n_parse(r: ZR, keymap: dict):
    out = []
    while r.more():
        h = r.u8(); mid = h & 0x1F
        if mid == N_PUSH:
            key = _wire_expr(r, h, keymap)
            if h & FZ:
                r.exts()
            bh = r.u8()
            if bh & 0x1F != PB_PUT:
                out.append(("other", bh)); break
            if bh & 0x20:                              # timestamp: time zint + zid <u8;z8>
                r.zint(); r.zbytes()
            enc = 0                                    # zenoh/bytes when E flag absent
            if bh & 0x40:
                e = r.zint(); enc = e >> 1
                if e & 1:
                    r.zbytes()
            if bh & FZ:
                r.exts()
            out.append(("put", key, enc, r.zbytes()))
        elif mid == N_DECLARE:
            if h & FA:
                r.zint()
            if h & FZ:
                r.exts()
            dh = r.u8(); did = dh & 0x1F
            if did == D_KEYEXPR:
                eid = r.zint(); keymap[eid] = _wire_expr(r, dh, keymap)
            elif did == D_SUBSCRIBER:
                r.zint(); out.append(("decl_sub", _wire_expr(r, dh, keymap)))
            else:
                out.append(("other_decl", did)); break      # not needed for provisioning
            if dh & FZ:
                r.exts()
        else:
            out.append(("other", mid)); break
    return out


def key_matches(pattern: str, key: str) -> bool:
    if pattern.endswith("/**"):
        return key.startswith(pattern[:-2]) or key == pattern[:-3]
    return pattern == key


# ============================================================== security envelope (ch=2)
ENCODING = b"application/protobuf"
TOPIC_SEC_APP, TOPIC_SEC_DEV = "app/security/session", "device/security/session"


def pb_varint(n: int) -> bytes:
    return zint(n)


def lp16(b: bytes) -> bytes:
    if not 0 < len(b) <= 0xFFFF:
        raise ValueError("路由长度越界")
    return struct.pack(">H", len(b)) + b


def aad_suffix(topic: str) -> bytes:
    """0x667b34: appended after aadPrefix(ch=2,...): u16be|topic| topic u16be|enc| enc"""
    return lp16(topic.encode()) + lp16(ENCODING)


def env_ctl(ctl: bytes) -> bytes:                      # 0x11c73f8 (types 1..5, 0x7f only)
    return b"\x2a" + pb_varint(len(ctl)) + ctl


def env_sealed(record: bytes) -> bytes:               # 0x664524
    return b"\x18\x01\x22" + pb_varint(len(record)) + record


def env_parse(p: bytes):
    """0x6e0684: only tags 0x18 (must be 1), 0x22 (record), 0x2a (ctl) are accepted"""
    r, ver, rec, ctl = ZR(p), None, None, None
    while r.more():
        t = r.u8()
        if t == 0x18:
            ver = r.u8()
            if ver != 1:
                raise ValueError("envelope version")
        elif t in (0x22, 0x2a):
            v = r.zbytes()
            if t == 0x22:
                rec = v
            else:
                ctl = v
        else:
            raise ValueError("envelope tag %02x" % t)
    if rec is not None and ver == 1 and ctl is None:
        return "sealed", rec
    if ctl is not None and rec is None and ver is None:
        return "ctl", ctl
    raise ValueError("bad envelope")


# ============================================================== protobuf (md.protocol, nanopb-style)
def pb_key(tag, wt):
    return pb_varint(tag << 3 | wt)


def pb_u32(tag, v):
    return pb_key(tag, 0) + pb_varint(v)


def pb_bytes(tag, b):
    return pb_key(tag, 2) + pb_varint(len(b)) + b


def pb_decode(b: bytes) -> dict:
    r, out = ZR(b), {}
    while r.more():
        k = r.zint(); tag, wt = k >> 3, k & 7
        if wt == 0:
            v = r.zint()
        elif wt == 2:
            v = r.zbytes()
        elif wt == 1:
            v = r.raw(8)
        elif wt == 5:
            v = r.raw(4)
        else:
            raise ValueError("wire type %d" % wt)
        out.setdefault(tag, []).append(v)
    return out


def _fixed(b: bytes, n: int, what: str) -> bytes:
    if len(b) > n:
        raise ValueError("%s longer than %d bytes" % (what, n))
    return b + b"\0" * (n - len(b))


SECURITY = {"open": 0, "wep": 1, "wpa": 2, "wpa2": 3, "wpa3": 4, "wpa2wpa3": 5}   # [C] enum XEc off_14; unknown->5
CONNECT_RESULT = {0: "ok", 1: "busy", 2: "invalidArg"}                            # [C] BHc
PROVISION_RESULT = {0: "ok", 1: "busy", 2: "noCredential", 3: "schedFail", 4: "uuidMismatch"}   # [C] CHc
PROVISION_STATE = {0: "idle", 1: "pending", 2: "running", 3: "success", 4: "failed"}           # [C] DHc
FAIL_REASON = {0: "ok", 1: "busy", 2: "invalidArg", 3: "ifaceFail", 4: "modeFail", 5: "confFail",
               6: "supplicantFail", 7: "assocTimeout", 8: "dhcpTimeout", 9: "interrupted", 10: "wrongKey",
               11: "assocReject", 12: "apNotFound", 13: "cloudUnconfirmed"}                    # [C] EHc
TRIGGER_SOURCE_APP = 2                                 # [C] start/commit ctors store 2 (0xdd264c / 0xdd2040)

P_CONNECT, P_START, P_COMMIT, P_RESULT = ("/cmd/nm/wifi_connect", "/cmd/nm/wifi_provision_start",
                                          "/cmd/nm/wifi_provision_commit", "/cmd/nm/wifi_provision_result")


def req_topic(path: str) -> str:                       # 0x6603c0: "app" + "/cmd/..._req"
    return "app" + path + "_req"


def rsp_topic(path: str) -> str:                       # "device" + "/cmd/..._rsp"
    return "device" + path + "_rsp"


def wrap_req(seq: int, data: bytes) -> bytes:          # <Name>Req{1: WireHeader{1: seqNum}, 2: data}
    if not seq:
        raise ValueError("sequence 消息必须携带非零 seqNum")
    return pb_bytes(1, pb_u32(1, seq)) + pb_bytes(2, data)


def nm_wifi_connect_data(ssid: bytes, psk: bytes, security: int, uuid: bytes) -> bytes:
    """NmWifiConnectReqData: all 8 fields set by the app builder 0xdd4ee8; ssid[32] psk[64]
    uuid[16] resv[4] are FIXED zero-padded buffers (ctor 0xdd502c); timeoutSec=0."""
    if len(uuid) != 16:
        raise ValueError("uuid must be 16 bytes")
    if len(psk) and len(psk) < 8 and security != 0:
        raise ValueError("WiFi 密码至少 8 位")
    # LIVE 2026-11-16: Beni silently DROPS the app-style zero-padded ssid[32]/psk[64]; it answers
    # result=ok when they are sent at their real length (lengths still capped at 32 / 64).
    _fixed(ssid, 32, "ssid"); _fixed(psk, 64, "psk")
    return (pb_u32(1, len(ssid)) + pb_bytes(2, ssid) + pb_u32(3, len(psk)) +
            pb_bytes(4, psk) + pb_u32(5, security) + pb_u32(6, 0) +
            pb_bytes(7, uuid) + pb_bytes(8, b"\0" * 4))


def nm_provision_start_data(uuid: bytes, mqtt_endpoint: bytes, trigger=TRIGGER_SOURCE_APP) -> bytes:
    """NmWifiProvisionStartReqData{1 triggerSource,2 resv[7],3 uuid[16],4 mqttEndpointLen,
    5 mqttEndpoint[128],6 mqttResv[7]}  (ctor 0xdd2640; app refuses an empty endpoint)"""
    if not mqtt_endpoint:
        raise ValueError("MQTT 接入点不可用")
    _fixed(mqtt_endpoint, 128, "mqtt_endpoint")      # real length, same as wifi_connect (padding is dropped)
    return (pb_u32(1, trigger) + pb_bytes(2, b"\0" * 7) + pb_bytes(3, uuid) + pb_u32(4, len(mqtt_endpoint)) +
            pb_bytes(5, mqtt_endpoint) + pb_bytes(6, b"\0" * 7))


def nm_provision_commit_data(uuid: bytes, trigger=TRIGGER_SOURCE_APP) -> bytes:
    """NmWifiProvisionCommitReqData{1 triggerSource,2 resv[7],3 uuid[16]} (ctor 0xdd2034)"""
    return pb_u32(1, trigger) + pb_bytes(2, b"\0" * 7) + pb_bytes(3, uuid)


def nm_provision_result_data(uuid: bytes) -> bytes:
    """NmWifiProvisionResultReqData{1 uuid[16],2 resv[8]} (ctor 0xdcfe18)"""
    return pb_bytes(1, uuid) + pb_bytes(2, b"\0" * 8)


P_SCAN = "/cmd/nm/wifi_scan"
P_SWITCH, P_SWITCH_RESULT = "/cmd/nm/wifi_switch_to_station", "/cmd/nm/wifi_switch_to_station_result"


def nm_scan_data(max_count: int = 4) -> bytes:
    """NmWifiScanReqData{1 forceScan, 2 maxCount, 3 resv[6]}. LIVE 2026-11-17 over the LAN: Beni drops
    the request unless resv is the full 6 bytes (same as the other nm fixed buffers)."""
    return pb_u32(1, 0) + pb_u32(2, max_count) + pb_bytes(3, b"\0" * 6)


def describe_scan(d: dict, creds_psk: bytes | None) -> str:
    """NmWifiScanRspData: 6 recentSsidLen, 7 recentSsid, 8 recentPskLen, 9 recentPsk. The passphrase is
    NEVER printed: only whether it matches the creds file."""
    ssid = d.get(7, b"")[:d.get(6, 0)]
    psk = d.get(9, b"")[:d.get(8, 0)]
    match = "n/a" if creds_psk is None or not psk else ("yes" if psk == creds_psk else "NO")
    return "wifi_scan result=%s apCount=%s recentSsid=%r recentPsk=%s (matches creds: %s)" % (
        d.get(1, 0), d.get(2, 0), ssid, "%d B" % len(psk) if psk else "none", match)


def parse_rsp(payload: bytes):
    """-> (seqNum, data dict tag->first value)"""
    top = pb_decode(payload)
    seq = pb_decode(top[1][0]).get(1, [0])[0] if 1 in top else 0
    data = {k: v[0] for k, v in pb_decode(top.get(2, [b""])[0]).items()}
    return seq, data


def describe_rsp(path: str, d: dict) -> str:
    if path == P_CONNECT:
        return "wifi_connect result=%s ssid=%r" % (CONNECT_RESULT.get(d.get(1, 0)), d.get(3, b"")[:d.get(2, 0)])
    if path in (P_START, P_COMMIT):
        return "%s result=%s timeoutSec=%s totalTimeoutSec=%s uuid=%s" % (
            path.rsplit("/", 1)[1], PROVISION_RESULT.get(d.get(1, 0)), d.get(2), d.get(4), d.get(5, b"").hex())
    if path == P_RESULT:
        rssi = d.get(10, 0); rssi = (rssi >> 1) ^ -(rssi & 1)
        return "result=%s uuidMatch=%s state=%s failReason=%s ssid=%r ipv4=%s ch=%s rssi=%s" % (
            d.get(1), d.get(2), PROVISION_STATE.get(d.get(3, 0)), FAIL_REASON.get(d.get(4, 0)),
            d.get(7, b"")[:d.get(6, 0)], ".".join(str(x) for x in d.get(8, b"")[:4]), d.get(9), rssi)
    return repr(d)


# ============================================================== app core (event driven)
class AppCore:
    """Everything the app does on the AP after the Wi-Fi join, as a pure state machine.
    send(dgram) is the UDP sendto; feed inbound datagrams to on_dgram(); call tick() ~every 100 ms."""

    def __init__(self, send, id_priv: X25519PrivateKey, pair_id: bytes, device_pub: bytes, log=print, gen=1):
        self.log, self.gen = log, gen                  # app's first generation is 1 (prev+1, never 0) [C] 0xe241c
        self.ucp = UcpEndpoint(send, self._on_stream, self._on_hb)
        self.mz, self.mz_hb = MzParser(), MzParser()   # main + hb-injected parser [C] 0xe18dc/0xe18f0
        self.id_priv, self.pair_id, self.device_pub = id_priv, pair_id, device_pub
        self.app_pub = id_priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.zid = os.urandom(16)
        self.state, self.keymap = "sync", {}
        self.tx_sn = struct.unpack(">I", os.urandom(4))[0] & 0x0FFFFFFF
        self.lease_ms, self.last_ka, self.last_ctl = 10000, 0, 0
        self.chan, self.req_id, self.app_nonce = None, 0, None
        self.seq = struct.unpack(">H", os.urandom(2))[0] | 1
        self.responses, self.pending = {}, {}
        self.dev_ready = False

    # ---- lower layers
    def start(self):
        self.ucp.client_sync(); self.last_ctl = time.monotonic()

    def on_dgram(self, d: bytes):
        was = self.ucp.connected
        self.ucp.on_dgram(d)
        if not was and self.ucp.connected:
            self.log("UCP connected (ucp:ack)")
            self.ucp.write(mz_ctl(MZ_OPEN, self.gen))                       # a4 gen   [C] 0xe29e8
            self._zsend(z_init(self.zid, WAI_CLIENT, batch=1457))            # InitSyn  [S]; 0x5b1 cfg [C]
            self.state = "init"

    def _zsend(self, batch: bytes):
        self.ucp.write(mz_data(self.gen, batch))

    def _on_hb(self, body: bytes):
        if body[:1] == b"\xa7":
            self._on_stream(body, self.mz_hb)

    def _on_stream(self, data: bytes, parser=None):
        for t, v, batch in (parser or self.mz).feed(data):
            if t == MZ_DATA:
                if v != self.gen & 0xFFFF:
                    self.log("drop a7 for gen16=%d" % v); continue
                self._on_batch(batch)
            elif t == MZ_READY and v == self.gen:
                self.dev_ready = True; self.log("device a5 READY gen=%d" % v)
            elif t == MZ_CLOSE and v == self.gen:
                self.log("device a6 CLOSE"); self.state = "closed"

    def _on_batch(self, batch: bytes):
        if os.environ.get("BENI_DEBUG"):
            self.log("rx batch (%d B) %s" % (len(batch), batch.hex()[:600]))
        try:
            msgs = z_parse_batch(batch, self.keymap)
        except Exception as e:                         # never crash the link on a codec gap; log raw bytes
            self.log("zenoh batch parse error %r: %s" % (e, batch.hex()[:600]))
            return
        for m in msgs:
            if m[0] == "init" and m[1]["ack"] and self.state == "init":
                self.log("zenoh InitAck from %s batch=%d" % (m[1]["zid"].hex(), m[1]["batch"]))
                self._zsend(z_open(self.lease_ms, self.tx_sn, cookie=m[1].get("cookie", b"")))
                self.state = "open"
            elif m[0] == "open" and m[1]["ack"] and self.state == "open":
                self.log("zenoh OpenAck lease=%dms" % m[1]["lease_ms"])
                self._zframe(n_declare_subscriber(1, "device/**"))             # [C] 0x76830
                self.ucp.write(mz_ctl(MZ_READY, self.gen))                     # a5 gen   [C] 0xe2bd4
                self.state = "hello"; self._hello()
            elif m[0] == "put":
                self._on_sample(m[1], m[3])
            elif m[0] == "close":
                self.log("zenoh CLOSE reason=%d" % m[1]); self.state = "closed"

    def _zframe(self, msgs: bytes):
        self._zsend(z_frame(self.tx_sn, msgs)); self.tx_sn = (self.tx_sn + 1) & 0xFFFFFFFF

    def _put(self, topic: str, payload: bytes):
        self._zframe(n_put(topic, payload))

    # ---- security session (ch=2)
    def _hello(self, resend=False):
        if not resend:                                 # new random reqId + nonce per HELLO [C] 0x6d3c84/0x6d43c8
            self.req_id = ss.new_req_id(self.req_id)
            self.app_nonce = os.urandom(32)
            self.hello_msg = env_ctl(ss.ctl_encode(ss.T_HELLO_APP, self.pair_id, self.req_id, self.app_nonce))
        self._put(TOPIC_SEC_APP, self.hello_msg)       # pending message re-sent every 2 s
        self.last_ctl = time.monotonic()
        self.log("-> HELLO (type 4) reqId=%08x on %s%s" % (self.req_id, TOPIC_SEC_APP, " (resend)" if resend else ""))

    def _confirm(self):
        msg = ss.ctl_encode(ss.T_CONFIRM_APP, self.pair_id, self.req_id, self.chan.th)
        self._put(TOPIC_SEC_APP, env_sealed(self.chan.seal(msg, topic=aad_suffix(TOPIC_SEC_APP))))
        self.last_ctl = time.monotonic()

    def _on_sample(self, topic: str, payload: bytes):
        kind, body = env_parse(payload)
        if topic == TOPIC_SEC_DEV:
            if kind == "ctl":
                t, pid, rid, pl = ss.ctl_decode(body)
                if pid != self.pair_id or rid != self.req_id:
                    return
                if t == ss.T_HELLO_DEV and self.state == "hello":
                    dn, sid = pl[:32], pl[32:]
                    k0, k1, th = ss.derive(ss.CH_ZENOH, self.id_priv, self.pair_id, self.req_id, self.app_pub,
                                           self.device_pub, self.app_nonce, dn, sid, self.device_pub)
                    self.chan = ss.SecureChannel(ss.CH_ZENOH, 0, self.pair_id, self.req_id, sid, th, k0, k1)
                    self.log("<- type 5 sid=%s -> keys derived, sending sealed confirm (type 6)" % sid.hex())
                    self.state = "confirm"; self._confirm()
                elif t == ss.T_ERROR:
                    self.log("<- security error %s" % ss.ERRORS.get(struct.unpack(">H", pl)[0], pl.hex()))
                elif t == ss.T_STATUS:
                    self.log("<- status %d (pairing not approved over BLE?)" % pl[0])
            elif self.chan:
                msg = self.chan.open(body, topic=aad_suffix(TOPIC_SEC_DEV))
                t, pid, rid, pl = ss.ctl_decode(msg)
                if t == ss.T_CONFIRM_DEV and pl == self.chan.th and rid == self.req_id:
                    self.state = "ready"; self.log("<- sealed type 7: secure session READY")
            return
        if kind != "sealed" or not self.chan:
            self.log("drop %s sample on %s" % (kind, topic)); return
        plain = self.chan.open(body, topic=aad_suffix(topic))
        seq, data = parse_rsp(plain)
        self.responses[seq] = (topic, data)

    # ---- business
    def request(self, path: str, data: bytes) -> int:
        assert self.state == "ready"
        self.seq = (self.seq + 1) & 0xFFFFFFFF or 1
        topic = req_topic(path)
        self._put(topic, env_sealed(self.chan.seal(wrap_req(self.seq, data), topic=aad_suffix(topic))))
        self.pending[self.seq] = path
        return self.seq

    def tick(self):
        now = time.monotonic()
        self.ucp.tick()
        if self.state == "sync" and now - self.last_ctl > 0.3:          # app: 3 tries, 300 ms back-off
            self.start()
        if self.state in ("hello", "confirm") and now - self.last_ctl > 2.0:
            self._hello(resend=True) if self.state == "hello" else self._confirm()
        if self.state in ("hello", "confirm", "ready") and now - self.last_ka > self.lease_ms / 4000:
            self._zsend(z_keepalive()); self.last_ka = now

    def close(self):
        if self.ucp.connected:
            self.ucp.write(mz_ctl(MZ_CLOSE, self.gen))
            self._zsend(z_close())
        self.ucp.send(UCP_LEAVE)


# ============================================================== fake Beni (self-test only)
class FakeBeni:
    """Server side with the same codecs: UCP server, MZU, zenoh 'router', security device role,
    nm handlers.  Exists only to exercise AppCore end-to-end offline."""

    def __init__(self, send, dev_priv, app_pub, pair_id):
        self.ucp = UcpEndpoint(send, self._on_stream, server=True)
        self.mz, self.keymap, self.subs = MzParser(), {}, []
        self.gen, self.zid, self.tx_sn = 0, os.urandom(16), 7
        self.priv, self.app_pub, self.pair_id = dev_priv, app_pub, pair_id
        self.pub = dev_priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.chan, self.creds, self.prov = None, None, None
        self.log = lambda *a: None

    def on_dgram(self, d):
        self.ucp.on_dgram(d)

    def _zsend(self, b):
        self.ucp.write(mz_data(self.gen, b))

    def _put(self, topic, payload):
        if any(key_matches(s, topic) for s in self.subs):
            self._zsend(z_frame(self.tx_sn, n_put(topic, payload))); self.tx_sn += 1

    def _on_stream(self, data):
        for t, v, batch in self.mz.feed(data):
            if t == MZ_OPEN:
                self.gen = v
            elif t == MZ_DATA and v == self.gen & 0xFFFF:
                for m in z_parse_batch(batch, self.keymap):
                    if m[0] == "init" and not m[1]["ack"]:
                        self._zsend(z_init(self.zid, WAI_PEER, ack=True, batch=1457, cookie=b"cookie!"))
                    elif m[0] == "open" and not m[1]["ack"]:
                        assert m[1]["cookie"] == b"cookie!"
                        self._zsend(z_open(10000, self.tx_sn, ack=True))
                    elif m[0] == "decl_sub":
                        self.subs.append(m[1])
                    elif m[0] == "put":
                        assert m[2] == ENC_APP_PROTOBUF
                        self._sample(m[1], m[3])
            elif t == MZ_READY and v == self.gen:
                self.ucp.write(mz_ctl(MZ_READY, v))

    def _sample(self, topic, payload):
        kind, body = env_parse(payload)
        if topic == TOPIC_SEC_APP:
            if kind == "ctl":
                t, pid, rid, pl = ss.ctl_decode(body)
                assert t == ss.T_HELLO_APP and pid == self.pair_id
                dn, sid = os.urandom(32), os.urandom(8)
                k0, k1, th = ss.derive(ss.CH_ZENOH, self.priv, pid, rid, self.app_pub, self.pub, pl, dn, sid, self.app_pub)
                self.chan = ss.SecureChannel(ss.CH_ZENOH, 1, pid, rid, sid, th, k0, k1)
                self._put(TOPIC_SEC_DEV, env_ctl(ss.ctl_encode(ss.T_HELLO_DEV, pid, rid, dn + sid)))
            else:
                msg = self.chan.open(body, topic=aad_suffix(TOPIC_SEC_APP))
                t, pid, rid, pl = ss.ctl_decode(msg)
                assert t == ss.T_CONFIRM_APP and pl == self.chan.th
                ok = ss.ctl_encode(ss.T_CONFIRM_DEV, pid, rid, self.chan.th)
                self._put(TOPIC_SEC_DEV, env_sealed(self.chan.seal(ok, topic=aad_suffix(TOPIC_SEC_DEV))))
            return
        assert kind == "sealed"
        top = pb_decode(self.chan.open(body, topic=aad_suffix(topic)))
        seq = pb_decode(top[1][0])[1][0]
        d = {k: v[0] for k, v in pb_decode(top[2][0]).items()}
        path = topic[len("app"):-len("_req")]
        if path == P_CONNECT:
            ssid, psk = d[2][:d[1]], d[4][:d[3]]
            # like the real Beni (live 2026-11-16): real-length ssid/psk matching ssidLen/pskLen, no padding
            assert len(d[2]) == d[1] <= 32 and len(d[4]) == d[3] <= 64 and len(d[7]) == 16
            self.creds, rsp = (ssid, psk, d[5], d[7]), pb_u32(1, 0) + pb_u32(2, len(ssid)) + pb_bytes(3, _fixed(ssid, 32, "s")) + pb_bytes(4, b"\0" * 6)
        elif path == P_START:
            assert d[1] == 2 and d[3] == self.creds[3] and len(d[5]) == d[4] <= 128
            rsp = pb_u32(1, 0 if self.creds else 2) + pb_u32(2, 60) + pb_bytes(3, b"\0" * 6) + pb_u32(4, 90) + pb_bytes(5, d[3])
        elif path == P_COMMIT:
            self.prov = d[3]
            rsp = pb_u32(1, 0) + pb_u32(2, 60) + pb_bytes(3, b"\0" * 6) + pb_u32(4, 90) + pb_bytes(5, d[3])
        elif path == P_RESULT:
            rsp = (pb_u32(1, 0) + pb_u32(2, 1) + pb_u32(3, 3) + pb_u32(4, 0) + pb_bytes(5, d[1]) +
                   pb_u32(6, len(self.creds[0])) + pb_bytes(7, _fixed(self.creds[0], 32, "s")) + pb_bytes(8, bytes([192, 168, 1, 77])) +
                   pb_u32(9, 36) + pb_u32(10, 2 * 55 - 1) + pb_bytes(11, b"\0" * 4))
        else:
            return
        rt = rsp_topic(path)
        self._put(rt, env_sealed(self.chan.seal(wrap_req(seq, rsp), topic=aad_suffix(rt))))


def selftest(loss=0.08, seed=1, quiet=False):
    import random
    lossy = random.Random(seed)
    q = []                                             # (dst, dgram)
    app_id, dev_id = X25519PrivateKey.generate(), X25519PrivateKey.generate()
    pair_id = os.urandom(16)
    pub = lambda k: k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    trace = []
    def to_dev(d):
        trace.append(("A>", d))
        if lossy.random() >= loss: q.append(("dev", d))
    def to_app(d):
        trace.append(("<B", d))
        if lossy.random() >= loss: q.append(("app", d))
    app = AppCore(to_dev, app_id, pair_id, pub(dev_id), log=(lambda s: None) if quiet else (lambda s: print("  app:", s)))
    dev = FakeBeni(to_app, dev_id, pub(app_id), pair_id)

    def pump(secs=3.0, until=None):
        t0 = time.monotonic()
        while time.monotonic() - t0 < secs:
            while q:
                dst, d = q.pop(0)
                (dev if dst == "dev" else app).on_dgram(d)
            if until and until():
                return True
            app.tick(); dev.ucp.tick()
            time.sleep(0.01)
        return until() if until else True

    global UCP_RTO
    UCP_RTO = 0.05                                     # speed up retransmits for the lossy test pipe
    app.start()
    assert pump(8, lambda: app.state == "ready"), app.state
    print("  first datagrams:", trace[0][1], "|", trace[1][1], "|", trace[2][1].hex(" "))
    uuid = os.urandom(16)
    s1 = app.request(P_CONNECT, nm_wifi_connect_data(b"HOMEWIFI", b"correct horse", SECURITY["wpa2"], uuid))
    assert pump(5, lambda: s1 in app.responses)
    print("  ", describe_rsp(P_CONNECT, app.responses[s1][1]))
    s2 = app.request(P_START, nm_provision_start_data(uuid, b"mqtt://192.168.1.50:1883"))
    assert pump(5, lambda: s2 in app.responses)
    print("  ", describe_rsp(P_START, app.responses[s2][1]))
    s3 = app.request(P_COMMIT, nm_provision_commit_data(uuid))
    assert pump(5, lambda: s3 in app.responses)
    print("  ", describe_rsp(P_COMMIT, app.responses[s3][1]))
    s4 = app.request(P_RESULT, nm_provision_result_data(uuid))
    assert pump(5, lambda: s4 in app.responses)
    print("  ", describe_rsp(P_RESULT, app.responses[s4][1]))
    # golden bytes for the pieces that are pure functions
    assert mz_ctl(MZ_OPEN, 1) == bytes.fromhex("a400000001")
    assert mz_data(1, b"\x04")[:5] == bytes.fromhex("a700010100")
    assert ucp_segment(b"ab", flags=FLAGS_DDS_REL, sn=7, una=3, ts=0).hex() == "510f030007000e00000000006162"
    assert env_ctl(b"\x01" * 3) == bytes.fromhex("2a03010101")
    assert env_sealed(b"\x00" * 32)[:4] == bytes.fromhex("18012220")
    assert aad_suffix("app/security/session")[:2] == b"\x00\x14" and aad_suffix("x")[-22:-20] == b"\x00\x14"
    w = wrap_req(5, nm_wifi_connect_data(b"AB", b"12345678", 3, b"\x11" * 16))
    # real-length encoding Beni accepts (live 2026-11-16): ssid "AB" (2 B), psk 8 B, security 3, timeout 0, uuid, resv[4]
    assert w == bytes.fromhex("0a020805122e08021202414218082208313233343536373828033000"
                              "3a101111111111111111111111111111111142040000000000"[:-2]), w.hex()
    print("selftest OK (%d datagrams, %d%% loss injected, seed %d)" % (len(trace), loss * 100, seed))


# ============================================================== live runner
def live(argv):
    import argparse, threading
    ap = argparse.ArgumentParser(description="drive Beni's SoftAP provisioning")
    ap.add_argument("--pair", default=os.path.join(BENI_DIR, ".beni_pair.json"))
    ap.add_argument("--ip", default=BENI_IP)
    ap.add_argument("--port", type=int, default=UCP_PORT,
                    help="UCP port; point --ip/--port at a phone's UDP relay to provision through it")
    ap.add_argument("--ssid"); ap.add_argument("--psk")
    ap.add_argument("--security", default=None, choices=list(SECURITY),
                    help="overrides the creds file (default: file value, else wpa2). LIVE: wpa3 -> supplicantFail")
    ap.add_argument("--mqtt", default=None, help="mqtt endpoint string for provision_start (required by the app)")
    ap.add_argument("--only-session", action="store_true", help="stop after the secure session is READY")
    ap.add_argument("--probe", action="append", default=[], metavar="PATH",
                    help="read-only request with EMPTY data after READY, e.g. /cmd/common/get_version (repeatable)")
    ap.add_argument("--creds", help="JSON {ssid, psk, security} written by the user (psk is never printed)")
    ap.add_argument("--attest", nargs="?", const="random", metavar="CHALLENGE_HEX",
                    help="ask Beni to sign a 32-byte challenge (default: random, local test). "
                         "DeviceSecurityDeviceAttestReqData{1: challenge} (BuilderInfo 0xf630a4). Read-only.")
    ap.add_argument("--result", nargs="?", const="last", metavar="UUID_HEX",
                    help="read-only: ask wifi_provision_result for a uuid (default: last run's, $BENI_DIR/.beni_provision.json)")
    ap.add_argument("--connect-variants", default=None, metavar="LIST",
                    help="diagnostic: send ONLY wifi_connect (stores creds, no network switch) in these encodings, "
                         "comma-separated from app,exact,min,bare; needs --creds")
    ap.add_argument("--stats", action="store_true", help="print UCP counters once a second")
    ap.add_argument("--pad", type=int, action="append", default=[],
                    help="diagnostic: re-send each --probe with an unknown field 15 of N zero bytes (repeatable)")
    ap.add_argument("--idle", type=float, default=0, help="seconds to sit idle after READY before probes")
    ap.add_argument("--yes", action="store_true", help="actually send wifi_connect/start/commit")
    ap.add_argument("--diag", action="store_true",
                    help="read-only first: last provision result, saved network (wifi_scan recentSsid; the "
                         "passphrase is only compared with --creds, never printed), switch-to-station result")
    ap.add_argument("--recent", action="store_true",
                    help="provision with the network Beni itself saved (wifi_scan recentSsid/recentPsk), like the "
                         "official app's 'recent Wi-Fi' flow; --creds is only the fallback if Beni has none")
    ap.add_argument("--switch", action="store_true",
                    help="send nm/wifi_switch_to_station (no fields: the app has no schema for it) and report "
                         "whether the AP session drops; experimental, for the reboot test")
    a = ap.parse_args(argv)
    if a.creds:
        c = json.load(open(os.path.expanduser(a.creds)))
        a.ssid, a.psk = a.ssid or c["ssid"], a.psk or c["psk"]
        a.security = a.security or c.get("security")
    a.security = a.security or "wpa2"
    if a.security not in SECURITY:
        print("unknown security %r (one of %s)" % (a.security, ", ".join(SECURITY))); return 2
    if a.yes and not a.mqtt:
        print("--yes needs --mqtt (a bare broker hostname, e.g. cn-mqtttest.mondorobotics.com)"); return 2
    if a.yes and not a.recent and not (a.ssid and a.psk is not None):
        print("--yes needs ssid + psk (or --creds) and --mqtt"); return 2
    d = json.load(open(a.pair))
    priv = X25519PrivateKey.from_private_bytes(bytes.fromhex(d["identity_priv"]))
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)   # robot may push ~10 Mbit/s video
    s.connect((a.ip, a.port)); s.settimeout(0.05)
    core = AppCore(s.send, priv, bytes.fromhex(d["pair_id"]), bytes.fromhex(d["device_pub"]),
                   log=lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))

    last_stats = [time.monotonic()]

    def run_until(cond, secs):
        t0 = time.monotonic()
        while time.monotonic() - t0 < secs:
            try:
                core.on_dgram(s.recv(1500))
            except (socket.timeout, ConnectionRefusedError):
                pass
            core.tick()
            if a.stats and time.monotonic() - last_stats[0] >= 1.0:
                last_stats[0] = time.monotonic()
                print(time.strftime("%H:%M:%S"), "[ucp]", core.ucp.stats(), "state=%s" % core.state, flush=True)
            if cond():
                return True
        return False

    core.start()
    if not run_until(lambda: core.state == "ready", 20):
        print("secure session not READY (state=%s)" % core.state); core.close(); return 1
    if a.idle:
        run_until(lambda: False, a.idle)
    if a.diag:
        rec = os.path.join(BENI_DIR, ".beni_provision.json")
        uh = json.load(open(rec))["uuid"] if os.path.exists(rec) else None
        jobs = [("provision_result", P_RESULT, nm_provision_result_data(bytes.fromhex(uh)) if uh else None),
                ("wifi_scan", P_SCAN, nm_scan_data()),
                ("switch_to_station_result", P_SWITCH_RESULT, b"")]
        for name, path, data in jobs:
            if data is None:
                print("diag %s: skipped (no $BENI_DIR/.beni_provision.json)" % name); continue
            seq = core.request(path, data)
            if not run_until(lambda: seq in core.responses, 8):
                print("diag %s: no response in 8 s" % name); continue
            d = core.responses[seq][1]
            if path == P_SCAN:
                print("diag", describe_scan(d, a.psk.encode() if a.psk else None))
            elif path == P_RESULT:
                print("diag provision_result uuid=%s -> %s" % (uh, describe_rsp(P_RESULT, d)))
            else:
                print("diag %s -> %s" % (name, {k: (v.hex() if isinstance(v, bytes) else v) for k, v in d.items()}))
    if a.recent and a.yes:
        seq = core.request(P_SCAN, nm_scan_data())
        d = core.responses[seq][1] if run_until(lambda: seq in core.responses, 8) else {}
        rs, rp = d.get(7, b"")[:d.get(6, 0)], d.get(9, b"")[:d.get(8, 0)]
        if rs and len(rp) >= 8:
            a.ssid, a.psk = rs.decode("utf-8", "replace"), rp.decode("utf-8", "replace")
            print("using Beni's own saved network %r (passphrase %d B, not shown)" % (a.ssid, len(rp)))
        elif a.ssid and a.psk:
            print("Beni has no saved passphrase; falling back to --creds for %r" % a.ssid)
        else:
            print("Beni has no saved network and no --creds were given"); core.close(); return 4
    if a.switch:
        seq = core.request(P_SWITCH, b"")
        ok = run_until(lambda: seq in core.responses, 8)
        print("switch_to_station -> %s" % ({k: (v.hex() if isinstance(v, bytes) else v)
                                            for k, v in core.responses[seq][1].items()} if ok else "no response in 8 s"))
        core.close(); return 0 if ok else 3
    if a.result:
        uh = a.result if a.result != "last" else json.load(open(os.path.join(BENI_DIR, ".beni_provision.json")))["uuid"]
        seq = core.request(P_RESULT, nm_provision_result_data(bytes.fromhex(uh)))
        ok = run_until(lambda: seq in core.responses, 8)
        print("wifi_provision_result uuid=%s -> %s" % (uh, describe_rsp(P_RESULT, core.responses[seq][1]) if ok
                                                       else "no response in 8 s"))
        if ok:
            print("  raw fields:", {k: (v.hex() if isinstance(v, bytes) else v) for k, v in core.responses[seq][1].items()})
        core.close(); return 0
    if a.connect_variants:
        ss, pw, sec = a.ssid.encode(), a.psk.encode(), SECURITY[a.security]
        enc = {
            "app": lambda u: nm_wifi_connect_data(ss, pw, sec, u),
            "exact": lambda u: (pb_u32(1, len(ss)) + pb_bytes(2, ss) + pb_u32(3, len(pw)) + pb_bytes(4, pw) +
                                pb_u32(5, sec) + pb_u32(6, 0) + pb_bytes(7, u) + pb_bytes(8, b"\0" * 4)),
            "min": lambda u: pb_u32(1, len(ss)) + pb_bytes(2, ss) + pb_u32(3, len(pw)) + pb_bytes(4, pw) + pb_u32(5, sec),
            "bare": lambda u: pb_bytes(2, ss) + pb_bytes(4, pw),
        }
        for name in a.connect_variants.split(","):
            u = os.urandom(16)
            data = enc[name](u)
            seq = core.request(P_CONNECT, data)
            ok = run_until(lambda: seq in core.responses, 6)
            print("wifi_connect variant=%-5s data=%3d B -> %s" % (
                name, len(data), describe_rsp(P_CONNECT, core.responses[seq][1]) if ok else "no response"))
            if ok:
                break
        core.close(); return 0
    if a.attest:
        ch = os.urandom(32) if a.attest == "random" else bytes.fromhex(a.attest)
        assert len(ch) == 32, "challenge must be 32 bytes"
        seq = core.request("/cmd/security/device_attest", pb_bytes(1, ch))
        if run_until(lambda: seq in core.responses, 8):
            _, d = core.responses[seq]
            summary = {k: (len(v) if isinstance(v, bytes) else v) for k, v in d.items()}
            print("device_attest challenge=%s -> fields (bytes shown as length): %s" % (ch.hex(), summary))
            der = max((v for v in d.values() if isinstance(v, bytes)), key=len, default=b"")
            out = os.path.join(BENI_DIR, "beni_attest.json")
            with open(out, "w") as f:
                json.dump({"challenge": ch.hex(), "fields": {str(k): (v.hex() if isinstance(v, bytes) else v)
                                                             for k, v in d.items()}}, f, indent=1)
            print("saved %s" % out)
            try:
                from cryptography import x509
                c = x509.load_der_x509_certificate(der.rstrip(b"\0") if der else b"")
                print("cert subject=%s issuer=%s not_after=%s key=%s" % (
                    c.subject.rfc4514_string(), c.issuer.rfc4514_string(), c.not_valid_after_utc,
                    type(c.public_key()).__name__))
            except Exception as e:
                print("(largest field is not a plain DER cert: %s)" % e)
        else:
            print("device_attest: no response in 8 s")
    results = {}
    jobs = [(p, b"", "") for p in a.probe] + [(p, pb_bytes(15, b"\0" * n), " +pad%d" % n) for n in a.pad for p in a.probe]
    for path, data, tag in jobs:                        # read-only requests (validation)
        seq = core.request(path, data)
        if tag:
            print("%s%s: plaintext request %d B" % (path, tag, len(wrap_req(seq, data))))
        path = path + tag
        if run_until(lambda: seq in core.responses, 6):
            topic, d = core.responses[seq]
            shown = {k: (v.decode(errors="replace") if isinstance(v, bytes) and all(32 <= c < 127 or c in (9, 10, 13) for c in v)
                         else v.hex() if isinstance(v, bytes) else v) for k, v in d.items()}
            results[path] = {"topic": topic, "fields": {str(k): v for k, v in shown.items()}}
            line = "%s -> %s" % (path, shown)
            print(line if len(line) < 400 else line[:400] + " …(%d chars, full in results file)" % len(line))
        else:
            results[path] = None
            print("%s: no response in 6 s" % path)
    if a.probe:
        out = os.path.join(BENI_DIR, "beni_probe_results.json")
        with open(out, "w") as f:
            json.dump(results, f, indent=1)
        print("probe results saved to %s" % out)
    if a.only_session or not a.yes:
        print("session READY; dry run (pass --ssid --psk --mqtt --yes to provision)"); core.close(); return 0
    uuid = os.urandom(16)
    rec = os.path.join(BENI_DIR, ".beni_provision.json")          # not secret: lets us query the result later
    with open(rec, "w") as f:
        json.dump({"uuid": uuid.hex(), "ssid": a.ssid, "security": a.security, "mqtt": a.mqtt, "at": time.time()}, f)
    print("provisioning ssid=%r security=%s mqtt=%s uuid=%s (psk %d chars, not shown)"
          % (a.ssid, a.security, a.mqtt, uuid.hex(), len(a.psk)))
    for path, data, secs in ((P_CONNECT, nm_wifi_connect_data(a.ssid.encode(), a.psk.encode(), SECURITY[a.security], uuid), 6),
                             (P_START, nm_provision_start_data(uuid, a.mqtt.encode()), 6),
                             (P_COMMIT, nm_provision_commit_data(uuid), 6)):
        seq = core.request(path, data)
        ok = run_until(lambda: seq in core.responses, secs)
        print(describe_rsp(path, core.responses[seq][1]) if ok else "%s: no response (expected for commit if the AP dropped)" % path)
        if ok and core.responses[seq][1].get(1, 0) != 0:
            break
    print("uuid=%s  (query later with wifi_provision_result if the AP comes back)" % uuid.hex())
    core.close(); return 0

# ============================================================== UCP<->TCP bridge for zenoh-python (UNTESTED)
def bridge(argv):
    """Expose Beni's zenoh session as a plain zenoh TCP endpoint on 127.0.0.1:7447.
    Works because an a7 frame's payload is exactly zenoh's TCP stream framing (u16 LE len|batch).
    Then e.g.:  zenoh.open(cfg) with mode=client, connect.endpoints=["tcp/127.0.0.1:7447"],
    scouting.multicast.enabled=false, and do the security session with env_ctl/env_sealed/
    aad_suffix + beni_secure_session.SecureChannel(CH_ZENOH, ...) from this module."""
    import argparse, select
    ap = argparse.ArgumentParser(); ap.add_argument("--ip", default=BENI_IP)
    ap.add_argument("--listen", type=int, default=7447); a = ap.parse_args(argv)
    ls = socket.socket(); ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind(("127.0.0.1", a.listen)); ls.listen(1)
    print("waiting for zenoh client on tcp/127.0.0.1:%d" % a.listen)
    tcp, _ = ls.accept()
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20); u.connect((a.ip, UCP_PORT))
    gen, mz, mzhb, sent_ready, tbuf = 1, MzParser(), MzParser(), [False], b""

    def from_robot(data, parser):
        for t, v, batch in parser.feed(data):
            if t == MZ_DATA and v == gen:
                tcp.sendall(struct.pack("<H", len(batch)) + batch)
                if not sent_ready[0] and batch[0] & 0x1F == T_OPEN and batch[0] & FA:
                    ep.write(mz_ctl(MZ_READY, gen)); sent_ready[0] = True      # app sends a5 after open+declares
            elif t == MZ_CLOSE:
                print("robot a6 close"); raise SystemExit(1)

    ep = UcpEndpoint(u.send, lambda d: from_robot(d, mz), lambda d: d[:1] == b"\xa7" and from_robot(d, mzhb))
    t0 = time.monotonic()
    while not ep.connected:
        if time.monotonic() - t0 > 10:
            print("no ucp:ack"); return 1
        ep.client_sync()
        r, _, _ = select.select([u], [], [], 0.3)
        if r:
            ep.on_dgram(u.recv(1500))
    ep.write(mz_ctl(MZ_OPEN, gen)); print("UCP up, a4 sent; relaying")
    while True:
        r, _, _ = select.select([u, tcp], [], [], 0.05)
        if u in r:
            try:
                ep.on_dgram(u.recv(1500))
            except ConnectionRefusedError:
                pass
        if tcp in r:
            d = tcp.recv(65536)
            if not d:
                ep.write(mz_ctl(MZ_CLOSE, gen)); u.send(UCP_LEAVE); return 0
            tbuf += d
            while len(tbuf) >= 2 and len(tbuf) >= 2 + struct.unpack("<H", tbuf[:2])[0]:
                n = struct.unpack("<H", tbuf[:2])[0]
                ep.write(mz_data(gen, tbuf[2:2 + n])); tbuf = tbuf[2 + n:]
        ep.tick()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "live":
        sys.exit(live(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "bridge":
        sys.exit(bridge(sys.argv[2:]))
    selftest()
