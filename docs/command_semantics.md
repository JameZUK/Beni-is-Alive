# Beni command value semantics (static)

What the field **values** of Beni commands, replies and status streams mean, recovered from how the Mondo app (Flutter/Dart AOT, `libapp.so`) builds requests and interprets replies. Field names/types come from `app/gateway/beni/schema/registry.json` (see `schema_extraction.md`); this file adds meanings. Machine-readable twin: `app/gateway/beni/schema/semantics.json` (generated together with this file by `re_work/semantics/build_semantics.py`).

Confidence: **C** confirmed from disassembly, **I** inferred (enum/string names, structure), **?** open. Evidence = code address in libapp.so (`0x…`) or object-pool slot (`pp+0x…`).

## Conventions

- **success**: 0 is success for every retCode/result/returnCode/errorCode (the device->app code maps never list 0); camera/capture_controls_set additionally needs appliedMask == updateMask and failedMask == 0.
- **reply_code_maps**: Each command service maps device codes to app error codes 2xxxxx (domain = 200000 + 100*module + n); the app shows the zh/en text from function 0x9cbf04. camera/pre_record_set errorCode is already an app code.
- **smi**: Values read from registers are raw; Dart objects (named args, clamp() bounds, stub-baked constants) are Smi (value << 1) and were decoded.
- **raw_models**: Status decoders copy proto fields into plain Dart models in tag order (8-byte ints, 4-byte compressed pointers for bytes/Int64); offsets in evidence refer to those models.

## How it was done

- Request chain per message: BuilderInfo -> `createEmptyInstance` closure -> ctor -> proto encoder (ctor + `set#tag` stubs) -> typed encode closure `(Model, {int? seq}) => Uint8List` -> Model class -> its allocation stub (`mov x2,#tags ; b AllocateObject`, cid in bits 12..31) -> the functions that fill the Model (`re_work/semantics/trace.py`, `alloc.py`).
- Generated setter stubs are `mov x2,#TAG ; bl 0x679dd4`; some are AOT-specialised with the value baked in (`mov x3,#k`, Smi) - `sem.py dis` prints these as `= CONST`.
- Reply codes: every command service keeps a `Map<int,int>` device-code -> app-code constant next to its topic strings (`retmaps.py`); app codes -> zh/en text from the if-chain in 0x9cbf04 (`errtable.py`).
- Wire enums: Dart enhanced enums with a wire value field (`off_14`) decoded with `values.firstWhere((e) => e.value == raw, orElse: …)` (closure 0x681d60) - 28 such decoders (`out/fromwire.txt`, `enums.py`).

## Commands

### `camera/record`

Start / stop video recording.  
`app/cmd/camera/record_req` -> `device/cmd/camera/record_rsp` (`CameraRecordReqData` / `CameraRecordRspData`)

UI flow: Record button (CaptureMixin 0x13cb898, labels "开始录制"/"停止录制") -> record service 0x15fea84 via thunks 0x12a2290 (action=1) / 0x12a32d0 (action=2) -> 0x15fec04 builds the request model (0x12a2ffc) and sends it (0x12a2390, timeout 80 s). Rejected -> toast "录像命令被板端拒绝: "; no/unknown reply -> "录像命令结果未知，等待板端状态" and the app waits for status/camera/status.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `action` | 1 = start recording; 2 = stop recording | C | 0x12a22a4 mov x2,#1 / 0x12a32e4 mov x2,#2 -> 0x15fea84; meaning fixed by the reply check 0x12a2344 (action==1 => expect state 2 else 0) and the legacy fallback 0x15feadc (action==1 => camera/unified triggerFlags 2 else 0) |
| `requestId` | uint64 = (DateTime current time in microseconds << 4) \| (per-service counter & 0xF). Any unique value works; the reply must echo it. | C | 0x12a3084 (counter at service+0x37, ka::_kqd = native current-time [I: µs]); echo check 0x12a2308 |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `action` | echo of the request action; must match | C | 0x12a2334 |
| `requestId` | echo; mismatch -> "record_response_identity_mismatch" | C | 0x12a2300 |
| `state` | 0 = idle (stop accepted); 2 = recording (start accepted) | C | 0x12a2340..0x12a235c; checked only when service+0x3f == 2 (0x15feafc; [I] = status/camera/status recordResponseVersion), otherwise the state is not validated |

Device code map (pp+0x8db08): 1 -> 201613 "Invalid camera request parameters", 2 -> 201614 "The camera is not in a state that allows this operation", 3 -> 200905 "The storage device is busy. Please try again.", 4 -> 200903 "No storage device was detected.", 5 -> 201603 "Failed to start recording", 6 -> 201604 "Failed to stop recording", 7 -> 201608 "Camera service is temporarily unavailable", 8 -> 201609 "Failed to play the start cue; recording was not started", 9 -> 201610 "The recording request was cancelled or superseded", 10 -> 201612 "Insufficient storage space to start recording", 11 -> 201611 "Primary camera fault; recording cannot start", 12 -> 200909 "The storage is in use by a computer. Safely eject the storage on your computer first, then disconnect the USB cable and try again."

Example: `{"action": 1, "requestId": 27400000000000000}` - requestId e.g. (time_us << 4) | n

### `camera/pre_record_set`

Enable/disable the pre-record ring buffer and set its length.  
`app/cmd/camera/pre_record_set_req` -> `device/cmd/camera/pre_record_set_rsp` (`CameraPreRecordSetReqData` / `CameraPreRecordSetRspData`)

UI flow: Pre-recording toggle / duration picker ("预录制", PreRecordingBadge) -> 0x14b10fc -> model 0x14b1620 -> encoder 0xc8ffe4.

Preconditions: refused while recording/switching ("当前状态不能配置预录"); duration is locked while enabled ("预录时长已锁定" - turn pre-record off first).

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `enabled` | 0 = off; 1 = on | C | 0x14b12ac tst #0x10 ; cset eq (bool -> 1/0) |
| `durationS` | seconds, app enforces 1..300 ("预录时长越界" -> 200501). UI presets (enum VEc): fiveSeconds, tenSeconds, fifteenSeconds, thirtySeconds, oneMinute, twoMinutes, fiveMinutes | C | 0x14b11e0 cmp #1 / 0x14b11e8 cmp #0x12c; presets [I] from enum names |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `errorCode` | already an app-level error code (identity map): 0 ok, 200501 invalid config, 200503 update failed, 200901 storage access failed, 200905 storage busy, 200908 not enough space, 201601 busy (switching/recording/saving), 201602 turn pre-record off before changing duration | C | pp+0x99418 Map<int,int> identity map |

Device code map (pp+0x99418): 200501 -> 200501 "The parameter configuration is invalid.", 200503 -> 200503 "The parameter could not be updated. Please try again.", 200901 -> 200901 "The storage device could not be accessed.", 200905 -> 200905 "The storage device is busy. Please try again.", 200908 -> 200908 "Not enough device storage space to enable pre-recording.", 201601 -> 201601 "Pre-recording settings cannot be changed while switching modes, starting recording, recording, or saving. Please try again when finished.", 201602 -> 201602 "Turn off pre-recording before changing its duration."

Example: `{"enabled": 1, "durationS": 10}`

### `camera/pre_record_get`

