#!/usr/bin/env python3
"""Deterministic test vectors from the reference secure session (app/gateway/beni/secure_session.py), to pin the
Kotlin port (android SessionTest) byte-for-byte.  Run: python3 -I scripts/beni/genvectors.py"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "app", "gateway"))
from beni import secure_session as ss
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives import serialization

RAW = serialization.Encoding.Raw
PUB = serialization.PublicFormat.Raw
PRV = serialization.PrivateFormat.Raw
NE = serialization.NoEncryption()


def priv(seed):
    return X25519PrivateKey.from_private_bytes(seed)


app_seed = bytes(range(0, 32))
dev_seed = bytes(range(32, 64))
app_priv, dev_priv = priv(app_seed), priv(dev_seed)
app_pub = app_priv.public_key().public_bytes(RAW, PUB)
dev_pub = dev_priv.public_key().public_bytes(RAW, PUB)
pair_id = bytes.fromhex("0102030405060708090a0b0c0d0e0f10")
req_id = 0x11223344
app_nonce = bytes.fromhex("aa" * 32)
dev_nonce = bytes.fromhex("bb" * 32)
sid = bytes.fromhex("c1c2c3c4c5c6c7c8")

key_frame = ss.v0_frame(ss.CMD_SEC_APP, ss.ctl_encode(1, pair_id, req_id, app_pub))
hello_frame = ss.v0_frame(ss.CMD_SEC_APP, ss.ctl_encode(4, pair_id, req_id, app_nonce))
k0, k1, th = ss.derive(1, app_priv, pair_id, req_id, app_pub, dev_pub, app_nonce, dev_nonce, sid, dev_pub)
confirm = ss.SecureChannel(1, 0, pair_id, req_id, sid, th, k0, k1).frame_confirm()         # seq 0
biz = ss.SecureChannel(1, 0, pair_id, req_id, sid, th, k0, k1).frame_business(0x50, b"")    # seq 0
crc = ss.crc8(bytes.fromhex("55050055"))

for name, v in [("APP_SEED", app_seed), ("DEV_SEED", dev_seed), ("APP_PUB", app_pub), ("DEV_PUB", dev_pub),
                ("PAIR_ID", pair_id), ("APP_NONCE", app_nonce), ("DEV_NONCE", dev_nonce), ("SID", sid),
                ("KEY_FRAME", key_frame), ("HELLO_FRAME", hello_frame), ("K0", k0), ("K1", k1), ("TH", th),
                ("CONFIRM", confirm), ("BIZ50", biz)]:
    print("%s=%s" % (name, v.hex()))
print("REQ_ID=%08x" % req_id)
print("CRC=%02x" % crc)
