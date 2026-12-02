#!/usr/bin/env python3
"""
beni_secure_session.py - reference model of the Mondo app's BLE "secure" (advert security
version 1) transport, reconstructed STATICALLY from libapp.so (Dart AOT, VM addr == file off).
No BLE / network code here: pure encode/decode + crypto, plus a two-party self-test
(`python3 -I beni_secure_session.py`).

Carriage (all on the existing GATT pipe, NO UCP, NO zenoh over BLE):
  ProtocolV0 frame  55 | len | flag | cmd | payload | crc8      (len = whole frame, crc8 poly 0x2F init 0x99)
    flag 0x00 = plaintext, flag 0x04 = AES-GCM security record   (builder 0x118b468)
    cmd 0x55 = app->device security control, 0x56 = device->app security control
  Plaintext control (types 1..5, 0x7f) = V0 payload of a flag-0 frame on cmd 0x55/0x56.
  After key derivation: control types 6/7 and ALL business cmds (0x50/0x51/0x52/0x54...) are
  flag-0x04 frames whose payload is a security record (below). Frames are written raw to FFF1,
  split only by the session chunk size (no per-chunk header); <=255 B so one write at MTU 517.

Evidence (addresses in libapp.so):
  control encode 0x6d3d84 / decode 0x6e0408, type allowlist 0x6e02e4
  V0 secure header 0x6e0000, V0 frame builder 0x118b468, BLE inbound dispatch 0x15c5418
  TIb.sendControl 0x11ceea8 (cmd 0x55 flag 0), TIb.sendReady 0x15e2d04, TIb.sendBusiness 0x15f1204
  handshake driver 0x1305300, start 0x1302e0c, KEY send 0x6d4610, HELLO send 0x6d3c84, reqId 0x6d43c8
  KDF 0x13061a8 (transcript 0x6d9efc, info 0x6d9358, HKDF 0x13070b0), XNb ctor 0x6d8634
  seal 0x12d3144 (AAD 0x667aac/0x668000/0x667d5c, nonce 0x6679cc, record 0x664d84)
  open 0x130befc, confirm check 0x6e00f8, AES block 0x6666cc / key sched 0x66732c (AES-256-GCM)
"""
from __future__ import annotations
import hashlib, hmac, os, struct
from dataclasses import dataclass, field

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives import serialization

# ---------------------------------------------------------------- ProtocolV0 framing
SOF = 0x55
FLAG_PLAIN, FLAG_SECURE = 0x00, 0x04
CMD_SEC_APP, CMD_SEC_DEV = 0x55, 0x56          # security-session control, per direction
CH_BLE, CH_ZENOH = 1, 2                          # "channel" byte (TIb kind()==1 on BLE)
DIR_APP, DIR_DEV = 0, 1

def _crc_table(poly=0x2F):
    t = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = ((c << 1) ^ poly) & 0xFF if c & 0x80 else (c << 1) & 0xFF
        t.append(c)
    return t
_TBL = _crc_table()

def crc8(data: bytes, init=0x99) -> int:
    c = init
    for b in data:
        c = _TBL[(c ^ b) & 0xFF]
    return c

def v0_frame(cmd: int, payload: bytes, secure: bool = False) -> bytes:
    n = len(payload) + 5
    if n > 255:
        raise ValueError("V0 frame too long")            # "V0帧过长"
    head = bytes([SOF, n, FLAG_SECURE if secure else FLAG_PLAIN, cmd]) + payload
    return head + bytes([crc8(head)])

def v0_parse(buf: bytes):
    if len(buf) < 5 or buf[0] != SOF or buf[1] != len(buf):
        raise ValueError("bad V0 frame")
    if crc8(buf[:-1]) != buf[-1]:
        raise ValueError("crc")
    return buf[3], buf[2], buf[4:-1]                      # cmd, flag, payload

def v0_secure_header(cmd: int, plain_len: int) -> bytes:
    """0x6e0000: 4-byte header of a secure frame; also the AEAD AAD suffix."""
    if not (0 <= cmd <= 0xFF and 0 <= plain_len <= 0xDA):
        raise ValueError("V0 安全帧越界")
    return bytes([SOF, plain_len + 37, FLAG_SECURE, cmd])  # 37 = 5 (frame) + 32 (record)

# ---------------------------------------------------------------- security control messages
T_KEY_APP, T_KEY_DEV, T_STATUS, T_HELLO_APP, T_HELLO_DEV, T_CONFIRM_APP, T_CONFIRM_DEV, T_ERROR = 1, 2, 3, 4, 5, 6, 7, 0x7F
PLEN = {1: 32, 2: 32, 3: 1, 4: 32, 5: 40, 6: 32, 7: 32, 0x7F: 2}
# plaintext allowed (0x6e02e4): (type) -> set of (channel, direction)
PLAIN_OK = {1: {(1, 0)}, 2: {(1, 1)}, 3: {(1, 1)}, 4: {(1, 0), (2, 0)}, 5: {(1, 1), (2, 1)},
            6: set(), 7: set(), 0x7F: {(1, 0), (1, 1), (2, 0), (2, 1)}}
