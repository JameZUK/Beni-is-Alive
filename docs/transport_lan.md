# Beni — transports & LAN/API reachability

## Four transports for the same `/cmd/*` command layer
1. **BLE GATT (ProtocolV0)** — service FFF0, FFF1 write / FFF3 notify. Used near the device, for
   pairing + provisioning + control. Plaintext when unactivated; cipher when activated (§10).
2. **MQTT5** — the networked command bus once the robot is on Wi-Fi. `mqtt://` broker; command
   topic **`/mqtt5-command/v1/device/{sn}`**, a `responseTopic`, status/event topics
   `/status/gateway/analytics_event_transfer`, `/status/hms/event_broadcast`. The same ProtocolV0
   command envelope rides inside MQTT payloads.
3. **Zenoh** — `mondoapp/zenoh_control` control abstraction ("active Zenoh generation is not ready"),
   layered with the MQTT/command bus. The **`generation`** field in the command envelope
   (`COORDINATION_GENERATION`, `expectedGeneration`) is an epoch/session number coordinating handoff
   between BLE and network transports and across reconnects.
4. **Agora RTC** (`mondo/agora_rtc`) — live video only.

Plus two local HTTP(S) surfaces:
- **SoftAP cleartext config API**: `http://192.168.7.1:8010/config/v1/local/{status,query,commit,version}`
  — reachable when joined to the robot's `Beni-XXXXXX` AP. Cleartext. (A `:8080` is also referenced.)
- Cloud REST `global-api.mondorobotics.com` `/app/v1/user-device/{sn}/...` (account, binding, OTA…).

## The key lever: `mqtt_endpoint` is set at provisioning time
`NmWifiProvisionStartReqData.mqtt_endpoint` (strings: `mqtt_endpoint`, `mqttEndpoint`, `mqttEndpointLen`,
`mqttResv`, `mqtt://`) tells the robot **which MQTT broker to connect to** for its command bus. The app
normally points it at Mondo's cloud broker. If **we** drive provisioning (plaintext, on an unactivated
robot), we can set `mqtt_endpoint` to **our own broker on the LAN** → the robot connects to us → we
publish `/mqtt5-command/v1/device/{sn}` commands and receive its responses/telemetry, entirely on the
home network, no cloud.  [I — strong, from field semantics; needs live confirmation]

Broker auth: likely mTLS using the device's `local_tls_identity` (`chain_pem` + `device_sn`). On an
unactivated device without a cloud-issued cert this may be absent/relaxed — to verify live. [?]

## Reachability matrix for "access Beni's API from the home network"
| Device state | On HOMEWIFI? | What we can reach |
|---|---|---|
| Unactivated, provisioned by us (plaintext) | yes | plaintext ProtocolV0 over BLE; **our MQTT broker** if we set mqtt_endpoint; SoftAP config API while on its AP |
| Activated + bound (normal) | yes | command bus via Mondo cloud MQTT (cipher, cloud-shared key); Agora video; local TLS endpoints |
| Activated, **we hold cloudsharedkey** (self-activation) | yes | full encrypted command bus as the app — see activation_flow.md / crypto_model.md |

## Implication
The cleanest "full LAN control" is: factory-reset → drive plaintext provisioning → set the robot's
`mqtt_endpoint` to a local broker we run → command it over MQTT5 on the LAN in plaintext. This gives the
whole command catalog (tracking, camera, recording, games, params, storage, OTA) without the cloud and
without breaking any crypto. Confirmation pending a reset device.

## Addendum — the "local connection" is a mutual-TLS Local HTTPS session
`device_transport.v1.*` is the transport abstraction (`DeviceTransportMode`, `DeviceTransportFailureReason`,
`device_transport.v1.identity`, `device_transport.v1.installation`). The local path is **HTTPS**, not
plain HTTP: "Local HTTPS session creation failed", "Local HTTPS session is unavailable". The robot runs a
local HTTPS server authenticated with its `local_tls_identity` (`chain_pem` + `device_sn`); the app does
mutual TLS to it on the LAN. ("Device security identity has been revoked/not found" = this cert can be
revoked.) So for an ACTIVATED robot, direct LAN control = Local-HTTPS + the cipher-gated ProtocolV0
command layer. For an UNACTIVATED robot (no cert) the local path falls back toward the cleartext SoftAP
config API (`192.168.7.1:8010`) / plaintext ProtocolV0. Robot LAN-IP discovery appears cloud-assisted
(no standard `_tcp` mDNS service strings found) [I/?].

## ★ The full BLE control stack (deeper than one layer) — scoping reality
Driving the robot over **BLE** is not "send a ProtocolV0 frame". The layers are:
```
BLE GATT (FFF1 write / FFF3 notify, negotiated ATT MTU)
  → ProtocolV0 frame  [55 len 00 cmd payload crc8]   (ble_auth 0x52 sets the XOR session key)
    → UCP             custom reliable connection: handshake, MTU negotiate, seq, "generations"
                      (strings: Zenoh-over-UCP, ucpConnect, NegotiateMtuRequest, setActiveUcpSession,
                       RecoverableUcpConnectPhaseStep, "UCP connection has no active generation")
      → Zenoh         pub/sub session; routes by key-expr app/…/cmd/<group>/<name>_req
        → protobuf    <Name>Req{ WireHeader{seqNum}, data }   (docs/proto_wire.md)
```
Only **ping 0x50 / get_version 0x51 / ble_auth 0x52** are bare ProtocolV0 primitives (usable today for
the plaintext liveness check). Every real command — including the **activation** ones
(`core_board_sn`, `device_attest`, `device_activate`) — is a **Zenoh** message and therefore needs the
**UCP + Zenoh** carriage. So both `beni_client.py` provisioning AND `activate_beni.py` depend on this
stack over BLE.

### Implication for tooling (revised recommendation)
Reimplementing **UCP** (custom, undocumented) + the Zenoh session over BLE is a large, uncertain effort.
Three more tractable routes to "our own tool" control, in preference order:
1. **Network Zenoh.** Provision the (reset) robot onto the LAN *via the app's onboarding* (it handles
   UCP/Zenoh), then talk to the robot's **networked** command bus with the **official `zenoh` library**
   (no need to reimplement Zenoh) — publish `app/…/cmd/*` topics directly. Command payloads are the
   recovered protobuf; plaintext if unactivated, XOR(cloudsharedkey) if activated. Verify the robot's
   LAN Zenoh/locator endpoint live. **[I — most promising]**
2. **SoftAP HTTP.** `http://192.168.7.1:8010/config/v1/local/commit` (JSON/protobuf) bypasses Zenoh
   entirely — needs the robot's SoftAP password (open/known on an unactivated device? verify).
3. **Empirical BLE replay.** Capture the app's real BLE exchanges on a reset device and replay/adapt —
   the practical way to pin UCP without reversing it.

Bottom line: the **protobuf + crypto are solved**; the remaining work is the **transport carriage**, and
the cheapest path is to let the app do the on-ramp (provision to LAN) and then drive the **network**
Zenoh bus with standard libraries, rather than reimplement UCP-over-BLE.
