# md.protocol schema extraction (static)

Machine-readable protobuf schema for every `md.protocol.*` message in the Mondo app
(`com.mondorobotics.mondo.app`, Flutter / Dart AOT 3.11.5, arm64), plus a pure-Python codec, so the
local gateway can encode all of Beni's commands and decode its replies and status streams by field name.
All of it was recovered **statically** from the app snapshot. No device, network or cloud was used.

| file | what |
|---|---|
| `app/gateway/tools/extract_schema.py` | reproducible extractor (reads the artifacts, writes the registry), about 1 s |
| `app/gateway/beni/schema/registry.json` | the registry (generated, do not hand-edit) |
| `app/gateway/beni/proto.py` | codec: `load_registry`, `encode`, `decode`, `wrap_req`, `unwrap_rsp`, `unwrap_topic`, `command`, `topic_info` |
| `app/gateway/tests/test_schema.py` | ground-truth, real-response and codec tests (`python3 -m unittest` or pytest) |

Regenerate with `python3 app/gateway/tools/extract_schema.py -v`. It needs capstone and numpy, the
user site-packages are enough. Inputs: `re_work/artifacts/apk/libapp.so`,
`re_work/artifacts/blutter_out/pp.txt`, `re_work/secure4/native/op_catalog.txt`, `docs/zenoh_keyexprs_live.txt`.

## Method

1. **Find the builders.** Each generated message has a lazily built `static final BuilderInfo _i`.
   Its builder function loads a `PackageName` pool object. The pool has four of them:
   `md.protocol.cmd` (`pp+0x314a8`), `.common` (`pp+0x31938`), `.data` (`pp+0x31458`), `.status`
   (`pp+0x317d8`). Every function that loads one of these is a builder: 329 functions, one message each.
   The BuilderInfo constructor `0xf5cb20` has 353 callers in total. The other 24 are
   flutter_reactive_ble's own protos (`ScanForDevicesRequest`, `DeviceInfo`, ...), not md.protocol.
2. **Simulate each builder.** A builder is straight-line code. A small symbolic simulator follows
   `mov`/`movk` immediates, pool loads (`ldr [x27,#o]` and `add x,x27,#hi,lsl#12` + `ldr`), the frame
   local holding the BuilderInfo, and the outgoing stack slots (`str`/`stp [x15,#o]`), and records every
   `bl` with its arguments.
3. **Constructor.** The call that has the PackageName on its stack: `x1`=BuilderInfo, `x2`=message
   name String, `x3`=`createEmptyInstance` closure `() => <obfuscated class>`, `[sp]`=package, and
   arguments descriptor `[0,4,1,"dAe",3]` (`dAe` is the obfuscated `package:` name).
4. **Field adds.** Every later call takes `[sp+0x20]`=TypeArguments, `[sp+0x18]`=the BuilderInfo,
   `[sp+0x10]`=tag, `[sp+8]`=field-name String, `[sp+0]`=X, and `x4`=arguments descriptor
   `List(5) [0x1,0x4,0x4,0x4,Null]` (1 type argument, 4 arguments). X is either the PbFieldType or a
   sub-message builder closure. For the closure kind, the PbFieldType is a constant inside the
   method's own body, so the extractor reads it from there (`method_fixed_type`).
5. **Sub-messages.** The closure (and the TypeArguments) name the obfuscated class, for example
   `() => Oeb`. Each builder's own `createEmptyInstance` closure maps class to message name, so every
   reference resolves (325 + 10 message fields, 0 unresolved).
6. **Smi check.** Tags and PbFieldTypes are passed **unboxed** (raw ints, not `value<<1`). This is
   proven by the hand-read builders (`NmWifiConnectReqData` tags 1..8 with `0x8000`/`0x20`), and
   enforced for every field. The extractor cross-checks each scalar's base type against the Dart
   TypeArguments of the same call (`uint32`/`sint32` with `<int>`, `uint64` with `<Int64>`, `bytes`
   with `<List<int>>`, `string` with `<String>`, `float` with `<double>`, `bool` with `<bool>`). A
   Smi misread would turn `0x8000` (uint32) into `0x4000` (sint64, `<Int64>`) and be flagged. Result:
   **0 problems** over 748 scalar fields.

### BuilderInfo method table (this build)