STATUS = {1: "pending: awaiting on-robot confirmation (long-press power 2s)", 2: "rejected(6)", 3: "rejected(5)"}
ERRORS = {4: "identity", 7: "storage", 8: "notReady", 9: "timeout", 1: "rejected", 3: "rejected/unknown-pair (hello->key fallback on BLE)",
          5: "rejected", 6: "rejected", 10: "rejected"}

def ctl_encode(typ: int, pair_id: bytes, req_id: int, payload: bytes) -> bytes:
    """0x6d3d84: 01 01 type | pairId[16] | reqId u32 BE | payload[PLEN[type]]"""
    if typ not in PLEN or len(payload) != PLEN[typ]:
        raise ValueError("未知安全控制类型 / length")
    if len(pair_id) != 16 or not any(pair_id) or not (0 < req_id <= 0xFFFFFFFF):
        raise ValueError("无效配对或请求标识")
    return bytes([1, 1, typ]) + pair_id + struct.pack(">I", req_id) + payload

def ctl_decode(b: bytes):
    """0x6e0408 -> (type, pairId, reqId, payload)"""
    if len(b) > 63 or len(b) < 23 or b[0] != 1 or b[1] != 1:
        raise ValueError("无效安全控制头")
    typ = b[2]
    if typ not in PLEN or len(b) != 23 + PLEN[typ]:
        raise ValueError("无效安全控制长度")
    return typ, b[3:19], struct.unpack(">I", b[19:23])[0], b[23:]

# ---------------------------------------------------------------- key schedule (0x13061a8)
L_HS, L_KEY, L_AAD = b"MD-TS-HS\x00", b"MD-TS-KEY\x00", b"MD-TS-AAD\x00"

def transcript(ch, pair_id, req_id, app_pub, dev_pub, app_nonce, dev_nonce, session_id) -> bytes:
    """0x6d9efc"""
    assert len(app_pub) == len(dev_pub) == len(app_nonce) == len(dev_nonce) == 32 and len(session_id) == 8
    return (L_HS + bytes([1, 1, ch]) + pair_id + struct.pack(">I", req_id) +
            app_pub + dev_pub + app_nonce + dev_nonce + session_id)

def hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, n=32) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, t, i = b"", b"", 1
    while len(out) < n:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        out += t; i += 1
    return out[:n]

def derive(ch, my_priv: X25519PrivateKey, pair_id, req_id, app_pub, dev_pub, app_nonce, dev_nonce, session_id, peer_pub):
    shared = my_priv.exchange(X25519PublicKey.from_public_bytes(peer_pub))
    if not any(shared):
        raise ValueError("all-zero ECDH")
    salt = hashlib.sha256(app_nonce + dev_nonce).digest()
    th = hashlib.sha256(transcript(ch, pair_id, req_id, app_pub, dev_pub, app_nonce, dev_nonce, session_id)).digest()
    k = [hkdf_sha256(shared, salt, L_KEY + bytes([1, 1, ch, d]) + th) for d in (DIR_APP, DIR_DEV)]
    return k[0], k[1], th

# ---------------------------------------------------------------- AEAD records (XNb)
def aad_prefix(ch, direction, session_id, seq) -> bytes:
    """0x667d5c"""
    return L_AAD + bytes([1, 1, ch, direction, 1]) + session_id + struct.pack(">Q", seq)

def nonce(seq) -> bytes:
    """0x6679cc: 8 zero bytes || u32 BE seq   (seq <= 0xffffffff)"""
    return b"\x00" * 8 + struct.pack(">I", seq)

REPLAY_WINDOW = 4096      # records may arrive this far out of order

