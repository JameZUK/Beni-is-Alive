#!/usr/bin/env python3
"""
beni_secure_pair.py — pair with Beni over BLE (secure mode, advert security v1) from a Linux host with
Bluetooth (BlueZ + bleak), using the protocol model in app/gateway/beni/secure_session.py. See
docs/secure_ble_pairing.md.

Flow (no cloud):
  KEY (cmd 0x55 type 1, app X25519 identity pub)  -> robot: status 1 "pending"
  >>> user presses and holds Beni's power button for 2-3 s <<<
  robot: type 2 (robot pub) -> app HELLO (type 4) -> robot type 5 (nonce+sid) -> keys derived
  app type 6 (encrypted confirm) -> robot type 7 -> READY
  app encrypted 0x50 (Wi-Fi info request, empty) -> robot encrypted 0x51 [sl][ssid][pl][pw]

Persists the app identity + pair row in $BENI_DIR/.beni_pair.json (0600) so later runs start with
HELLO (no button); that file is the gateway's pair.json. Writes the AP credentials to $BENI_DIR/.beni_ap.json
(0600, the password is not printed or logged). Logs all frames to $BENI_DIR/beni_secure_pair.log.
BENI_DIR defaults to ~/beni.

Usage: python3 beni_secure_pair.py [hciN] [--fresh] [--secs N]
"""
import asyncio, json, os, struct, sys, time, warnings
warnings.filterwarnings("ignore")
from bleak import BleakScanner, BleakClient
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from cryptography.hazmat.primitives import serialization
try:                                         # a beni_secure_session.py copied alongside this file ...
    import beni_secure_session as ss
except ImportError:                          # ... otherwise the gateway's module in this repository
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "app", "gateway"))
    from beni import secure_session as ss

AD = next((a for a in sys.argv[1:] if a.startswith("hci")), "hci0")
FRESH = "--fresh" in sys.argv
PREFIX = "38:B1:4E"                          # Beni's Bluetooth address prefix (OUI)
FFF1 = "0000fff1-0000-1000-8000-00805f9b34fb"
FFF3 = "0000fff3-0000-1000-8000-00805f9b34fb"
HOME = os.path.expanduser(os.environ.get("BENI_DIR", "~/beni"))
os.makedirs(HOME, mode=0o700, exist_ok=True)
PAIR_F, AP_F, LOG_F = (os.path.join(HOME, n) for n in (".beni_pair.json", ".beni_ap.json", "beni_secure_pair.log"))
KEY_WINDOW_S, TOTAL_S = 75, 120
if "--secs" in sys.argv:                     # short probe run, e.g. --secs 25
    TOTAL_S = KEY_WINDOW_S = int(sys.argv[sys.argv.index("--secs") + 1])
T0 = time.monotonic()


def log(msg):
    line = f"[{time.monotonic() - T0:6.1f}s] {msg}"
    print(line, flush=True)
    with open(LOG_F, "a") as f:
        f.write(line + "\n")


def save_json(path, obj):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f)


def load_pair():
    if FRESH or not os.path.exists(PAIR_F):
        return None
    d = json.load(open(PAIR_F))
    priv = X25519PrivateKey.from_private_bytes(bytes.fromhex(d["identity_priv"]))
    return ss.AppHandshake(id_priv=priv, pair_id=bytes.fromhex(d["pair_id"]),
                           device_pub=bytes.fromhex(d["device_pub"]) if d.get("device_pub") else None)


def persist(hs):
    raw = hs.priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
    save_json(PAIR_F, {"identity_priv": raw.hex(), "pair_id": hs.pair_id.hex(),
                       "device_pub": hs.device_pub.hex() if hs.device_pub else None, "saved": time.time()})


class Reassembler:
    def __init__(self):
        self.buf = b""

    def feed(self, data):
        self.buf += data
        out = []
        while self.buf:
            if self.buf[0] != 0x55:
                self.buf = self.buf[1:]
                continue
            if len(self.buf) < 2 or len(self.buf) < self.buf[1]:
                break
            n = self.buf[1]
            fr, self.buf = self.buf[:n], self.buf[n:]
            out.append(fr)
        return out


