# Beni `md.protocol` — Protobuf Wire Format (field numbers + wire types)

Recovered statically from `libapp.so` (Dart AOT 3.11.5) via capstone disassembly of the dart
`protobuf` package `BuilderInfo` initializers. Every message class builds its `BuilderInfo _i`
in a static initializer that calls the ctor then one add-field call per field; the tag number,
field name and `PbFieldType` are immediates / pool loads inside that function. Scanner:
`scratchpad/pbwork/pbdump2.py` → `scratchpad/pbwork/messages_v2.txt` (353 messages dumped).

Confidence: **[C]** = read directly from the BuilderInfo disassembly · **[I]** = inferred · **[?]** = unknown.

---

## 0. How this was decoded (so you can trust the tags)

Dart protobuf `BuilderInfo` ctor callee = **`0xf5cb20`** `(obj, nameStr, createEmptyClosure, argsDesc)`.
Field-add callees (all push `[sp+0]=type, [sp+8]=name, [sp+0x10]=tag, [sp+0x18]=self`):

| callee | kind | type slot |
|---|---|---|
| `0xf5c474` | scalar / bytes / string | immediate `PbFieldType` int |
| `0xf5f444` | singular sub-message / enum | closure `()=>SubMsg` |
| `0xf5d9b4` | **repeated** sub-message | closure `()=>ElemMsg` |

`PbFieldType` bit → base type → protobuf wire type (standard dart `protobuf/field_type.dart`):

| bits (hex) | type | wire | note |
|---|---|---|---|
| `0x10` | bool | 0 (varint) | |
| `0x20` | **bytes** | 2 (len-delim) | dart `List<int>` |
| `0x40` | **string** | 2 | dart `String` |
| `0x100` | double | 1 (64-bit) | |
| `0x200` | enum | 0 | (not used by md.protocol — enums modelled as uint32) |
| `0x800` | int32 | 0 | |
| `0x1000` | int64 | 0 | |
| `0x2000` | **sint32** | 0 (zigzag) | e.g. `rssi` |
| `0x8000` | **uint32** | 0 | all `*Len`, counts, ret/result codes |
| `0x10000` | **uint64** | 0 | e.g. timestamps (`Int64`) |
| `0x200000` | message | 2 | |
| low bits `|0x1`=required `|0x2`=repeated `|0x4`=packed | | | |

Validation: the decoded base types match the pool `TypeArguments` on each field (`<List<int>>`=bytes,
`<String>`=string, `<Int64>`=uint64, `<int>`=uint32/sint32) and `rssi` correctly decodes as signed
`sint32`. **All tags are 1–11 ⇒ every field tag byte is a single byte** `(tag<<3)|wire`.

On-wire encoding is **standard protobuf**:
- uint32 / sint32 / uint64 / bool field N → `(N<<3)|0`, varint value (sint32 = zigzag)
- bytes / string / message field N → `(N<<3)|2`, varint length, payload
- repeated message → that field repeated once per element (not packed)

> **Key structural note:** these protos are *flat / nanopb-style*. A variable-length value is encoded
> as a **`xxxLen` uint32 field immediately followed by the `xxx` bytes field** (e.g. `ssidLen`+`ssid`).
> You must set BOTH: the firmware reads the explicit length field, not just the bytes-field length.

---

## 1. The command ENVELOPE / wrapper  **[C]**

There is **no** monolithic envelope message. Every command is a two-field wrapper:

```proto
// request wrapper  (one per command, e.g. NmWifiConnectReq, CommonPingReq, ...)
message <Name>Req {
  WireHeader   header = 1;   // message, wire 2
  <Name>ReqData data  = 2;   // message, wire 2  (the payload body)
}
message <Name>Rsp {
  WireHeader    header = 1;
  <Name>RspData data   = 2;
}

// THE header — dart class name "WireHeader"; referenced in logs as "Header"
message WireHeader {
  uint32 seqNum = 1;         // 0x8000, wire 0  (varint)  -- "Header.seq_num"
}
```
Evidence: wrapper builders at e.g. `CommonPingReq@0xf74b58`, `NmWifiConnectReq@0xf7768c`;
`WireHeader@0xf6c8e8` (dart class `Ujb`, createEmpty `0xf6c930`). Confirmed for **all** target
wrappers (header=1, data=2). Log strings: `"Zenoh response 缺少有效 Header.seq_num"`,
`"Protobuf Header.seq_num wire type 非法"`, `"sequence 消息必须携带非零 seqNum"`.