@dataclass
class SecureChannel:                      # mirrors XNb (cid 1901)
    ch: int
    role: int                             # 0 = app, 1 = device
    pair_id: bytes
    req_id: int
    session_id: bytes
    th: bytes                             # transcript hash = confirm payload
    k_app: bytes                          # direction 0 key (app->device)
    k_dev: bytes                          # direction 1 key (device->app)
    tx_seq: int = 0
    rx_seen: set = field(default_factory=set)   # seqs seen within REPLAY_WINDOW of the highest (replay check)
    rx_hi: int = -1                             # the highest seq opened
    rx_count: int = 0                           # records opened this session

    def _key(self, d): return self.k_app if d == DIR_APP else self.k_dev

    def seal(self, plain: bytes, v0hdr: bytes = None, topic: bytes = None) -> bytes:
        d, seq = self.role, self.tx_seq
        self.tx_seq += 1
        aad = aad_prefix(self.ch, d, self.session_id, seq) + (v0hdr if self.ch == CH_BLE else topic)
        ct = AESGCM(self._key(d)).encrypt(nonce(seq), plain, aad)      # ct || tag16
        return self.session_id + struct.pack(">Q", seq) + ct           # record, 0x664d84

    def open(self, rec: bytes, v0hdr: bytes = None, topic: bytes = None) -> bytes:
        d = 1 - self.role
        if len(rec) < 16 + 16:
            raise ValueError("record too short")
        sid, seq = rec[:8], struct.unpack(">Q", rec[8:16])[0]
        # replay: a seq seen before, or older than the window (a sliding window keeps this bounded: the set of
        # every seq of a days-long session grew by hundreds of MB)
        if (not hmac.compare_digest(sid, self.session_id) or seq in self.rx_seen
                or seq <= self.rx_hi - REPLAY_WINDOW):
            raise ValueError("session id / replay")
        aad = aad_prefix(self.ch, d, sid, seq) + (v0hdr if self.ch == CH_BLE else topic)
        pt = AESGCM(self._key(d)).decrypt(nonce(seq), rec[16:], aad)    # authenticated before it counts
        self.rx_seen.add(seq)
        self.rx_count += 1
        if seq > self.rx_hi:
            self.rx_hi = seq
        if len(self.rx_seen) > 2 * REPLAY_WINDOW:
            floor = self.rx_hi - REPLAY_WINDOW
            self.rx_seen = {x for x in self.rx_seen if x > floor}
        return pt

    # --- BLE helpers
    def frame_business(self, cmd: int, plain: bytes) -> bytes:          # 0x129e38c + 0x118b468
        hdr = v0_secure_header(cmd, len(plain))
        return v0_frame(cmd, self.seal(plain, v0hdr=hdr), secure=True)

    def frame_confirm(self) -> bytes:                                   # 0x11c72e8 (type 6 / 7)
        typ, cmd = (T_CONFIRM_APP, CMD_SEC_APP) if self.role == 0 else (T_CONFIRM_DEV, CMD_SEC_DEV)
        msg = ctl_encode(typ, self.pair_id, self.req_id, self.th)
        return v0_frame(cmd, self.seal(msg, v0hdr=v0_secure_header(cmd, len(msg))), secure=True)

    def open_frame(self, frame: bytes) -> tuple[int, bytes]:
        cmd, flag, payload = v0_parse(frame)
        if flag != FLAG_SECURE:
            raise ValueError("not a secure frame")
        return cmd, self.open(payload, v0hdr=frame[:4])

# ---------------------------------------------------------------- app-side state machine
def x25519_new():
    k = X25519PrivateKey.generate()
    return k, k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)

def new_req_id(prev=0):
    while True:
        r = struct.unpack(">I", os.urandom(4))[0]
        if r and r != prev:
            return r