Read the pre-record configuration (request has no fields).  
`app/cmd/camera/pre_record_get_req` -> `device/cmd/camera/pre_record_get_rsp` (`CameraPreRecordGetReqData` / `CameraPreRecordGetRspData`)

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `enabled` | 0 = off; 1 = on | I | mirror of pre_record_set |
| `durationS` | seconds | I | mirror of pre_record_set |
| `retCode` | 0 = ok | I | decoder 0x788b58 (has/get tags 2..4) |

Example: `{}`

### `tracking/ctrl`

Select a detected target and start following it, or cancel tracking.  
`app/cmd/tracking/ctrl_cmd` -> `device/cmd/tracking/ctrl_cmd_ack` (`TrackingCtrlCmdData` / `TrackingCtrlCmdAckData`)

UI flow: Tap on a target box in the live view (FollowStateProvider) -> closure 0x9c5548 (start) / 0x9c38a8 (cancel, "[FollowStateProvider] 目标已取消") -> model ctor 0x9c47ac -> encoder 0x9c458c.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `selectedId` | target id from data/tracking/target_data, 0..255 ("targetId" 必须在 0 到 255 之间) | C | 0x9c4800 range check; pp+0x20b70 |
| `startTracking` | 0 = cancel / stop tracking; 1 = start tracking the selected target | C | 0x9c55c4 mov x3,#1 (start closure) / 0x9c390c mov x3,#0 (cancel closure) |
| `selectedPosX` | normalised tap x 0..1 ("坐标必须在 0 到 1 之间"); 0 when cancelling | C | pp+0x20b68; 0x9c5590 |
| `selectedPosY` | normalised tap y 0..1; 0 when cancelling | C | pp+0x20b68; 0x9c5598 |
| `requestMode` | 0 = always 0 in this app build | C | stub 0x9c46b8 (set#5, const 0) |
| `reserved1` | 0 = always 0 | C | stub 0x9c4680 |
| `reserved2` | 0 = always 0 | C | stub 0x76054c |
| `reserved3` | 0 = always 0 | C | stub 0x9c4648 |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `result` | 0 = ok; 1 = invalid target (200403); 2 = target unavailable or lost (200404) | C | pp+0x20a78 Map<int,int>; 0 = ok [I] |
| `selectedId` | echo, must equal the request ("startTracking ACK 回显不匹配: requestedTarget=") | C | pp+0x20a10 |
| `startTracking` | echo, must equal the request | C | pp+0x20a10 / pp+0x20bd0 |

Device code map (pp+0x20a78): 1 -> 200403 "The tracking target is invalid. Please select it again.", 2 -> 200404 "The tracking target is unavailable or lost."

Example: `{"selectedId": 3, "startTracking": 1, "selectedPosX": 0.5, "selectedPosY": 0.6, "requestMode": 0}`

Stop example: `{"selectedId": 3, "startTracking": 0}`

### `speaker/play`

Play a sound effect on the robot speaker (horn button).  
`app/cmd/speaker/play_cmd` -> `device/cmd/speaker/play_rsp` (`SpeakerPlayCmdData` / `SpeakerPlayRspData`)

UI flow: Horn/trumpet button (ControlTimerMixin, icon24_fpv_trumpet, "喇叭音效下发失败") -> 0x13c7544.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `soundEffectId` | 0 = horn / trumpet (the only id the app sends) | C | 0x13c7594 stur xzr,[model+7] (only allocation of the request model); range 0..255 0x13c75ac |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok; 1 = invalid sound effect (200101); 2 = playback failed (200102); 4 = sound effect request error (200107) | C | pp+0x85ea0 |

Device code map (pp+0x85ea0): 1 -> 200101 "The selected sound effect is invalid.", 2 -> 200102 "Sound effect playback failed. Please try again.", 4 -> 200107 "The sound effect request is invalid. Please try again."

Example: `{"soundEffectId": 0}`

### `audio/op`

Start/stop the talk-back (intercom) audio path on the robot.  
`app/cmd/audio/op_req` -> `device/cmd/audio/op_rsp` (`AudioOpReqData` / `AudioOpRspData`)

UI flow: IntercomService.startRecording (0x135db58 -> 0x12f8e84 with true) / stopRecording (0x12f8b4c, false). 0x12f8ed4 converts the bool: operationType = flag ? 0 : 1.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `operationType` | 0 = start (intercom on); 1 = stop (intercom off) | C | 0x12f8ed4 tst #0x10 ; cset ne ; 0x135dce4 passes true (start), 0x12f8bb8 passes false (stop) |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok; 1 = audio operation not supported (200103) | C | pp+0x15928 |

Device code map (pp+0x15928): 1 -> 200103 "This audio operation is not supported."

Example: `{"operationType": 0}`

### `storage/op`

Switch the recording storage or format a medium (2 and 3 ERASE the medium - never send them casually).  
`app/cmd/storage/op_req` -> `device/cmd/storage/op_rsp` (`StorageOpReqData` / `StorageOpRspData`)

UI flow: Storage management page ("存储管理", "格式化SD卡或内置存储") -> thunks 0xe04864 ("switch") / 0xe05a60 ("format") -> 0x1522bb8 -> mapping 0xe05328(operation, target).

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `operationType` | 0 = use internal storage for recording; 1 = use SD card for recording; 2 = format internal storage; 3 = format SD card | C | 0xe05328: ("switch",internal)=0 @0xe054a0, ("switch",sdCard)=1 @0xe054f0, ("format",internal)=2 @0xe0537c, ("format",sdCard)=3 @0xe053ec |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok; 2 = storage access failed (200901); 3 = operation not supported (200902); 4 = no storage device (200903); 5 = file system not recognised (200904); 6 = storage busy (200905) | C | pp+0x999f8 |

Device code map (pp+0x999f8): 2 -> 200901 "The storage device could not be accessed.", 3 -> 200902 "This storage operation is not supported.", 4 -> 200903 "No storage device was detected.", 5 -> 200904 "The storage file system is not recognized.", 6 -> 200905 "The storage device is busy. Please try again."

Example: `{"operationType": 1}`

### `camera/capture_controls_set`

Manual exposure controls (pro mode): shutter, ISO, white balance, EV.  
`app/cmd/camera/capture_controls_set_req` -> `device/cmd/camera/capture_controls_set_rsp` (`CaptureControlsSetReqData` / `CaptureControlsSetRspData`)

UI flow: Pro-mode camera parameter panel -> 0x15df9fc (validation + mask) -> model ctor 0x11c57b0 -> encoder 0x11c5660.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `updateMask` | 1 = isProMode; 2 = shutter (shutterMode + shutterNs); 4 = ISO (isoMode + iso); 8 = white balance (wbMode + wbKelvin); 16 = evCompensation | C | bits built at 0x15dfb1c..0x15dfb8c (cset/lsl Smi -> 1,2,4,8,16); empty mask is refused ("empty_capture_controls_update") |
| `isProMode` | false = auto camera; true = pro/manual camera | C | model+0xf <- bool (0x11c57ec) |
| `shutterMode` | 0 = unset; 1 = auto; 2 = manual | C | 0x15dfbd0..0x15dfc18 (enum rCb auto/manual -> Smi 2/4 -> 1/2) |
| `shutterNs` | exposure time in nanoseconds; must be > 0 when shutterMode = 2 | C | 0x15dfa48..0x15dfa74; Int64 0x15dfc4c |
| `isoMode` | 0 = unset; 1 = auto; 2 = manual | C | 0x15dfc60..0x15dfcac |
| `iso` | ISO value; > 0 when isoMode = 2 | C | 0x15dfa94..0x15dfac0 |
| `wbMode` | 0 = unset; 1 = auto; 2 = manual | C | 0x15dfce4..0x15dfd30 |
| `wbKelvin` | white balance in Kelvin; > 0 when wbMode = 2 | C | 0x15dfae0..0x15dfb0c |
| `evCompensation` | EV compensation (float) | C | 0x15dfd74 ldur d0 |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `result` | 0 = ok | C | 0x15dfe04 cbnz result -> failure |
| `appliedMask` | must equal updateMask for success | C | 0x15dfe10 |
| `failedMask` | must be 0 for success | C | 0x15dfe1c |

Example: `{"updateMask": 3, "isProMode": true, "shutterMode": 2, "shutterNs": 10000000}`

### `camera/unified`

One-way "camera settings changed" command: cmdType says which setting triggered it, the message always carries the full current camera state.  
`app/cmd/camera/unified_cmd` -> `None` (`CameraUnifiedCmdData` / `None`)

UI flow: Generic sender 0x15e5178 (fills every field from the camera service state) called by: zoom 0x1290ec8 (4), EIS 0x12a3a44 (8), horizon lock 0x1230b50 (0x400), raw record 0x12923d4 (0x40), pro params 0x15e4b14 (0x80), legacy record 0x15f01ac (2); record profile 0x15fe928 (0x10) builds it directly. No seqNum (one-way).

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `cmdType` | 2 = record start/stop (legacy firmware path, see triggerFlags); 4 = zoom changed; 8 = EIS changed; 16 = record profile changed; 64 = RAW recording changed; 128 = pro-mode exposure indices changed; 1024 = horizon lock changed | C | 0x15f01f0 (x2=2 from 0x15feb3c), 0x1290f40 #4, 0x12a3af4 #8, 0x15fe9f4 #0x10, 0x12923f4 #0x40, 0x15e4f34 #0x80, 0x1230bb8 #0x400; range 0..65535 (0x11d17f4) |
| `triggerFlags` | 0 = none / stop (cmdType 2); 2 = start recording (cmdType 2) | C | 0x15feadc (action==1 ? 2 : 0) -> 0x15f01e4 boxed as named arg OMl -> model+0xf |
| `zoomData` | zoom ×10 (tenths); the app clamps to 10..20 = 1.0×..2.0× | C | 0x1290efc clamp(v, Smi 0x14=10, Smi 0x28=20) via 0x12b68f0; display v/10 "×" at 0xb09480 |
| `eisEnable` | 0 = off; 1 = on | C | 0x12a3a80 bool -> 1/0 |
| `eisLevel` | EIS strength, clamped 0..2 | C | 0x12a3ab4 clamp(v, Smi 0, Smi 4=2) |
| `horizonLock` | 0 = off; 1 = on | C | 0x1230b84 bool -> 1/0 |
| `storageType` | 0 = always 0 in this message | C | stub 0x76054c (set#7 const 0) |
| `rawRecordEnable` | 0 = off; 1 = on (the app only sends 1 with cmdType 64) | C | 0x12923ec named jYn = Smi 2 |
| `recordProfileId` | record profile (resolution/fps) id 1..65535 from capability/hardware_snapshot cameraRecordProfiles; 0 unless cmdType = 16 | C | 0x15fe95c..0x15fe96c, "录像规格 ID 超出范围" |
| `vtConfigIndex` | 255 = always 255 (no change) | C | stub 0x11d16a4 const Smi 0x1fe |
| `proModeEnable` | 0 = off; 1 = on | I | from pro params (named iYn) 0x15e5320.. |
| `expTimeIndex` | pro-mode shutter index | I | model+0x5f |
| `isoIndex` | pro-mode ISO index | I | model+0x67 |
| `evIndex` | pro-mode EV index; 9 when sending a profile change (assumed EV 0) | C | 0x15fea00 mov x6,#9 (raw) |
| `wbIndex` | pro-mode white-balance index | I | model+0x77 |
| `reserved` | 0 = always 0 | C | stub 0x11d14e4 |

Example: `{"cmdType": 4, "triggerFlags": 0, "zoomData": 15, "eisEnable": 0, "eisLevel": 0, "horizonLock": 0, "storageType": 0, "rawRecordEnable": 0, "recordProfileId": 0, "vtConfigIndex": 255, "proModeEnable": 0, "expTimeIndex": 0, "isoIndex": 0, "evIndex": 9, "wbIndex": 0, "reserved": 0}` - zoom to 1.5×; the device expects the full state, so send the other fields as currently set.

### `tracking/algo_switch`

Select the tracking model (person vs dog).  
`app/cmd/tracking/algo_switch_cmd` -> `device/cmd/tracking/algo_switch_cmd_ack` (`TrackingAlgoSwitchCmdData` / `TrackingAlgoSwitchCmdAckData`)

UI flow: TrackingModelProvider on connect ("设备连接已就绪，发送当前模型版本同步") 0x15b3a60 -> 0x15b3d38 -> closure 0x1101400 -> model 0x11020bc -> encoder 0x1102050.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `modelVersion` | 0 = human model ("人模型"); 1 = dog model ("狗模型") | I | value = provider.currentModel.index (0x15b3adc); enum YNb (human 0 / dog 1, wire==index) is the tracking target model used by the status decoder 0x79d9e8 |
| `reserved0` | 0 = always 0 | C | stub 0x67f924 |
| `reserved1` | 0 = always 0 | C | stub 0x67f8ec |
| `reserved2` | 0 = always 0 | C | stub 0x7a58e0 |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok; 1 = invalid algorithm version (200401); 255 = switch failed (200402) | C | pp+0x182a0 |
| `currentModelVersion` | model now active (0 human, 1 dog) | I | pp+0x18300 |

Device code map (pp+0x182a0): 1 -> 200401 "The tracking algorithm version is invalid.", 255 -> 200402 "The tracking algorithm could not be switched."

Example: `{"modelVersion": 0}`

### `tracking/param_update`

Write a tracking-engine parameter.  
`app/cmd/tracking/param_update_req` -> `device/cmd/tracking/param_update_rsp` (`TrackingParamUpdateReqData` / `TrackingParamUpdateRspData`)

UI flow: UWB follow setting (keys "uwb_follow_intent", "fpv_ctrl_uwb_status") -> closure 0xcc9f70 -> ctor 0xccab58.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `paramId` | 2 = UWB follow (value 1.0 = on, 0.0 = off) - the only id this app writes | I | 0xcc9fd4 mov x2,#2 (raw); meaning from neighbouring strings pp+0xab670..0xab688 |
| `paramValue` | float value | C | 0xcc9fcc d0 |
| `reserved` | 3 zero bytes | C | 0xcc9fb8 AllocateUint8Array(Smi 6 = 3) |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok; 1 = tracking parameter not found (200407); 2 = invalid value (200408) | C | pp+0xab6e8 |

Device code map (pp+0xab6e8): 1 -> 200407 "The requested tracking parameter was not found.", 2 -> 200408 "The tracking parameter value is invalid."

Example: `{"paramId": 2, "paramValue": 1.0, "reserved": "000000"}`

### `tracking/param_query`

Read a tracking-engine parameter.  
`app/cmd/tracking/param_query_req` -> `device/cmd/tracking/param_query_rsp` (`TrackingParamQueryReqData` / `TrackingParamQueryRspData`)

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `paramId` | 2 = UWB follow state | I | 0xcc8d18 mov x2,#2 |
| `reserved` | 3 zero bytes | C | 0xcc8d00 |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok; 1 = tracking parameter not found (200407) | C | pp+0xab590 |
| `paramValue` | float | C | decoder |

Device code map (pp+0xab590): 1 -> 200407 "The requested tracking parameter was not found."

Example: `{"paramId": 2, "reserved": "000000"}`

### `common/get_parameter`

Read a typed device parameter (KV store).  
`app/cmd/common/get_parameter_req` -> `device/cmd/common/get_parameter_rsp` (`CommonGetParameterReqData` / `CommonGetParameterRspData`)

UI flow: Typed wrapper getParameter 0xd57cbc(category, parameterId, timeout); response decoded by 0x14fb930 (checks echo "业务参数响应不匹配", type via PNb).

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `category` | 1 = system; 2 = camera; 4 = audio; 16 = speed gear / odometer (speedUnlock) | C | enum ONb wire values (pp+0x58d08 list, fromWire 0xd580bc) |
| `parameterId` | id within the category, 1..255. Seen: audio/1 smart noise reduction (uint8), audio/3 volume (int16), camera/17 (get only), system/<runtime> RC stick sensitivity (uint8), system string16 setting | C | 0x1512044, 0x14fb300, 0x1565c54, 0x15212d8, 0xdf76a8 |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `returnCode` | 0 = ok; 1 = parameter not found (200207); 3 = read/save failed (200209) | C | pp+0x58d60 |
| `type` | 1 = int8; 2 = uint8; 3 = int16; 4 = uint16; 5 = int32; 6 = uint32; 7 = int64; 8 = uint64; 9 = float; 10 = double; 11 = string16; 12 = string32; 13 = string64; 14 = string128 | C | enum PNb wire values + byte sizes (fromWire 0xd58018) |
| `len` | byte size of value: 1,1,2,2,4,4,8,8,4,8,16,32,64,128 for types 1..14 | C | PNb off_20 |
| `value` | raw bytes of the value (byte order not proven; little-endian assumed) | ? |  |

Device code map (pp+0x58d60): 1 -> 200207 "The requested parameter was not found.", 3 -> 200209 "The parameter could not be read or saved. Please try again."

Example: `{"category": 4, "parameterId": 3}`

### `common/set_parameter`

Write a typed device parameter.  
`app/cmd/common/set_parameter_req` -> `device/cmd/common/set_parameter_rsp` (`CommonSetParameterReqData` / `CommonSetParameterRspData`)

UI flow: Typed wrapper setParameter 0xd592f0(category, parameterId, timeout, type, value); AudioVolumeService and SmartNoiseReductionService re-read with GET after a missing ACK.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `category` | 1 = system; 2 = camera; 4 = audio; 16 = speed gear / odometer | C | enum ONb |
| `parameterId` | see get_parameter | C | params.py |
| `type` | 1 = int8; 2 = uint8; 3 = int16; 4 = uint16; 5 = int32; 6 = uint32; 7 = int64; 8 = uint64; 9 = float; 10 = double; 11 = string16; 12 = string32; 13 = string64; 14 = string128 | C | enum PNb |
| `len` | byte size for the type (see get_parameter) | C | PNb off_20 |
| `value` | raw value bytes | ? |  |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `returnCode` | 0 = ok; 1 = parameter not found (200207); 2 = type mismatch (200208); 3 = read/save failed (200209); 4 = invalid length (200210); 5 = read-only (200211); 6 = invalid value (200212) | C | pp+0x1e208 |

Device code map (pp+0x1e208): 1 -> 200207 "The requested parameter was not found.", 2 -> 200208 "The parameter type does not match.", 3 -> 200209 "The parameter could not be read or saved. Please try again.", 4 -> 200210 "The parameter length is invalid.", 5 -> 200211 "This parameter cannot be changed.", 6 -> 200212 "The parameter value is invalid. Please check and try again."

Example: `{"category": 4, "parameterId": 3, "type": 3, "len": 2, "value": "3200"}` - volume 50 as int16 (little-endian assumed)

### `parameter/query`

Read a motion / behaviour parameter of a control mode.  
`app/cmd/parameter/query_req` -> `device/cmd/parameter/query_rsp` (`ParameterQueryReqData` / `ParameterQueryRspData`)

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `modeType` | 1 = function layer (Manual/Spotlight shared); 2 = following mode | C | enum EEb wire values |
| `paramId` | see parameter/update | C |  |
| `reserved` | zero bytes | I |  |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = success; 1 = invalid parameter config (200501); 2 = not supported in this mode (200502) | C | pp+0x14f80 |
| `paramValue` | float | C |  |

Device code map (pp+0x14f80): 1 -> 200501 "The parameter configuration is invalid.", 2 -> 200502 "This parameter is not supported in the current mode."

Example: `{"modeType": 1, "paramId": 1}`

### `parameter/update`

Write a motion / behaviour parameter of a control mode.  
`app/cmd/parameter/update_req` -> `device/cmd/parameter/update_rsp` (`ParameterUpdateReqData` / `ParameterUpdateRspData`)

UI flow: ParameterCommand.update 0x12cfa88 (modeType 1, paramId 1..255 "参数ID超出范围 (应为 1-255)") and the MotionSense/SpeedLimit/PowerResponse settings pages (0x141b7a8, ctor 0x67a344).

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `modeType` | 1 = function layer (Manual/Spotlight shared); 2 = following mode | C | 0x12cfbbc mov x2,#1; enum EEb (function=1, following=2) |
| `paramId` | 1 = maxSpeed m/s; 2 = maxYawRate °/s; 3 = powerResponseLevel; 4 = circlingLinearVelocity m/s; 6 = uwbSmoothstepPower; 7 = uwbExpoPower; 8 = uwbMaxSpeed m/s; 9 = uwbMaxTurnSpeed °/s; 10 = midSpeed (mid gear) m/s; 11 = minSpeed (low gear) m/s; 13 = standingJumpDistance cm; 14 = midGimbalAngle °; 15 = lowGimbalAngle °; 18 = minTurnMode (direct reverse) | I | enum HEb (wire value, zh label, unit) used by SpeedLimitService/PowerResponseService; MotionSense ids 0x20..0x46 in enum yEb (see enums.motion_sense_params) |
| `paramValue` | float | C | 0x12cfbb4 d0 |
| `reserved` | 2 zero bytes | C | 0x12cfb9c / 0x141b98c AllocateUint8Array(x4 = Smi 4 -> length 2; the same Smi-length convention gives the 6-byte MAC at 0x14545bc, matching registry max_len 6) |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = success; 1 = parameter error (200501); 2 = mode not supported (200502); 3 = file write failed / update failed (200503) | C | pp+0x14998; enum GEb |

Device code map (pp+0x14998): 1 -> 200501 "The parameter configuration is invalid.", 2 -> 200502 "This parameter is not supported in the current mode.", 3 -> 200503 "The parameter could not be updated. Please try again."

Example: `{"modeType": 1, "paramId": 1, "paramValue": 1.5, "reserved": "0000"}`


**paramId 5 = Beni's own "interaction" (ego) switch** [C 2026-11-17]: the app's `EgoInteractionSwitch` /
`ParameterConfigService` (0x1588d8c -> 0x153f04c) calls `ParameterCommand.update(paramId 5, …)`: live 2026-11-19, 0.0 = ON and 2.0 = OFF
(0x153f108..0x153f124). Live: query {modeType 1, paramId 5} read 0.0; update to 2.0 -> retCode 0; restored to 0.0.
"Interaction" = Beni's on-device voice ("Beni Beni" [, jump / flip / come here]), touch and gesture reactions; it
pauses during manual control, tracking and recording. `SchedulerStatus.egoActive` stayed 0 with the switch on
(folded, camera or pet mode), and no message reached the app while "Beni Beni" was said: Beni does not publish
an on-device wake event to the app (watch_topics.py captures, captures/wake_watch_*.log).

### `game/control`

Control an on-device game session.  
`app/cmd/game/control_req` -> `device/cmd/game/control_rsp` (`GameControlReqData` / `GameControlRspData`)

UI flow: Game pages (Tug of war "Tug game control failed", treasure hunt, ...) -> 0x13451d8 -> ctor 0x7606f8; ack validated by 0x75cb28 ("Game control acknowledgement has a different game, action, or session").

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `gameType` | 0 = none; 16 = treasureHunt; 17 = motionSense; 18 = tugOfWar; 19 = arRacing; 20 = cameraBattle; 21 = holdGround (balance_domain); 22 = menuTest1; 23 = menuTest2 | C | enum ceb wire values, fromWire 0x75cd54 (compares off_14) |
| `action` | 0 = unknown; 1 = start; 2 = stop; 3 = pause; 4 = resume; 5 = reset; 6 = restart; 7 = confirmPosition; 8 = completeTutorial; 9 = join; 10 = declineJoin; 11 = leave; 12 = confirmPlayerReady | C | enum doc wire values, fromWire 0x75cc74 |
| `timestampNs` | phone timestamp ns | I |  |
| `version` | protocol version of the game control (from capability games) | ? |  |
| `flags` | game-specific flags | ? |  |
| `sessionId` | current game session id (from status/game/status) | I |  |
| `paramHash` | hash of the game parameters sent via data/robot/chase_game_params etc. | ? |  |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok; 1 = invalid parameter; 2 = game mismatch; 3 = phase not supported; 4 = busy; 255 = unknown | C | enum eoc, fromWire 0x75cdbc |
| `gameType` | echo | C | 0x75cb5c |
| `action` | echo | C | 0x75cb70 |
| `sessionId` | echo | I |  |

Example: `{"timestampNs": 0, "version": 1, "gameType": 18, "action": 1, "flags": 0, "sessionId": 0, "paramHash": 0}`

### `game/menu_get`

Read the on-robot game menu configuration.  
`app/cmd/game/menu_get_req` -> `device/cmd/game/menu_get_rsp` (`GameMenuGetReqData` / `GameMenuGetRspData`)

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `version` | 1 = only value used | C | 0x142f230 mov x0,#1 -> model+7; sent only when capability games version == 1 |

Example: `{"version": 1}`

### `game/menu_set`

Write the on-robot game menu configuration (nested message).  
`app/cmd/game/menu_set_req` -> `device/cmd/game/menu_set_rsp` (`GameMenuSetReqData` / `GameMenuSetRspData`)

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `configuration` | GameMenuConfiguration sub-message (slots) | ? | model ufb @0x14f6334 |

### `rc/vibration_set`

Set the vibration (haptics) level of a paired remote control.  
`app/cmd/rc/vibration_set_req` -> `device/cmd/rc/vibration_set_rsp` (`RcVibrationSetReqData` / `RcVibrationSetRspData`)

UI flow: RC settings "遥控器震动" -> 0x1563b10 -> 0x1563cb0 -> ctor 0xec6d20.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `level` | 1 = low; 2 = medium; 3 = high | C | 0x1563d18..0x1563d38 (RBb index 0/1/2 -> 1/2/3) |
| `receiverType` | from the paired receiver entry (common/accessory_list); must be non-zero | C | 0x1563b7c [recv+0x17] |
| `receiverIndex` | from the paired receiver entry; must be non-zero | C | 0x1563b70 [recv+0xf] |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `level` | 1 = low; 2 = medium; 3 = high | C | 0xec6294; other values -> "未知的遥控器震动等级" |

Example: `{"level": 2, "receiverType": 1, "receiverIndex": 1}` - receiverType/index values depend on the paired accessory

### `rc/vibration_get`

Read the RC vibration level.  
`app/cmd/rc/vibration_get_req` -> `device/cmd/rc/vibration_get_rsp` (`RcVibrationGetReqData` / `RcVibrationGetRspData`)

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `receiverType` | as vibration_set | C |  |
| `receiverIndex` | as vibration_set | C |  |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `level` | 1 = low; 2 = medium; 3 = high | C | 0xec6294 |

### `rc/function_key_mode`

Assign the remote control function (camera) button to a follow mode.  
`app/cmd/rc/function_key_mode` -> `device/cmd/rc/function_key_mode_ack` (`RcFunctionKeyModeData` / `RcFunctionKeyModeAckData`)

UI flow: RC button settings -> 0x1451490 -> ctor 0xaed15c -> encoder 0xaed06c.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `cameraBtnMode` | 3 = orbit clockwise; 4 = forward follow; 5 = backward follow | C | 0x14514e0..0x145150c (UI index 0 -> backward 5, 1 -> forward 4, >=2 -> orbitClockwise 3; enum nEb follow sub-mode wire values) |
| `gameBtnMode` | 0 = always 0 | C | 0x1451534 mov x3,#0 |
| `updateFlag` | 1 = always 1 | C | stub 0xaed0e4 const Smi 2 = 1 |
| `reserved` | 0 = always 0 | C | stub 0x7a58e0 |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok | I |  |

Example: `{"cameraBtnMode": 4, "gameBtnMode": 0, "updateFlag": 1, "reserved": 0}`

### `mic/scan`

Start/stop discovery of Bluetooth microphones.  
`app/cmd/mic/scan_req` -> `device/cmd/mic/scan_rsp` (`MicScanReqData` / `MicScanRspData`)

UI flow: "发现麦克风 / Discover Mic" sheet (closure 0x1454b6c, pp+0x9d248) starts; closure 0x1454a4c and 0xf95428 stop.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `action` | 0 = stop scan; 1 = start scan | C | 0x1454bc4 mov x1,#1 (discover sheet) / 0x1454aa8 stur xzr |
| `durationS` | 0 = device default (app always sends 0) | C | 0x1454bd0 / 0x1454aac stur xzr |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok; 1 = Bluetooth adapter unavailable or busy (200111) | C | pp+0x111e0 |

Device code map (pp+0x111e0): 1 -> 200111 "The Bluetooth adapter is unavailable or busy. Please try again."

Example: `{"action": 1, "durationS": 0}`

### `mic/source_select`

Choose the audio input used for recordings.  
`app/cmd/mic/source_select_req` -> `device/cmd/mic/source_select_rsp` (`MicSourceSelectReqData` / `MicSourceSelectRspData`)

UI flow: Microphone settings ("同一时间仅使用一支麦克风收音") -> 0x1454518 -> ctor 0xb063ac.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `kind` | 0 = none / off; 1 = Beni built-in microphone; 2 = Bluetooth microphone | C | 0x145456c..0x14545a0 (flag false -> 0; MAC list empty -> Smi 2 = 1; else Smi 4 = 2); enum yDc invalid/beni/btMic |
| `mac` | 6-byte Bluetooth MAC for kind 2, 6 zero bytes otherwise | C | 0x14545bc AllocateUint8Array(Smi 0xc = 6) / 0xb065f4 |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok; 1 = invalid audio source (200108) | C | pp+0x8b238 |

Device code map (pp+0x8b238): 1 -> 200108 "The audio input source is invalid. Please select it again."

Example: `{"kind": 1, "mac": "000000000000"}`

### `snapback/capture_control`

Enable the snapback (instant replay) capture buffer.  
`app/cmd/snapback/capture_control` -> `None` (`SnapbackCaptureControlData` / `None`)

UI flow: closure 0xa77a1c (SHb) -> ctor 0xa77fbc.

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `enabled` | 0 = off; 1 = on | C | 0xa77a58 bool -> 1/0 |
| `manualCaptureEnabled` | 0 = off; 1 = on | C | 0xa77a68 bool -> 1/0 |
| `captureVersion` | uint64 version/generation from the caller | ? | 0xa77a8c |

Example: `{"enabled": 1, "manualCaptureEnabled": 1, "captureVersion": 1}`

### `time/correction`

Set the robot clock from the phone.  
`app/cmd/time/correction_req` -> `device/cmd/time/correction_rsp` (`TimeCorrectionReqData` / `TimeCorrectionRspData`)

UI flow: DeviceTimeSyncCapability 0x12f5764: N x common/ping, average RTT, then time/correction ("TIME_SYNC_OK retCode=0").

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `timestamp` | phone wall clock, Unix epoch milliseconds (DateTime µs / 1000) | C | 0x12f5bb4..0x12f5be8 |
| `offset` | one-way latency in ms = average ping RTT (µs) / 2 / 1000 | C | 0x12f5b5c..0x12f5b84 |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `retCode` | 0 = ok; 1 = time correction failed (201401) | C | pp+0x15158 |

Device code map (pp+0x15158): 1 -> 201401 "Device time correction failed."

Example: `{"timestamp": 1795000000000, "offset": 12}`

### `mission/request`

Switch work mode / mission (bonus, not fully traced).  
`app/cmd/mission/request` -> `device/cmd/mission/request_ack` (`MissionRequestData` / `MissionRequestAckData`)

| request field | meaning / values | conf | evidence |
|---|---|---|---|
| `missionId` | 0 = reserved; 1 = FPV; 2 = following (跟拍); 3 = pet; 4 = game; 254 = production test | I | enum lEb wire values, decoded together with nEb by 0x9d45dc ("ctrlMode") |
| `subMode` | 0 = none; 1 = manual follow-shot; 2 = autonomous follow; 3 = orbit clockwise; 4 = forward follow; 5 = backward follow; 6 = directional follow; 7 = free follow; 8 = orbit counter-clockwise | I | enum nEb wire values (zh labels 手动跟拍/自主跟随拍摄/顺时针环绕跟随/...) |

| reply field | meaning / values | conf | evidence |
|---|---|---|---|
| `resultCode` | 0 = ok; 1 = mission request failed (201101) | C | pp+0x190b0 |

Device code map (pp+0x190b0): 1 -> 201101 "The mission request failed. Please check and try again."

## Status streams

### `status/camera/status` (`CameraStatusData`)

| field | meaning / values | conf | evidence |
|---|---|---|---|
| `recState` | 0 = not recording ("未录像"); 1 = recording ("正在录像") | I | 0x10cff38 (debug label; object identity with recState not proven) |
| `recordingState` | 0 = idle; 1 = recording; 2 = pre-recording | C | 0x7884ec reads raw+0xcf (tag 26) |
| `recDurationS` | elapsed recording seconds (×1e6 -> Duration) | C | 0x7885e4 raw+0x97 (tag 19) |
| `currentProfileId` | active record profile id (see camera/unified recordProfileId) | C | 0x78853c raw+0xc7 (tag 25) |
| `zoomData` | zoom ×10 | C | display /10 at 0xb09480 |
| `recordResponseVersion` | 2 => camera/record replies carry a validated state (see camera/record) | I | 0x15feafc |

### `status/tracking/status` (`TrackingStatusData`)

| field | meaning / values | conf | evidence |
|---|---|---|---|
| `status` | 0 = idle; 1 = tracking; 2 = lost; 3 = recovery ended (shown as idle); 255 = error | C | enum snb wire values, fromWire 0x79da8c; app state 0x79d798 |
| `targetType` | 0 = human; 1 = dog | C | enum YNb, fromWire 0x79d9e8 |
| `uwbFollowEnabled` | 0 = off; 1 = on (any non-zero) | C | 0x79d744 |

### `status/storage/status` (`StorageStatusData`)

| field | meaning / values | conf | evidence |
|---|---|---|---|
| `storageType` | 0 = internal storage; 1 = SD card (any non-zero) | C | 0x79b870 raw+0x27 |
| `sdStatus` | 0 = absent; 1 = ready; 2 = unmounted; 3 = error (any other value) | C | 0x79b8d4..0x79b914 raw+0x2f |
| `sdFsType` | 0 = raw / unformatted; 1 = exFAT; 2 = FAT32; 3 = unknown (any other value) | C | 0x79b918..0x79b958 |
| `internalUsedSpace` | bytes (UI divides by 1024) | I | 0x79b648 |

### `status/pmu/osd_status` (`PmuOsdStatusData`)

| field | meaning / values | conf | evidence |
|---|---|---|---|
| `soc` | battery state of charge % | C | BatteryData toString 0x10cf6d8 |
| `powerBits` | 1 = inputPresent (power input connected); 2 = isCharging | C | 0x138b1dc and #1, 0x138b1fc and #2 |
| `abnormalFlags` | raw bitmask, printed as hex ("abnormalFlags: 0x"); bits not decoded by the app | ? | 0x138b214 |

### `status/robot/status` (`RobotStatusData`)

| field | meaning / values | conf | evidence |
|---|---|---|---|
| `velocity` | cm/s (app divides by 100 -> m/s) | C | 0x138ae54..0x138ae5c |
| `obstacleDis` | cm (÷100 -> m) | C | 0x138ae74 |
| `pitchAngle` | 0.1° units (÷10) | C | 0x138ae88 |
| `gimbalAngle` | 0.1° units (÷10) | C | 0x138ae9c |
| `rollAngle` | 0.1° units (÷10) | C | 0x138aeb0 |
| `height` | mm (×0.001 -> m) | C | 0x138aec0 |
| `robotState` | raw; candidate enum YEb (0 released, 1 standingUp, 2 sittingDown, 3 active) not linked | ? | 0x138ae4c |
| `sportMode` | raw; not decoded in the projection 0x138adf0 (speed gear enum oEb low/medium/high is a candidate) | ? | 0x138aed0 |
| `abnormalFlags` | raw bitmask | ? | 0x138aed8 |

### `status/scheduler/status` (`SchedulerStatusData`)

| field | meaning / values | conf | evidence |
|---|---|---|---|
| `currentMode` | 1 = camera; 2 = game; 3 = pet; 10 = QA; 255 = unknown | C | enum qEb, fromWire 0x7dd89c |
| `requestSource` | 0 = app; 1 = remote control; 2 = voice; 3 = internal; 4 = safety; 255 = unknown | C | enum xEb, fromWire 0x7dd7f8 |
| `isLocked` | 0 = no; 1 = yes | C | 0x7dcfa4 == 1 |
| `isPaused` | 0 = no; 1 = yes | C | 0x7dcfbc == 1 |
| `egoActive` | 0 = no; 1 = yes | C | 0x7dcfd4 == 1 |
| `obstacleAvoidanceFlags` | low 4 bits used | C | 0x7dd7d4 |
| `subModeState` | byte blob; layout depends on (currentMode=camera, subMode 0/1/2): byte0 + floats/int16 (0x7dd09c, 0x7dd57c, 0x7dd364) | ? |  |

### `status/mic/status` (`MicStatusData`)

| field | meaning / values | conf | evidence |
|---|---|---|---|
| `activeKind` | 0 = invalid / none; 1 = Beni built-in; 2 = Bluetooth mic | I | enum yDc via 0xecc8a8 |
| `lastEventKind` | 0 = none; 1 = switchSuccess; 2 = switchTimeout; 3 = switchAborted; 4 = disconnect; 5 = audioOff; 6 = audioOn | I | enum ADc via 0xecc8a8 |
| `lastEventReason` | 0 = none; 1 = deviceUnknown; 2 = profileUnavail; 3 = auth; 4 = busy; 5 = noResponse; 6 = codecNotReady; 7 = pcmOpenFailed; 9 = recordAudioCommand | I | enum BDc via 0xecc8a8 |

### `status/rc/fsm_state` (`RcFsmStateData`)

| field | meaning / values | conf | evidence |
|---|---|---|---|
| `keyId` | 132 = camera/record button (keyId 0x84) - acted on by the camera service when eventType = 0x21 | I | 0x78e228 cmp #0x84 ; 0x78e234 cmp #0x21 in camera service Mzb |
| `eventType` | 33 = press event consumed for keyId 0x84 | I | 0x78e234 |
| `prevState` | RC FSM state ids not named in the app | ? |  |
| `nextState` | see prevState | ? |  |

### `status/game/status` (`GameStatusData`)

| field | meaning / values | conf | evidence |
|---|---|---|---|
| `state` | 0 = none; 1 = remotePrepare; 2 = robotPositioning; 3 = playerReady; 4 = refereeCheck; 5 = countdown; 6 = running; 7 = settlement; 8 = tutorialGate; 9 = gameMenu; 10 = devicePrepare; 11 = warmup; 12 = restartConfirm; 13 = joinLobby | I | enum goc (17 values) via 0xe68c84; field linkage inferred |
| `winner` | 0 = none; 1 = player 1; 2 = player 2; 3 = draw; 255 = unknown | I | enum hoc via 0xe68c84 |
| `gameType` | 16 = treasureHunt; 17 = motionSense; 18 = tugOfWar; 19 = arRacing; 20 = cameraBattle; 21 = holdGround | I | enum ceb |

## Other reply-code maps (not in the priority list)

- pp+0x110e0 (OTA upgrade codes): 16 -> 10, 24 -> 12, 32 -> 14
- pp+0x19600 `/cmd/capability/software_snapshot_req`, `/cmd/capability/software_snapshot_rsp`: 1 -> 201201
- pp+0x1ba48 `/cmd/security/device_attest_req`, `/cmd/security/device_attest_rsp`: 1 -> 200301, 2 -> 200302, 3 -> 200303, 4 -> 200304, 6 -> 200305, 7 -> 200306, 8 -> 200307, 9 -> 200308, 10 -> 200002, 11 -> 200309, 12 -> 200310, 13 -> 200311, 14 -> 200312, 15 -> 200313
- pp+0x1be20 `/cmd/security/core_board_sn_req`, `/cmd/security/core_board_sn_rsp`: 3 -> 200314, 4 -> 200304, 7 -> 200306
- pp+0x1d068 `/cmd/security/local_tls_identity_req`, `/cmd/security/local_tls_identity_rsp`: 3 -> 200303, 4 -> 200304, 7 -> 200306
- pp+0x2e7d0 (OTA upgrade codes): 1 -> 201005, 2 -> 200003, 3 -> 201001, 4 -> 201006, 5 -> 201007, 6 -> 201008, 7 -> 201002, 16 -> 201009, 17 -> 201010, 18 -> 201011, 19 -> 201012, 20 -> 201013, 21 -> 201014, 32 -> 201015, 33 -> 201016, 34 -> 201017, 35 -> 201018, 48 -> 201019, 49 -> 201020, 50 -> 201021, 51 -> 201022, 64 -> 201004, 65 -> 201023, 66 -> 201024, 67 -> 201025, 80 -> 201026, 81 -> 201027, 82 -> 201028, 83 -> 201003, 84 -> 201029, 96 -> 201030, 97 -> 201004, 98 -> 200001
- pp+0x3a7f8 `/cmd/common/get_partition_size_req`, `/cmd/common/get_partition_size_rsp`: 1 -> 200213, 2 -> 200214
- pp+0x56e70 `/cmd/nm/wifi_scan_req`, `/cmd/nm/wifi_scan_rsp`: 1 -> 201501, 2 -> 201507, 3 -> 201508, 4 -> 201509
- pp+0x57500 `/cmd/nm/wifi_provision_result_req`, `/cmd/nm/wifi_provision_result_rsp`: 1 -> 201506
- pp+0x57908 `/cmd/nm/wifi_provision_commit_req`, `/cmd/nm/wifi_provision_commit_rsp`: 1 -> 201501, 2 -> 201503, 3 -> 201504, 4 -> 201505
- pp+0x57cb8 `/cmd/nm/wifi_connect_req`, `/cmd/nm/wifi_connect_rsp`: 1 -> 201501, 2 -> 201502
- pp+0x583e8 `/cmd/mic/forget_req`, `/cmd/mic/forget_rsp`: 1 -> 200109
- pp+0x5a190 `/cmd/common/get_module_version_req`, `/cmd/common/get_module_version_rsp`: 1 -> 200215
- pp+0x5a5e8 `/cmd/common/accessory_control_req`, `/cmd/common/accessory_control_rsp`: 1 -> 200201
- pp+0x7e180 `/cmd/system/factory_reset_req`, `/cmd/system/factory_reset_rsp`: 1 -> 200001, 2 -> 200906, 3 -> 200907, 4 -> 201615, 5 -> 201608
- pp+0x9d9b0 `/cmd/vt/set_mode_req`, `/cmd/vt/set_mode_rsp`: 1 -> 201302, 2 -> 201303

Full app error-code text (2xxxxx device domain) is in `semantics.json` -> `app_error_codes`; the whole table (cloud 1xxxx/4xxxx, transport 3xxxxx too) is `re_work/semantics/out/errtable_9cbf04.json`.

## Unresolved

- `camera/record` requestId: the time source `ka::_kqd` is a bootstrap native; microseconds is inferred (any unique id works).
- `camera/unified` pro-mode indices (expTimeIndex/isoIndex/evIndex/wbIndex) -> physical values: tables come from capability/software_snapshot cameraCaptureControls at runtime; evIndex 9 = EV 0 is a guess. cmdType bits 1, 0x20, 0x100, 0x200 never sent by the app.
- `status/camera/status.recState`: label function 0x10cff38 (0 = not recording, 1 = recording) is not tied to the field by data flow; `recordingState` (tag 26) is confirmed.
- `status/robot/status.robotState` / `sportMode` / `abnormalFlags`: the projection 0x138adf0 copies them raw; enum candidates YEb (released/standingUp/sittingDown/active) and oEb (low/medium/high) are not linked by data flow.
- `status/pmu/osd_status.abnormalFlags`, `status/rc/fsm_state` state ids, `status/scheduler/status.subModeState` layouts.
- `common/get_parameter`/`set_parameter`: value byte order; parameter ids other than audio/1, audio/3, camera/17 are supplied at runtime (RC sensitivity, device-name string16).
- `parameter/update` modeType for the MotionSense table (static `nAb._weo`, late-final initialiser not traced).
- `game/control` version/flags/paramHash and `game/menu_set` configuration contents; `snapback/capture_control.captureVersion`.
- `tracking/param_update` / `param_query`: only paramId 2 (UWB follow, inferred from neighbouring strings) is used by the app.
- `rc/vibration_set` receiverType/receiverIndex concrete values (taken from the paired-receiver object at runtime).
- Commands with no Dart schema (see schema_extraction.md) have no semantics here.

## Tools (`re_work/semantics/`)

`sem.py` (str/pp/callers/dis/msg), `trace.py <ReqData>` (request chain + model allocation sites), `alloc.py <DartClass>`, `around.py <addr>`, `constsearch.py <int>`, `errtable.py <fn>`, `retmaps.py`, `enums.py`, `ppnear.py <regex>` (object-pool neighbourhood), `params.py` (get/set_parameter call sites), `build_semantics.py` (this file + semantics.json).

## Live verification (2026-11-17, real Beni on the home Wi-Fi via the gateway)

| Command / stream | Sent | Observed | Verdict |
|---|---|---|---|
| `camera/record` start | `{action: 1, requestId}` | `retCode 0, state 2`, requestId echoed, 1.45 s; `status/camera/status` → `recState 1`, `recordingState 1` | ✅ confirmed (recState 1 = recording, previously [I]) |
| `camera/record` stop | `{action: 2, requestId}` | `retCode 0, state 0`, 0.47 s; status back to 0/0; internal used space 4928 → 63776 | ✅ |
| `audio/op` start | `{operationType: 0}` | `retCode 0`; audio substream 0 → ~46 kbps (Opus 48 kHz mono, 20 ms packets, no gaps) | ✅ confirms op 0 turns on Beni's mic stream (was [I]) |
| `audio/op` stop | `{operationType: 1}` | `retCode 0`; audio substream → 0 | ✅ |
| `common/get_version` etc. | empty | firmware 26.10.28.4, hw 0x3001 | ✅ |
| Streams | — | 15 of 31 active; soc 96, powerBits 1 (input present), tracking 2 candidate targets @25 Hz, storage internal only / SD absent, mic built-in, scheduler camera mode, locked | ✅ decode by name |
| `tracking/ctrl` start | `{selectedId, 1, box centre, requestMode 0, reserved1..3 0}` then `mission/request` Follow | acked `{result 0, echo}`; Beni locks on and follows the person (user-confirmed 2026-11-17). Without reserved1..3 Beni drops the request silently (no ack, no selection) | ✅ |

## Reboot test (2026-11-17 07:28, user power-cycled Beni on the home Wi-Fi)

Beni came back as its hotspot. Read over the hotspot before re-provisioning (`beni_ap_session.py live --diag`):

| | before reboot (on the home Wi-Fi, over the LAN) | after reboot (hotspot) |
|---|---|---|
| `wifi_scan` recentSsid | `HOMEWIFI` | `HOMEWIFI` |
| `wifi_scan` recentPsk | 36 B | **empty** |
| `wifi_provision_result` | success, ok, 192.168.1.50, ch 153 | same record (stale, survived the reboot) |

**The passphrase is not kept across a reboot**; the SSID and the result record are. With no passphrase
Beni cannot rejoin and stays on its hotspot. `wifi_switch_to_station` (sent empty — no app schema) got no
reply. Re-provisioning (connect → start → commit, WPA2) put it back on the home Wi-Fi in ~6 s.

Our sequence is the app's: `RobotWifiProvisionService` sends exactly connect → start → commit (0x151a120:
"commit: prepare ACK 已到达，下发真正配网" = the *start* ACK arrived, now send the commit; then "commit:
板端已接受"), same triggerSource 2, and nothing else to Beni afterwards (success = BLE advert gone / cloud
says online). The only input that differs is `mqttEndpoint`: the app passes the cloud endpoint from
`/account/v1/login/endpoint`; we pass a dummy `mqtt://` LAN broker that Beni never contacts.
Meanwhile Beni keeps **TLS MQTT (8883) sessions to Mondo's cloud** (8.135.47.6, 8.129.236.41) and makes
HTTPS calls (39.108.170.9, 8.129.111.131) — pf states on OPNsense, 2026-11-17.

Open: (a) Beni saves the passphrase only after its provisioning-endpoint MQTT check succeeds, or (b) it
never saves it and the official app re-provisions from its own cached copy (the app has a `[recentWifi]`
flow and caches Wi-Fi/hotspot credentials). Test (a) by provisioning with the real cloud endpoint string
and rebooting. Either way `scripts/beni/beni_keeper.sh` heals it automatically.


## Live 2026-11-17 (afternoon): topics, sounds, audio

- **24 commands use non-`_req` topics** (catalog `req_topic`): `speaker/play_cmd`, `tracking/ctrl_cmd`,
  `mission/request`, `camera/unified_cmd`, `data/audio/playback_data`, `led/ctrl_oneway`, ... The gateway
  used to send all of them to `..._req`, which Beni ignores; fixed in `AppCore.request(topic=)`.
  Commands without an `rsp_topic` are one-way (no reply awaited).
- **`speaker/play` soundEffectId:** 0 (horn) and **1** play; 2..20 -> retCode 1 "invalid sound effect".
  The app's `DeviceSoundEffect` enum has only `trumpet` (0).
- **`audio/play_file`:** no reply to empty / tag-1 int / tag-1 string requests (no app schema).
- **Intercom listen:** `audio/op 0` -> Beni mic Opus on substream 2, decoded live to 48 kHz PCM
  (gateway `beni/audio.py`, WS `/api/audio/ws`).
- **Talk-back (`AudioPlaybackData` on `app/data/audio/playback_data`) WORKS** with the app's shape:
  **no WireHeader** (the app's publisher passes seq=null for "none"-semantics topics, 0x12d6a68),
  **encodingType 1**, data **zero-padded to 960** (dataSize = real length), libopus 48 kHz mono 20 ms.
  Found with a 9-variant beep test heard by the user (only "none/1/padded" played); encodingType 0, a
  seqNum header or unpadded data are silent. Acoustic loopback through Beni's own mic can't verify it
  (echo cancellation).
- **Jump/flip:** the stunt pulse reaches Beni; at **12 % battery** Beni refused jumps with a red flash and
  an unhappy sound (likely a low-battery interlock). Retest charged; then FPV `mission/request`.

## Wi-Fi persistence (2026-11-17, five supervised reboots)

- The app sends `mqttEndpoint` as a **bare hostname**; Beni's broker is `cn-mqtttest.mondorobotics.com`
  (OPNsense DNS log at boot; also `thingtest.mondorobotics.com` for HTTPS — Mondo's test environment, RC
  firmware). Our old `mqtt://host:port` never persisted.
- With the bare host, the passphrase survives a reboot when the **last provisioning happened over the
  LAN** (Beni already on the home Wi-Fi): kept 2/2. Provisioned over the hotspot: lost 1/1.
- Beni **always boots into its hotspot** and does not rejoin by itself (5-minute no-intervention test).
  The official app reconnects it with the passphrase Beni reports (`wifi_scan` recentSsid/recentPsk).
- Resulting design: helper host keeper reconnects over the hotspot with Beni's own saved network
  (`beni_ap_session.py --recent`, credentials file only as fallback); then the gateway re-provisions the
  same network over the LAN once per boot (`beni/wifipersist.py`) so it stays saved for the next reboot.
