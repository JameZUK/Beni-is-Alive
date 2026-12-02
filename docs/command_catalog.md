# Beni — complete command catalog (`/cmd/*`)

The robot exposes a Zenoh/ProtocolV0 command bus. Every topic has `_req`/`_rsp` (or
`_cmd`/`_ack`) and a protobuf `*ReqData`/`*RspData`. Carried over BLE (ProtocolV0) when near,
or over the network (Agora/Zenoh) when connected. Field names below are confirmed from
strings; field **numbers** are in `proto_wire.md`. Legend: 🔓 pre-cipher (works plaintext on an
unactivated device) · 🔒 cipher-gated when activated.

## common (device basics)
| topic | purpose | key fields |
|---|---|---|
| `common/ping` 🔓 (cmd 0x50) | liveness | — |
| `common/get_version` 🔓 (0x51) | versions | Rsp: firmware_version, hardware_version, loader_version |
| `common/get_module_version` | per-module versions | Rsp: firmware/hardware/loader_version |
| `common/get_crypto_info` | crypto/activation hints | Rsp: batch_id, reserved |
| `common/get_parameter` / `set_parameter` | KV config | Rsp: value |
| `common/get_partition_size` | flash partition sizes | — |
| `common/accessory_list` / `accessory_control` | list/control accessories (motion tracker, gamepad…) | AccessoryControlAction enum |
| `common/accessory_activation_report_ack` | ack accessory activation | — |

## nm (networking — the provisioning surface)
| topic | purpose | key fields |
|---|---|---|
| `nm/wifi_scan` | robot scans APs | Rsp: aps[](NmWifiApInfo{ssid,bssid,resv}), recent_ssid, recent_psk, resv |
| `nm/wifi_connect` | **robot joins a network** | Req: ssid, psk · Rsp: ssid, resv |
| `nm/wifi_provision_start` | begin provisioning session | Req: mqtt_endpoint · Rsp: uuid, resv |
| `nm/wifi_provision_commit` | commit chosen network | Rsp: uuid, resv |
| `nm/wifi_provision_result` | outcome after join | Rsp: ssid, ipv4, uuid, resv |

## security (activation / binding / identity) — gateway to the cloud-shared key
| topic | purpose | key fields |
|---|---|---|
| `security/device_attest` | device hardware attestation | Rsp: cert_der, signature |
| `security/device_activate` | activate device | Rsp: request_id |
| `security/device_activation_state` | query activation status | — |
| `security/core_board_sn` | core board serial | Rsp: core_board_sn |
| `security/local_tls_identity` | local TLS identity chain | Rsp: chain_pem, device_sn |
| `robot/sn` | robot serial | Rsp: sn |

## camera (capture + motion replay)
| topic | purpose | key fields |
|---|---|---|
| `camera/record` | start/stop recording | CameraRecordAction, CameraRecordProfile.resolution_text |
| `camera/pre_record_get` / `pre_record_set` | pre-record buffer | PreRecordingDuration |
| `camera/capture_controls_set` | zoom/FOV/etc. | — |
| `camera/unified_cmd` | consolidated camera control | — |
| `camera/relative_trajectory_replay*` | record & replay camera moves | UploadAndStartReqData{trajectory_id,trajectory_name,bearing_offset_rad,distance_ratio_offset,target_hfov_offset_ratio,target_vfov_offset_ratio,zoom,time_ms}; Catalog/Query descriptors |

## tracking (the follow/track engine — core robot behaviour)
| topic | purpose | key fields |
|---|---|---|
| `tracking/ctrl_cmd` | start/stop/steer tracking | TrackingTargetData.targets |
| `tracking/algo_switch_cmd` | switch tracking algorithm | (modes: Spotlight/Parallel/Tail/Follow…) |
| `tracking/param_query` / `param_update` | tracking parameters | TrackingParamUpdate |

## rc (remote control / gamepad)
| topic | purpose | key fields |
|---|---|---|
| `rc/function_key_mode` | map function keys | RcFunctionKeyModeAck |
| `rc/joystick_calib` | joystick calibration | — |
| `rc/vibration_get` / `vibration_set` | haptics | — |

## game
| `game/control`, `game/menu_get`/`menu_set`, `game/player_input` | on-device games | GameStatus{player_state,score}, menu effective_slots |

## media I/O
| group | topics |
|---|---|
| speaker | `speaker/play_cmd` / `play_rsp` |
| audio | `audio/op` |
| mic | `mic/scan`, `mic/source_select`, `mic/saved_list`, `mic/forget` — MicStatus{active_mac,target_mac} |

## system / maintenance
| topic | purpose |
|---|---|
| `system/factory_reset` 🔒 | factory reset (unbinds, clears user data, SD preserved) — cipher-gated, so unusable on the activated device; reset via app/backend/physical |
| `ota/upgrade_control` + `ota/upgrade_progress` | firmware update control (see ota_firmware.md) |
| `parameter/query` / `update` | parameter store |
| `storage/op` | SD-card / storage ops |
| `time/correction` | clock sync |
| `mission/request` | mission execution |
| `hms/action_request` + `active_snapshot` | health-monitoring: fault_codes, severities, module_ids, instance_ids, timestamps |
| `capability/hardware_snapshot` / `software_snapshot` | capability discovery |
| `vt/set_mode` / `disconn` | video-transmission mode |
| `snapback/capture_control` + `SnapbackReady{snapshot_id,metadata}` | snapback capture |
| `tracking`/`tug`/`uwb`/`scheduler` status | TugStatus{input_quality}, UwbRcStatusList, SchedulerStatus{sub_mode_state} |
| `log/with_metadata` | device log upload |
| `gateway/analytics_event_*` | analytics |

**Takeaway:** once we can speak ProtocolV0 (plaintext on an unactivated device, or encrypted with
the cloud-shared key on an activated one), this entire surface — tracking, camera, recording, games,
accessories, parameters, storage, OTA, health — is drivable. "Full control as the app" = this catalog.