class AppHandshake:
    """Mirror of _fzb (cid 2526). Persist: identity key (device_transport.v1.identity) and the
    per-(account,device) 'pair' row {id, devicePublicKey, state pending|approved|active}."""
    def __init__(self, id_priv=None, pair_id=None, device_pub=None, ch=CH_BLE):
        self.priv, self.pub = (id_priv, id_priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)) if id_priv else x25519_new()
        self.pair_id = pair_id or os.urandom(16)
        self.device_pub = device_pub
        self.ch, self.req_id, self.state, self.chan = ch, 0, None, None

    def start(self) -> bytes:                                   # 0x1302e0c: key if no devicePublicKey/pending, else hello
        return self._key() if self.device_pub is None else self._hello()

    def _key(self) -> bytes:                                    # 0x6d4610 (BLE only; 30 s timeout)
        self.state, self.req_id = "key", new_req_id(self.req_id)
        return v0_frame(CMD_SEC_APP, ctl_encode(T_KEY_APP, self.pair_id, self.req_id, self.pub))

    def _hello(self) -> bytes:                                  # 0x6d3c84 (10 s timeout)
        self.state, self.req_id = "hello", new_req_id(self.req_id)
        self.app_nonce = os.urandom(32)
        return v0_frame(CMD_SEC_APP, ctl_encode(T_HELLO_APP, self.pair_id, self.req_id, self.app_nonce))

    def on_frame(self, frame: bytes):
        """Returns (event, bytes_to_write_or_None). Mirrors driver 0x1305300 + inbound 0x15c5418."""
        cmd, flag, payload = v0_parse(frame)
        if cmd != CMD_SEC_DEV:
            if flag == FLAG_SECURE and self.chan:
                return ("business", self.chan.open_frame(frame))
            return ("ignored(plaintext non-0x56)", None)
        if flag == FLAG_SECURE:                                 # encrypted type 7 (ready)
            _, msg = self.chan.open_frame(frame)
            t, pid, rid, pl = ctl_decode(msg)
            ok = t == T_CONFIRM_DEV and rid == self.chan.req_id and hmac.compare_digest(pid, self.pair_id) and hmac.compare_digest(pl, self.chan.th)
            self.state = "active" if ok else "failed"
            return ("ready" if ok else "confirm-mismatch", None)
        t, pid, rid, pl = ctl_decode(payload)
        if rid != self.req_id or pid != self.pair_id:
            return ("ignored(stale reqId/pairId)", None)
        if t == T_ERROR:
            code = struct.unpack(">H", pl)[0]
            if code == 3 and self.state == "hello" and self.ch == CH_BLE:
                return ("error3->rekey", self._key())
            return ("error:%s" % ERRORS.get(code, "malformed"), None)
        if t == T_STATUS:
            v = pl[0]
            if v == 1 and self.state == "hello":
                return ("pending->rekey", self._key())
            return ("status:%s" % STATUS.get(v, "malformed"), None)
        if t == T_KEY_DEV and self.state == "key":             # store devicePublicKey, pair->approved
            self.device_pub = pl
            return ("approved", self._hello())
        if t == T_HELLO_DEV and self.state == "hello":
            dev_nonce, sid = pl[:32], pl[32:]
            k0, k1, th = derive(self.ch, self.priv, self.pair_id, self.req_id, self.pub, self.device_pub,
                                self.app_nonce, dev_nonce, sid, self.device_pub)
            self.chan = SecureChannel(self.ch, 0, self.pair_id, self.req_id, sid, th, k0, k1)
            self.state = "ready"
            return ("derived", self.chan.frame_confirm())        # resent every 2 s until type 7
        return ("unexpected type %d in %s" % (t, self.state), None)

# ---------------------------------------------------------------- self-test with a fake device
class FakeDevice:
    def __init__(self):
        self.priv, self.pub = x25519_new()
        self.app_pub = None
    def handle(self, frame: bytes):
        cmd, flag, payload = v0_parse(frame)
        if flag == FLAG_SECURE:
            if cmd == CMD_SEC_APP:
                _, msg = self.chan.open_frame(frame)
                t, pid, rid, pl = ctl_decode(msg); assert t == 6 and pl == self.chan.th
                return [self.chan.frame_confirm()]
            c, pt = self.chan.open_frame(frame)
            if c == 0x50:
                ssid, pw = b"Beni-TEST", b"passw0rd"
                return [self.chan.frame_business(0x51, bytes([len(ssid)]) + ssid + bytes([len(pw)]) + pw)]
            return []
        t, pid, rid, pl = ctl_decode(payload)
        if t == T_KEY_APP:
            self.app_pub, self.pair_id = pl, pid
            return [v0_frame(CMD_SEC_DEV, ctl_encode(T_STATUS, pid, rid, b"\x01")),     # pending (button)
                    v0_frame(CMD_SEC_DEV, ctl_encode(T_KEY_DEV, pid, rid, self.pub))]   # after long-press
        if t == T_HELLO_APP:
            dn, sid = os.urandom(32), os.urandom(8)
            k0, k1, th = derive(CH_BLE, self.priv, pid, rid, self.app_pub, self.pub, pl, dn, sid, self.app_pub)
            self.chan = SecureChannel(CH_BLE, 1, pid, rid, sid, th, k0, k1)
            return [v0_frame(CMD_SEC_DEV, ctl_encode(T_HELLO_DEV, pid, rid, dn + sid))]
        return []

def selftest():
    app, dev = AppHandshake(), FakeDevice()
    q = [app.start()]
    print("FIRST WRITE (FFF1, %d B): %s" % (len(q[0]), q[0].hex(" ")))
    while q:
        w = q.pop(0)
        print("  app->dev %-3d %s..." % (len(w), w[:8].hex(" ")))
        for r in dev.handle(w):
            ev, out = app.on_frame(r)
            print("  dev->app %-3d %s...  => %s" % (len(r), r[:8].hex(" "), ev))
            if out: q.append(out)
    assert app.state == "active", app.state
    req = app.chan.frame_business(0x50, b"")
    print("  app->dev 0x50 wifi-info req (%d B): %s" % (len(req), req.hex(" ")))
    for r in dev.handle(req):
        print("  dev->app 0x51 =>", app.on_frame(r))
    print("selftest OK")

if __name__ == "__main__":
    selftest()