async def main():
    log(f"=== beni_secure_pair start adapter={AD} fresh={FRESH} ===")
    dev = None
    for _ in range(4):
        devs = await BleakScanner.discover(timeout=8.0, adapter=AD, return_adv=True)
        for a, (d, adv) in devs.items():
            if a.upper().startswith(PREFIX) or (adv.local_name or "").startswith("Beni-"):
                dev = d
                break
        if dev:
            break
    if not dev:
        log("Beni not found")
        return
    hs = load_pair() or ss.AppHandshake()
    persist(hs)
    log(f"identity pub={hs.pub.hex()} pair_id={hs.pair_id.hex()} mode={'HELLO' if hs.device_pub else 'KEY'}")
    q, rs = asyncio.Queue(), Reassembler()
    async with BleakClient(dev, adapter=AD, timeout=25) as c:
        try:
            await c._backend._acquire_mtu()
        except Exception:
            pass
        log(f"connected mtu={c.mtu_size}")
        await c.start_notify(FFF3, lambda _h, d: q.put_nowait(bytes(d)))
        await asyncio.sleep(0.8)
        pending = hs.start()
        last_tx, key_since, ready_at = 0.0, time.monotonic(), None
        while time.monotonic() - T0 < TOTAL_S:
            now = time.monotonic()
            if pending and now - last_tx >= 2.0:
                await c.write_gatt_char(FFF1, pending, response=False)
                log(f"TX {pending.hex()}")
                last_tx = now
            if hs.state == "key" and now - key_since > KEY_WINDOW_S:
                log("KEY window expired without robot public key")
                break
            try:
                data = await asyncio.wait_for(q.get(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            log(f"RX raw {data.hex()}")
            for fr in rs.feed(data):
                try:
                    ev, out = hs.on_frame(fr)
                except Exception as e:
                    log(f"  frame {fr.hex()} -> decode error: {e}")
                    continue
                log(f"  event: {ev}")
                if ev.startswith("status:pending"):
                    log("  >>> PRESS AND HOLD BENI'S POWER BUTTON FOR 2-3 SECONDS NOW <<<")
                if ev == "approved":
                    persist(hs)
                    log(f"  robot pub saved: {hs.device_pub.hex()}")
                if ev in ("pending->rekey", "error3->rekey"):
                    key_since = time.monotonic()
                if out:
                    pending, last_tx = out, 0.0
                if ev == "ready":
                    pending = hs.chan.frame_business(0x50, b"")
                    last_tx, ready_at = 0.0, time.monotonic()
                    log("  SECURE SESSION READY -> sending encrypted 0x50 Wi-Fi info request")
        log("=== end ===")


# patch: AppHandshake.on_frame returns ("business", (cmd, plain)); intercept it here
_orig = ss.AppHandshake.on_frame


def _on_frame(self, frame):
    ev, out = _orig(self, frame)
    if ev == "business" and out:
        cmd, pt = out
        shown = pt.hex() if cmd != 0x51 else f"<{len(pt)} B: AP credentials, not logged>"
        log(f"  BUSINESS cmd=0x{cmd:02x} plain={shown}")
        if cmd == 0x51 and len(pt) >= 2:
            sl = pt[0]; ssid = pt[1:1 + sl]; pl = pt[1 + sl]; pw = pt[2 + sl:2 + sl + pl]
            creds = {"ssid": ssid.decode(errors="replace"), "password": pw.decode(errors="replace"), "at": time.time()}
            save_json(AP_F, creds)
            log(f"  *** BENI AP CREDENTIALS: ssid={creds['ssid']!r}, password saved to {AP_F} ***")
            raise SystemExit(0)
        if cmd == 0x52 and pt:
            log(f"  auth state = {pt[0]} ({'authorized' if pt[0] == 1 else 'UNAUTHORIZED - press power 2-3 s'})")
        return ("business-handled", None)
    return ev, out


ss.AppHandshake.on_frame = _on_frame

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except SystemExit:
        log("=== done: AP credentials obtained ===")