**The other "envelope" fields are Zenoh transport metadata, NOT protobuf fields** (confirmed — a
whole-binary scan finds no protobuf field named topic/cmdId/direction/generation/payload/errorCode):
- `direction`, `topic` ← derived from the **Zenoh key-expression** (`app/…` = request, `device/…` =
  response, + `/cmd/<group>/<name>_req|_rsp`). Log: `" direction=- topic=- seq_num=- payloadSize=- errorCode="`, `" requestTopic=app"`, `" responseTopic=device"`.
- `seq_num` ← `WireHeader.seqNum` (the only one that IS a protobuf field).
- `generation` ← transport epoch / reconnect counter (Zenoh runtime), not in the message.
- `errorCode` ← Zenoh operation result (runtime), separate from the per-payload `retCode`/`result`.

So a request on the bus = Zenoh key-expr (topic+direction) + protobuf `<Name>Req{header{seqNum}, data}`.
Request/response ("sequence" messages) carry a non-zero `seqNum`; broadcasts ("Data-only") carry none.

---

## 2. ProtocolV0 BLE frame + cmd-byte ↔ topic map  **[C for 0x50/0x51/0x52]**

ProtocolV0 (BLE GATT framing) is a **separate lower layer** from the Zenoh command bus.
Encoder @ `0x118fef4` (single sender path `0x15cb…`), exact bytes:
```
frame[0] = 0x55                      ; SOF           (mov #0x55; strb [buf+0x17])
frame[1] = total_len                 ; = payload_len+5, must be <= 0xff
frame[2] = 0x00                      ; direction/reserved (const 0 on encode)
frame[3] = cmd.field@0x2f & 0xff     ; cmdId  (ldur x6,[cmd,#0x2f]; and w1,#0xff; strb [buf+0x1a])
frame[4 .. len-2] = payload          ; (ProtocolV0 native payload, OR a carried message)
frame[len-1] = CRC8                  ; init 0x99, table fT._gdl, over [0..len-2]
```
Decoder @ `0x15c4d14`: validates len>=5, `buf[0]==0x55`, declared==actual, CRC; extracts
`cmdId = buf[3]` (`ldrb w0,[frame,#0x1a]`) + payload. It does **not** switch on cmdId — dispatch is
by request/response correlation.