| callee | Dart method | PbFieldType | what X is | calls (md.protocol) |
|---|---|---|---|---|
| `0x1583f0c` | allocate `BuilderInfo` | | | 329 |
| `0xf5cb20` | `BuilderInfo(name, createEmptyInstance:, package:)` | | | 329 (353 app-wide) |
| `0xf5c474` | `a<T>(tag, name, fieldType)` -> `addField` `0xf5c4f0` (default/valueOf/enumValues = null) | from caller (immediate) | PbFieldType | 728 |
| `0xf5f444` | `aOM<T>(tag, name, subBuilder:)` -> `0xf5c4f0` | `0x200000` (OM), fixed in body | closure `() => Msg` | 325 |
| `0xf5d9b4` | `pc<T>(tag, name, PM, subBuilder:)` -> `addRepeated` `0xf5da54` | `0x200002` (PM), fixed in body | closure `() => Msg` | 10 |
| `0xf5e2b0` | `p<T>(tag, name, fieldType)` -> `addRepeated` `0xf5da54` (check fn via `0xf5e344`) | from caller (`0x8006`, `0x10006`, `0x106` = packed) | PbFieldType | 20 |

Not present in md.protocol: enum fields (`e<T>`/`valueOf`/`enumValues`), maps (`m<K,V>`), oneofs,
groups, required fields. The AOT compiler folded the `aOS`/`aOB`/`aInt64` shortcuts into `a<T>`.

### Enums

There are none on the wire. No class in the snapshot is a ProtobufEnum subclass. All 353 generated
classes extend the obfuscated `GeneratedMessage` (`Ghb`). The 811 classes that own `{off_8:int, off_10:"name"}`
constant objects are all Dart `enum`s (771 declared `enum ... extends _Enum`) or dart:ui enums (40). Every enum-like md.protocol field is a
plain `uint32`, so `registry.enums` is `{}`. The app keeps its own Dart enums for some codes, for
example `uJb` (Wi-Fi fail reasons), but their indices are not proven to equal wire values. Some
confirmed value tables are in `scripts/beni/beni_ap_session.py`.

### max_len (fixed-size buffers)

The app's value-class constructors validate buffers with `throw ArgumentError(<field>, "长度必须为 N")`
("length must be N"). The extractor reads each (field, N) pair from the window between the
ArgumentError allocation call and the throw call (114 sites in 58 constructors). It attributes them
to messages by field-name set: a constructor votes for every message whose bytes/string fields
include the checked set. A unique exact-set match wins. Otherwise all votes must agree, and
conflicts are reported, never guessed.

- 80 fields received a `max_len`: 56 `exact`, 24 `consensus`. `max_len_src` names the constructor(s).
- Examples: `NmWifiConnectReqData` ssid 32 / psk 64 / uuid 16 / resv 4;
  `NmWifiProvisionStartReqData` uuid 16 / mqttEndpoint 128 / resv 7 / mqttResv 7.
  These agree with the earlier manual RE in `beni_ap_session.py`.
- Live data agrees too: `get_version` hardwareVersion / loaderVersion / firmwareVersion came back as
  16 / 4 / 4 bytes, and `core_board_sn` as 16.
- **Beni quirk (live-verified):** send buffers at their **real** length, never zero-padded.
  `proto.encode` never pads. It only rejects values longer than `max_len` (`strict=False` bypasses this).

### Topics -> messages

Commands come from the native op table (`op_catalog.txt`). Each entry is 5 words: topic, dirword,
kind, reply, timeout. In the **dirword**, the low 32 bits are the direction (1 = app->device) and
the high 32 bits are a flag. The flag is set on most status streams and on the two one-way ops
`led/ctrl_oneway` and `md_gateway/mqtt_endpoint_update`, which earlier parsing had dropped.

- **Keys** follow `scripts/beni/beni_cmd_catalog.py` and `beni/catalog_native.json`: `/cmd/<g>/<n>`
  minus `_(req|cmd|ack)`. App->device `/data` and `/status` topics are keyed `data/...` and `status/...`.
- The **wrapper** name comes from `CamelCase(topic path incl. suffix)`. The rules are tried in order
  and the one used is recorded in `match`:

  | rule | example | uses |
  |---|---|---|
  | `exact` | `common/get_version_req` -> `CommonGetVersionReq` | 106 |
  | `Device-prefix` | `security/device_attest_req` -> `DeviceSecurityDeviceAttestReq` | 10 |
  | `Cmd-suffix` | `camera/relative_trajectory_replay` -> `CameraRelativeTrajectoryReplayCmd` | 1 |
  | `group-dropped` | `camera/capture_controls_set_req` -> `CaptureControlsSetReq` | 2 |
  | `group-dropped+Status` | `status/camera/capture_controls` -> `CaptureControlsStatus` | 2 streams |

