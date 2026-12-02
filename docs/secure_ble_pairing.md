# Beni secure-mode BLE pairing — LIVE-CONFIRMED (2026-11-16)

Beni (SN RAARDXXXXXXXXXXX, BLE `AA:BB:CC:DD:EE:FF`, advert `Beni-XXXXXX`) advertises security
**version 1 = SECURE** (manufacturer data `fe ff 01 f0 dd ee ff c1 04`). Its BLE pairing runs an
X25519 + HKDF-SHA256 + AES-256-GCM handshake entirely between app and robot. **No cloud, no account,
no token, no `cloudsharedkey`.** The only authorization is a physical **~2–3 s press of Beni's power
button** (≥5 s = pairing mode instead) the first time a new app identity pairs.

Reversed statically from the Mondo app, implemented in `app/gateway/beni/secure_session.py` (reference model +
fake-device self-test: `python3 -I app/gateway/beni/secure_session.py`), driven live by
`scripts/beni/beni_secure_pair.py`.

## Transport
- GATT: write `FFF1` (write-without-response), notify `FFF3`; MTU 517. Link is NOT BLE-bonded (no SMP).
- ProtocolV0 frame: `55 | total_len | flag | cmd | payload | crc8` (CRC-8 poly 0x2F init 0x99 MSB-first
  over all bytes before it). `flag 00` = plaintext, `flag 04` = AES-GCM secure record.
- Handshake control messages ride plaintext **cmd 0x55** (app→robot) / **0x56** (robot→app):
  `01 01 type | pairId[16] | reqId u32 BE | payload` (≤ 63 B). The robot echoes pairId + reqId.

| type | dir | payload | meaning |
|---|---|---|---|
| 1 | app→robot | app X25519 identity pub (32) | KEY — request pairing |
| 3 | robot→app | 1 B: 1 pending, 2/3 rejected | status (1 = waiting for the power-button press) |
| 2 | robot→app | robot X25519 pub (32) | approved |
| 4 | app→robot | app nonce (32), fresh reqId | HELLO |
| 5 | robot→app | robot nonce (32) + session id (8) | keys can now be derived |
| 6 | app→robot | encrypted transcript confirm | |
| 7 | robot→app | encrypted transcript confirm | session READY |
| 0x7f | either | u16 error | 3 rekey, 4 identity, 7 storage, 8 notReady, 9 timeout |

The app resends its pending message every 2 s.

## Keys and records
```
shared = X25519(appPriv, robotPub)
salt   = SHA256(appNonce ‖ robotNonce)
th     = SHA256("MD-TS-HS\0" 01 01 ch ‖ pairId ‖ reqId(BE4) ‖ appPub ‖ robotPub ‖ appNonce ‖ robotNonce ‖ sid)
k_d    = HKDF-SHA256(shared, salt, "MD-TS-KEY\0" 01 01 ch d ‖ th, 32)    ch=1 BLE (2 zenoh); d=0 app→robot, 1 robot→app
record = sid[8] ‖ seq u64 BE (from 0) ‖ AES-256-GCM(ct) ‖ tag16
nonce  = 00×8 ‖ seq u32 BE
AAD    = "MD-TS-AAD\0" 01 01 ch dir 01 ‖ sid ‖ seq u64 BE ‖ header(55 len 04 cmd)
```
Business commands then go as `flag 04` frames: encrypted **0x50** (empty) → encrypted **0x51**
`[ssidLen][ssid][pwLen][pw]` = Beni's own SoftAP credentials.

## Live transcript (run 3, 2026-11-16; reqId per run is random)
```
 11.3s RX 551d0056 010103 <pairId> ff67f26a 01 31          status 1 = pending  (×13, every 2 s)
       ... user presses power ~2-3 s ...
 37.0s RX 553c0056 010102 <pairId> ff67f26a <robotPub 32> 3c   approved
 37.0s TX 553c0055 010104 <pairId> 58667e3e <appNonce 32> ef   HELLO
 37.1s RX 55440056 010105 <pairId> 58667e3e <robotNonce 32> 2463744b3c22a77a 82
 37.1s TX 555c0455 2463744b3c22a77a 0000000000000000 <ct+tag> f5     confirm (seq 0)
 37.2s RX 555c0456 2463744b3c22a77a 0000000000000000 <ct+tag> 39     confirm OK -> READY
 37.2s TX 55250450 2463744b3c22a77a 0000000000000001 <tag> 38        0x50 (seq 1)
 37.3s RX 553b0451 2463744b3c22a77a 0000000000000001 <ct+tag> 78     0x51 -> SSID Beni-XXXXXX + pw
```
GCM tags verified in both directions, so the KDF, transcript hash, AAD and nonce layout are all
correct. Run 4 (persisted identity + robot pub) went straight to HELLO with **no button press**:
connect → READY → 0x51 in 0.4 s. The SoftAP password was identical in both runs (it is stable, not
per-session).

## Using it
```
# on a Linux host with Bluetooth (BlueZ; pip install bleak cryptography), from the repository root:
python3 scripts/beni/beni_secure_pair.py hci0            # first time: press power 2-3 s when it says pending
python3 scripts/beni/beni_secure_pair.py hci0 --secs 40  # later: no press needed (persisted pairing)
```
Secrets written (0600, never commit) to `$BENI_DIR` (default `~/beni`): `.beni_pair.json` (app identity
private key, pairId, robot pub; this is the gateway's `pair.json`) and `.beni_ap.json` (SoftAP SSID +
password). `beni_secure_pair.log` records the frames but not the SoftAP password.