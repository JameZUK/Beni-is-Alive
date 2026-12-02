#!/usr/bin/env python3
"""Emit byte-exact vectors for the AP self-provisioning codecs (UCP / MZU / zenoh / envelope /
protobuf / nm_*), treating scripts/beni/beni_ap_session.py as ground truth, so the Kotlin port
(android .../onboarding/{Ucp,Zenoh,Provision}.kt) can assert equality in ProvisionTest.

Run: app/gateway/.venv/bin/python -I scripts/beni/genvectors_ap.py > android/app/src/test/kotlin/uk/co/jmuk/beni/onboarding/ApVectors.kt
All non-deterministic inputs (ts, randomness) are pinned to fixed values.
"""
import importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))  # scripts/beni -> repo root
sys.path.insert(0, os.path.join(ROOT, "app", "gateway"))
spec = importlib.util.spec_from_file_location("beni_ap_session", os.path.join(HERE, "beni_ap_session.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
from beni import secure_session as ss
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

H = bytes.fromhex
def hx(b): return b.hex()

v = {}

# ---- UCP segment framing (ts pinned)
v["ucp_segment"] = [
    {"payload": hx(b""), "flags": 0x12, "sn": 0, "una": 0, "ts": 0, "out": hx(m.ucp_segment(b"", flags=0x12, sn=0, una=0, ts=0))},
    {"payload": hx(b"hello"), "flags": 0x0F, "sn": 3, "una": 7, "ts": 0x01020304,
     "out": hx(m.ucp_segment(b"hello", flags=0x0F, sn=3, una=7, ts=0x01020304))},
    {"payload": hx(b"\xa4\x00\x00\x00\x01"), "flags": 0x0F, "sn": 65535, "una": 1, "ts": 0xFFFFFFFF,
     "out": hx(m.ucp_segment(b"\xa4\x00\x00\x00\x01", flags=0x0F, sn=65535, una=1, ts=0xFFFFFFFF))},
]
# bak_trailer is produced inside UcpEndpoint.ack(); check the raw trailer shape for a couple of hold sets
import struct
def bak(rcv_nxt, holds):
    w1 = w2 = 0
    for s in holds:
        d = (s - rcv_nxt) & 0xFFFF
        if 1 <= d <= 32: w1 |= 1 << (d - 1)
        elif 33 <= d <= 64: w2 |= 1 << (d - 33)
    return struct.pack("<BHII", 5, rcv_nxt & 0xFFFF, w1, w2)
v["bak_trailer"] = [
    {"rcv_nxt": 0, "holds": [], "out": hx(bak(0, []))},
    {"rcv_nxt": 5, "holds": [6, 8, 38], "out": hx(bak(5, [6, 8, 38]))},
]

# ---- MZU
v["mz_ctl"] = [{"t": t, "gen": g, "out": hx(m.mz_ctl(t, g))} for t, g in [(1, 1), (2, 1), (3, 7), (1, 0xABCDEF01)]]
v["mz_data"] = [{"gen": 1, "batch": hx(b"\x01\x02\x03"), "out": hx(m.mz_data(1, b"\x01\x02\x03"))},
                {"gen": 0x1234, "batch": hx(b"z" * 40), "out": hx(m.mz_data(0x1234, b"z" * 40))}]

# ---- zenoh varints + codec
v["zint"] = [{"n": n, "out": hx(m.zint(n))} for n in [0, 1, 127, 128, 255, 16384, 1457, 0x0FFFFFFF, 0xFFFFFFFF]]
v["zbytes"] = [{"b": hx(b"abc"), "out": hx(m.zbytes(b"abc"))}, {"b": hx(b""), "out": hx(m.zbytes(b""))}]
ZID = H("000102030405060708090a0b0c0d0e0f")
v["z_init"] = [{"zid": hx(ZID), "wai": 2, "batch": 1457, "out": hx(m.z_init(ZID, 2, batch=1457))}]
v["z_open"] = [{"lease_ms": 10000, "isn": 0x01234567, "out": hx(m.z_open(10000, 0x01234567))}]
v["z_keepalive"] = [{"out": hx(m.z_keepalive())}]
v["z_close"] = [{"out": hx(m.z_close())}]
v["z_frame"] = [{"sn": 5, "msgs": hx(b"\x01\x02"), "out": hx(m.z_frame(5, b"\x01\x02"))}]
v["n_declare_subscriber"] = [{"sub_id": 1, "key": "device/**", "out": hx(m.n_declare_subscriber(1, "device/**"))}]
v["n_put"] = [{"key": "app/security/session", "payload": hx(b"\x2a\x03\x01\x01\x01"),
               "out": hx(m.n_put("app/security/session", b"\x2a\x03\x01\x01\x01"))}]

# ---- security envelope
v["lp16"] = [{"b": hx(b"abc"), "out": hx(m.lp16(b"abc"))}]
v["aad_suffix"] = [{"topic": t, "out": hx(m.aad_suffix(t))} for t in ["app/security/session", "app/cmd/nm/wifi_connect_req"]]
v["env_ctl"] = [{"ctl": hx(b"\x01\x02\x03"), "out": hx(m.env_ctl(b"\x01\x02\x03"))}]
v["env_sealed"] = [{"record": hx(b"\x00" * 32), "out": hx(m.env_sealed(b"\x00" * 32))}]

# ---- protobuf + nm_*
v["pb_u32"] = [{"tag": 1, "val": 300, "out": hx(m.pb_u32(1, 300))}]
v["pb_bytes"] = [{"tag": 2, "b": hx(b"xy"), "out": hx(m.pb_bytes(2, b"xy"))}]
v["wrap_req"] = [{"seq": 5, "data": hx(b"\x08\x01"), "out": hx(m.wrap_req(5, b"\x08\x01"))}]
UUID = H("00112233445566778899aabbccddeeff")
v["nm_wifi_connect_data"] = [{"ssid": hx(b"JMUK"), "psk": hx(b"password12"), "security": 3, "uuid": hx(UUID),
                              "out": hx(m.nm_wifi_connect_data(b"JMUK", b"password12", 3, UUID))}]
v["nm_provision_start_data"] = [{"uuid": hx(UUID), "mqtt": hx(b"cn-mqtttest.mondorobotics.com"),
                                 "out": hx(m.nm_provision_start_data(UUID, b"cn-mqtttest.mondorobotics.com"))}]
v["nm_provision_commit_data"] = [{"uuid": hx(UUID), "out": hx(m.nm_provision_commit_data(UUID))}]
v["nm_provision_result_data"] = [{"uuid": hx(UUID), "out": hx(m.nm_provision_result_data(UUID))}]
v["nm_scan_data"] = [{"max_count": 4, "out": hx(m.nm_scan_data(4))}]
v["topics"] = [{"path": p, "req": m.req_topic(p), "rsp": m.rsp_topic(p)} for p in [m.P_CONNECT, m.P_START, m.P_COMMIT, m.P_RESULT]]

# ---- security ch=2 derive + seal (reuses beni_secure_session, same as BLE but CH_ZENOH + topic AAD)
APP_PRIV = H("a0" * 32)
DEV_PRIV = H("b1" * 32)
app_priv = X25519PrivateKey.from_private_bytes(APP_PRIV)
dev_priv = X25519PrivateKey.from_private_bytes(DEV_PRIV)
app_pub = app_priv.public_key().public_bytes_raw()
dev_pub = dev_priv.public_key().public_bytes_raw()
PAIR = H("11" * 16); REQ = 0x01020304
APP_N = H("22" * 32); DEV_N = H("33" * 32); SID = H("44" * 8)
k0, k1, th = ss.derive(ss.CH_ZENOH, app_priv, PAIR, REQ, app_pub, dev_pub, APP_N, DEV_N, SID, dev_pub)
v["derive_ch2"] = [{"app_priv": hx(APP_PRIV), "pair_id": hx(PAIR), "req_id": REQ, "app_pub": hx(app_pub),
                    "dev_pub": hx(dev_pub), "app_nonce": hx(APP_N), "dev_nonce": hx(DEV_N), "sid": hx(SID),
                    "k0": hx(k0), "k1": hx(k1), "th": hx(th)}]
chan = ss.SecureChannel(ss.CH_ZENOH, 0, PAIR, REQ, SID, th, k0, k1)
topic = "app/security/session"
rec0 = chan.seal(b"\x2a\x03\x01\x01\x01", topic=m.aad_suffix(topic))  # seq 0
rec1 = chan.seal(b"\x2a\x03\x02\x02\x02", topic=m.aad_suffix(topic))  # seq 1
v["seal_ch2"] = [{"k0": hx(k0), "k1": hx(k1), "sid": hx(SID), "th": hx(th), "pair_id": hx(PAIR), "req_id": REQ,
                  "topic": topic, "plain0": hx(b"\x2a\x03\x01\x01\x01"), "rec0": hx(rec0),
                  "plain1": hx(b"\x2a\x03\x02\x02\x02"), "rec1": hx(rec1)}]

def kstr(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'

# Emit a Kotlin object so the JVM unit test needs no JSON parser. Every value is a string.
out = ['package uk.co.jmuk.beni.onboarding', '',
       '// GENERATED by scripts/beni/genvectors_ap.py from scripts/beni/beni_ap_session.py — do not edit.',
       'object ApVectors {', '    val v: Map<String, List<Map<String, String>>> = mapOf(']
for group, cases in v.items():
    out.append('        %s to listOf(' % kstr(group))
    for case in cases:
        pairs = ', '.join('%s to %s' % (kstr(k), kstr(val)) for k, val in case.items())
        out.append('            mapOf(%s),' % pairs)
    out.append('        ),')
out.append('    )')
out.append('}')
sys.stdout.write('\n'.join(out) + '\n')