### cmd-byte values — ProtocolV0 NATIVE ops only  **[C]**
Only three cmdId byte literals exist in the binary (hardcoded in each handler's log string):

| cmdId | ProtocolV0 op | cipher? | evidence |
|---|---|---|---|
| **0x50** | **ping** (BLE liveness) | pre-cipher | `" cmdId=0x50 costMs="` @pp+0x2ab60, handler `0x15ce7c4` |
| **0x51** | **get_version** | pre-cipher | `" cmdId=0x51 costMs="` @pp+0x2ad70, `0x1193e78` |
| **0x52** | **ble_auth** (X25519 handshake, `authState`) | pre-cipher | `" cmdId=0x52 authState="` @pp+0x2ac70, `0x11934c0` |
| 0x53?/0x54? [?] | **wifi_info** (robot→app SoftAP creds), **country_code** sync | — | native ops exist (`ProtocolV0WifiInfoReceived`, `LzCountryCodeSyncDiag`, `ble_country_code_sync`) but their cmdId bytes are **not** individually recoverable statically (set from a command descriptor field, not an immediate) |

Gate: `"ProtocolV0 outgoing cipher is required for command 0x.."` — everything except 0x50/0x51/0x52
must be encrypted **once the session cipher is active** (inert when `firmware_encryption=disabled`).

### ⇒ The `/cmd/*` topics do NOT have per-topic cmdId bytes  **[C — corrects the task premise]**
`wifi_scan`, `wifi_connect`, `wifi_provision_*`, `device_attest`, `device_activate`, `get_crypto_info`,
etc. are **Zenoh control-bus commands routed by TOPIC string**, carried as the protobuf
`<Name>Req{header{seqNum}, data}` of §1 — there is no 1-byte ProtocolV0 cmdId for them. On BLE they
ride the Zenoh-over-transport bus; `cmdId` (frame[3]) only distinguishes the BLE-native primitives
above. (Only ping/version/auth map to a cmdId; and note ProtocolV0-ping/version are transport
primitives distinct from the Zenoh `/cmd/common/ping` / `get_version` topics, which also exist.)

Zenoh key-expressions: request `app/… /cmd/<group>/<name>_req`, response `device/… /cmd/<group>/<name>_rsp`
(bus `mondoapp/zenoh_control`). Full topic list in the appendix.

---

## 3. common  **[C]**

```proto
// topic /cmd/common/ping
message CommonPingReqData { bytes  pingData = 1; }               // 0x20
message CommonPingRspData {
  uint32 retCode  = 1;                                           // 0x8000
  bytes  pingData = 2;                                           // 0x20
}

// topic /cmd/common/get_version
message CommonGetVersionReqData { }                              // (empty)
message CommonGetVersionRspData {
  uint32 retCode         = 1;
  uint32 majorVersion    = 2;
  uint32 minorVersion    = 3;
  bytes  hardwareVersion = 4;
  bytes  loaderVersion   = 5;
  bytes  firmwareVersion = 6;
  uint32 isMassProduct   = 7;
}

// topic /cmd/common/get_crypto_info
message CommonGetCryptoInfoReqData { }                           // (empty)
message CommonGetCryptoInfoRspData {
  uint32 retCode     = 1;
  uint32 cmdVersion  = 2;
  uint32 isEncrypted = 3;    // whether the device session is encrypted (activation gate)
  bytes  batchId     = 4;    // "batch_id"
  bytes  reserved    = 5;    // "reserved"
}
```
(`CommonGetModuleVersionRspData` mirrors GetVersion: retCode1, major2, minor3, hardware4, loader5, firmware6.)

---

## 4. networking / provisioning (`/cmd/nm/*`)  **[C]**

```proto
// /cmd/nm/wifi_scan
message NmWifiScanReqData {
  uint32 forceScan = 1;
  uint32 maxCount  = 2;
  bytes  resv      = 3;
}
message NmWifiScanRspData {
  uint32      result        = 1;
  uint32      apCount       = 2;
  uint32      totalFound    = 3;
  bytes       resv          = 4;
  repeated NmWifiApInfo aps = 5;   // 0x200000|repeated, wire 2, one entry each
  uint32      recentSsidLen = 6;
  bytes       recentSsid    = 7;
  uint32      recentPskLen  = 8;
  bytes       recentPsk     = 9;
}
message NmWifiApInfo {
  uint32 ssidLen  = 1;
  bytes  ssid     = 2;
  bytes  bssid    = 3;
  uint32 channel  = 4;
  sint32 rssi     = 5;   // 0x2000 zigzag (signed!)
  uint32 security = 6;
  bytes  resv     = 7;
}

// /cmd/nm/wifi_connect   *** the provisioning goal ***
message NmWifiConnectReqData {
  uint32 ssidLen    = 1;   // byte length of ssid
  bytes  ssid       = 2;   // network SSID bytes
  uint32 pskLen     = 3;   // byte length of psk
  bytes  psk        = 4;   // passphrase bytes
  uint32 security   = 5;   // auth mode (0=open/…; wpa2/wpa3 enum as uint32)
  uint32 timeoutSec = 6;
  bytes  uuid       = 7;   // provisioning correlation id
  bytes  resv       = 8;
}
message NmWifiConnectRspData {
  uint32 result  = 1;
  uint32 ssidLen = 2;
  bytes  ssid    = 3;
  bytes  resv    = 4;
}

// /cmd/nm/wifi_provision_start
message NmWifiProvisionStartReqData {
  uint32 triggerSource   = 1;
  bytes  resv            = 2;
  bytes  uuid            = 3;
  uint32 mqttEndpointLen = 4;
  bytes  mqttEndpoint    = 5;   // "mqtt_endpoint"
  bytes  mqttResv        = 6;
}
message NmWifiProvisionStartRspData {
  uint32 result          = 1;
  uint32 timeoutSec      = 2;
  bytes  resv            = 3;
  uint32 totalTimeoutSec = 4;
  bytes  uuid            = 5;
}

// /cmd/nm/wifi_provision_commit
message NmWifiProvisionCommitReqData {
  uint32 triggerSource = 1;
  bytes  resv          = 2;
  bytes  uuid          = 3;
}
message NmWifiProvisionCommitRspData {   // same shape as StartRsp
  uint32 result          = 1;
  uint32 timeoutSec      = 2;
  bytes  resv            = 3;
  uint32 totalTimeoutSec = 4;
  bytes  uuid            = 5;
}

// /cmd/nm/wifi_provision_result
message NmWifiProvisionResultReqData {
  bytes uuid = 1;
  bytes resv = 2;
}
message NmWifiProvisionResultRspData {
  uint32 result     = 1;
  uint32 uuidMatch  = 2;
  uint32 state      = 3;
  uint32 failReason = 4;
  bytes  uuid       = 5;
  uint32 ssidLen    = 6;
  bytes  ssid       = 7;
  bytes  ipv4       = 8;    // "ipv4"
  uint32 channel    = 9;
  sint32 rssi       = 10;   // zigzag
  bytes  resv       = 11;
}
```

---

## 5. security (`/cmd/security/*`)  **[C]**

```proto
// /cmd/security/device_attest
message DeviceSecurityDeviceAttestReqData {
  bytes challenge = 1;      // app-supplied attestation challenge
}
message DeviceSecurityDeviceAttestRspData {
  uint32 retCode   = 1;
  uint32 certLen   = 2;
  bytes  certDer   = 3;     // "cert_der"  (X.509 DER)
  bytes  signature = 4;     // "signature"
}

// device activation  (note: NO "/cmd/security/device_activate" topic string was found —
// activation also runs via the cloud /app/v1/.../activation/activate; this is the on-device msg)
message DeviceSecurityDeviceActivateReqData {
  bytes  requestId       = 1;   // "request_id"
  uint64 activatedAt     = 2;   // 0x10000 varint
  string activationToken = 3;   // 0x40 string
}
message DeviceSecurityDeviceActivateRspData {
  uint32 retCode        = 1;
  bytes  requestId      = 2;    // "request_id"
  uint32 state          = 3;
  uint64 stateChangedAt = 4;
}

// /cmd/security/device_activation_state
message DeviceSecurityDeviceActivationStateReqData { }
message DeviceSecurityDeviceActivationStateRspData {
  uint32 retCode        = 1;
  uint32 state          = 2;
  uint64 stateChangedAt = 3;
}

// /cmd/security/local_tls_identity
message DeviceSecurityLocalTlsIdentityReqData { }
message DeviceSecurityLocalTlsIdentityRspData {
  uint32 retCode  = 1;
  bytes  deviceSn = 2;      // "device_sn"
  uint32 chainLen = 3;
  bytes  chainPem = 4;      // "chain_pem" (PEM cert chain)
}

// /cmd/security/core_board_sn
message DeviceSecurityCoreBoardSnRspData {
  uint32 retCode     = 1;
  bytes  coreBoardSn = 2;
}
```

---

## 6. Appendix — Zenoh `/cmd/*` topic strings (routing keys)

Request = `app/…/cmd/<g>/<n>_req`, response = `device/…/cmd/<g>/<n>_rsp`. Relevant:
```
/cmd/common/ping_req|rsp            /cmd/common/get_version_req|rsp
/cmd/common/get_crypto_info_req|rsp /cmd/common/get_module_version_req|rsp
/cmd/common/get_parameter|set_parameter|get_partition_size|accessory_list|accessory_control …
/cmd/nm/wifi_scan_req|rsp           /cmd/nm/wifi_connect_req|rsp
/cmd/nm/wifi_provision_start_req|rsp  …_commit_req|rsp  …_result_req|rsp
/cmd/security/device_attest_req|rsp /cmd/security/core_board_sn_req|rsp
/cmd/security/device_activation_state_req|rsp  /cmd/security/local_tls_identity_req|rsp
```
(No `device_activate` or `auth` topic — activation is cloud-side; ble_auth is ProtocolV0 cmd 0x52.)

## 7. Worked example — encode `wifi_connect{ssid="HOMEWIFI", psk="secret"}`

Protobuf body `NmWifiConnectReqData` (ssid=8 bytes, psk=6 bytes, security e.g. wpa2/wpa3 as uint32):
```
08 08                      # f1 ssidLen (uint32) = 8
12 08 484F4D4557494649     # f2 ssid    (bytes)  = "HOMEWIFI"
18 06                      # f3 pskLen  (uint32) = 6
22 06 736563726574         # f4 psk     (bytes)  = "secret"
28 <sec>                   # f5 security(uint32)  (set to match the AP)
# f6 timeoutSec, f7 uuid, f8 resv optional
```
Wrap: `NmWifiConnectReq{ header:WireHeader{seqNum:<n>}, data:<above> }`:
```
0A 02 08 <n>               # f1 header = WireHeader{ 08 <seqNum> }
12 <L> <body>              # f2 data = the NmWifiConnectReqData body above
```
Then send over the Zenoh bus with key-expr `app/…/cmd/nm/wifi_connect_req` (encrypted iff the device
is activated). seqNum must be non-zero; the response arrives on `device/…/cmd/nm/wifi_connect_rsp`
with the same seqNum.

---
*Source: `scratchpad/pbwork/pbdump2.py` over `work/extracted/lib/arm64-v8a/libapp.so`; full dump
`scratchpad/pbwork/messages_v2.txt` (353 msgs). BuilderInfo ctor 0xf5cb20, adds 0xf5c474/f5f444/f5d9b4.*