- The **data** message is then taken **structurally** from the wrapper's field 2, not by name. All
  151 wrappers are exactly `{1 header: WireHeader{1 seqNum uint32}, 2 data: <Name>Data}`.

## Coverage

| item | count |
|---|---|
| messages | **329** (cmd 236, status 58, common 27, data 8), 1083 fields, tags 1..30 |
| field types | uint32 510, message 325, bytes 103, uint64 53, float 32, string 16, sint32 12, bool 2; repeated: packed float 11, repeated message 10, packed uint32 7, packed uint64 2 |
| wrappers | 151, all standard; every message is reachable from some topic |
| enums | 0 (see above) |
| commands (app->device) | **81** = the 79 known + 2 flagged one-way ops. **66 fully mapped** (53 request/response + 13 one-way); 15 have no schema in the app |
| streams (device->app) | **31** (29 `device/status/*` + 2 `device/data/*`, all declared live); **30 mapped** |
| device-initiated requests | 2: `hms/action_request` (reply `hms/action_response`) and `vt/disconn_req` (reply `vt/disconn_rsp`), in `registry.device_requests` |
| max_len | 80 fields; 16 conflicts left unset |
| extraction problems | 0 |

Ground truth that the tests check: the three hand-disassembled builders (`dis_f65a30`, `dis_f630a4`,
`dis_f62b08`), `WireHeader`, the `nm/wifi_provision_result` reply layout (incl. `rssi` sint32), and
five real Beni replies decoded by name:

- `get_version`: retCode, major/minorVersion, hardware/loader/firmwareVersion, isMassProduct
- `core_board_sn`: retCode, coreBoardSn
- `device_activation_state`: retCode, state, stateChangedAt
- `get_crypto_info`: retCode, cmdVersion, isEncrypted, batchId, reserved
- `pre_record_get`: retCode, enabled, durationS, at tags 2..4

## Unresolved (explicit)

**Commands with no message class in the app.** The Dart snapshot has neither a builder nor any name
string for these (tree-shaken or never generated). `libmondo_native.so` has only the topic strings.
`proto.wrap_req` still sends them, with a schema-less `{tag: value}` dict or raw bytes inside the
standard wrapper (the wrapper itself is an **assumption** for these).

- request/response: `audio/play_file`, `common/accessory_deactivate`, `nm/wifi_switch_to_station`,
  `nm/wifi_switch_to_station_result`, `pnl/mode_ctrl`, `pnl/mode_query`, `real_rl/control_request`
  (reply `real_rl/control_ack`), `security/device_deactivate`, `security/e2e_provision`,
  `tracking/model_switch` (reply `_cmd_ack`), `vt/reset_conn`
- one-way: `camera/config_switch`, `test/result`, `led/ctrl_oneway`, `md_gateway/mqtt_endpoint_update`

**Stream:** `status/real_rl/status` has no message (no `RealRl*` class exists).

**max_len conflicts (left unset):**
- `resv` of `NmWifiProvisionCommitReqData`, `NmWifiProvisionCommitRspData`,
  `NmWifiProvisionResultReqData`, `NmWifiProvisionStartRspData`: constructors say 6 / 7 / 8. The
  manual notes give CommitReq 7 and ResultReq 8, but the field-set match cannot tell these apart.
- `sn` of `RobotSnRspData` and `CommonAccessoryActivationReport(Ack)Data`: 32 vs 128.
- `reserved` of the `ParameterQuery*`, `ParameterUpdate*`, `TrackingParam*`, `OtaUpgradeControlRspData`,
  `OtaUpgradeProgressData` and `RcFunctionKeyModeAckData` messages: 2 vs 3.

Everything is also listed in `registry.meta.unresolved` and `registry.meta.max_len_notes`.

## Needs live verification

- The five name-heuristic bindings: `camera/capture_controls_set` -> `CaptureControlsSet*`, plus the
  streams `camera/capture_controls` -> `CaptureControlsStatus`, `capability/voice_language` ->
  `VoiceLanguageStatus` and `game/tug_status` -> `TugStatus`. Each is the only candidate in the app,
  but the binding is by name. The `Device-prefix` bindings for `security/*` agree with the real
  activation_state and core_board_sn replies.
- The 24 `consensus` max_len values. They are upper bounds only, so they never pad, but a wrong
  one would reject a legitimately longer value (`strict=False` bypasses it).
- The meaning of the dirword high flag, and whether status streams carry a meaningful seqNum
  (decoding does not depend on it).
- Wrapper and fields for the 15 schema-less commands (capture them, or decode replies with
  `proto.decode(None, ...)`).
