# Beni gateway API — v1 contract

The gateway (`app/gateway`, Python, runs on dev) holds one encrypted session to Beni and serves this
API. The PWA (`app/web`) only talks to this API. Auth is done by the front proxy (nginx + Authelia,
`app/deploy`); the gateway binds to `127.0.0.1` and trusts the proxy.

Base path: `/api`. JSON everywhere. Timestamps are Unix milliseconds (`ts`). Bytes are hex strings
unless a field says otherwise.

## Concepts

- **Command path:** `group/name`, e.g. `common/get_version`, `nm/wifi_scan`. Wire topics are
  `app/cmd/<path>_req` → `device/cmd/<path>_rsp` (or `_ack`). 79 commands, see `docs/beni_commands.md`.
- **Stream:** a topic Beni publishes on its own: `device/status/<group>/<name>` or
  `device/data/<group>/<name>` (31 of them). Key in the API: `status/<group>/<name>` or
  `data/<group>/<name>`.
- **Schema registry:** message definitions extracted from the app (`app/gateway/beni/schema/registry.json`):
  messages → fields `{tag, name, type, message?, enum?, repeated?}`, enums → `{name: value}`.
- **Danger levels:** `read` (no side effects), `control` (changes behaviour, reversible),
  `destructive` (factory reset, deactivate, OTA, Wi-Fi changes, storage delete). Destructive calls
  need `"confirm": "<path>"` in the body.

## REST

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/health` | — | `{ok, version, mode: "live"\|"sim", uptime_s}` |
| GET | `/api/link` | — | `LinkStatus` (below) |
| POST | `/api/link/reconnect` | — | `{ok}` |
| GET | `/api/device` | — | `DeviceInfo` (below) |
| GET | `/api/state` | — | `{streams: {<key>: StreamValue}}` |
| GET | `/api/state/{key}` | — | `StreamValue` (key like `status/robot/status`) |
| GET | `/api/schema` | — | the registry: `{messages, enums, commands, streams}` |
| GET | `/api/commands` | — | `[CommandInfo]` |
| POST | `/api/cmd/{group}/{name}` | `CommandCall` | `CommandResult` |
| GET | `/api/events?since=<ts>&limit=<n>` | — | `[Event]` newest last |
| GET | `/api/messages?limit=<n>&topic=<substr>` | — | `[WireMessage]` newest last (debug ring buffer) |
| GET | `/api/config` | — | `{beni_host, beni_port, ...}` (no secrets) |
| PUT | `/api/config` | partial config | `{ok}` |
| GET | `/api/debug/bundle` | — | `application/zip`: logs, recent messages, link stats, config (secrets stripped) |

### Types

```ts
type LinkStatus = {
  state: "disconnected" | "connecting" | "handshake" | "ready" | "error";
  since: number;                 // ts of last state change
  target: { host: string; ip: string; port: number };
  error?: string;
  ucp: { rx_dgrams: number; rx_segs: number; in_order: number; held: number; dup: number;
         tx_acks: number; rexmit: number; rcv_nxt: number; peer_una: number | null;
         rtt_ms?: number; rx_kbps: number; tx_kbps: number; video_kbps: number };
  zenoh: { zid?: string; peer_zid?: string; lease_ms?: number; keyexprs: number };
  secure: { sid?: string; seq_tx: number; seq_rx: number; established_at?: number; rekeys: number };
};

type DeviceInfo = {
  sn: string; core_board_sn?: string; name?: string;
  firmware?: string; hardware?: string; loader?: string;
  crypto?: { batch_id?: string; [k: string]: unknown };
  activation_state?: number; activated?: boolean;
  network?: { ip?: string; hostname?: string; ssid?: string; mac?: string };
  capabilities?: { video_modes?: { id: number; resolution: string; fps: number; aspect?: string[] }[];
                   [k: string]: unknown };
  raw: Record<string, unknown>;  // every response used to build this, decoded
};

type StreamValue = { key: string; topic: string; message?: string; value: unknown;
                     ts: number; count: number; rate_hz: number };

type CommandInfo = { path: string; req_topic: string; rsp_topic?: string; timeout_ms?: number;
                     danger: "read" | "control" | "destructive"; req_message?: string;
                     rsp_message?: string; fields?: Field[]; notes?: string };
type Field = { tag: number; name: string; type: string; message?: string; enum?: string;
               repeated?: boolean; max_len?: number };

type CommandCall = { data?: Record<string, unknown>;   // field name -> value (bytes as hex)
                     raw_hex?: string;                  // send these protobuf bytes as `data` instead
                     timeout_ms?: number; confirm?: string };
type CommandResult = { ok: boolean; path: string; seq: number; latency_ms?: number;
                       response?: Record<string, unknown>; response_raw_hex?: string;
                       error?: string };

type Event = { ts: number; level: "debug" | "info" | "warn" | "error"; source: string;
               message: string; data?: unknown };
type WireMessage = { ts: number; dir: "tx" | "rx"; topic: string; kind: "ctl" | "sealed" | "plain";
                     seq?: number; message?: string; decoded?: unknown; raw_hex: string; size: number };
```

### Senses (gestures and touches, `beni/senses.py`)

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/senses` | — | `{reading, error, settings: {react, notes, custom}, events: [SenseEvent], live, gestures, touches, custom: [SenseItem], raw_stats, labels, actions, eye_shows, suggested_names, capture, counts, unparsed, layouts}` |
| POST | `/api/senses/settings` | `{settings?: {react?, notes?, custom?}, bindings?: {<key>: {action, arg}}}` | the status; 400 on an unknown key/action/sound |
| POST | `/api/senses/label` | `{raw, name}` (`""` forgets) | the status |
| POST | `/api/senses/capture` | `{name, seconds 1..8}` | `SenseCapture` (gesture lab: the class seen most gets the name) |
| POST | `/api/senses/test` | `{key}` | `SenseEvent` (`sim: true`, goes through its binding like a real one) |
| GET | `/api/senses/unparsed` | — | `{topic: {len, hex, ts}}`: records no layout fitted |

Keys: `g101..g107` Beni's gestures, `t201..t206` touches, `r<class>` gestures named in the lab, `m<motion>`
other motions Beni played (feed only). Actions: `none`, `brain` (Claude reacts), `sound` (arg: sfx id),
`eyes` (arg: light show), `stop`, `follow`, `dance`.

### Map and navigation (`beni/odometry.py`, `beni/nav.py`; re_work/media/fw/NAVIGATION.md)

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/api/places` | — | `{x, y, heading, distance, places, trail, notice, tracking, obstacles: [[x, y, "seen"\|"brake"\|"bump"]] (10 cm cells), obstacles_rev, nav: NavStatus}` |
| POST | `/api/places` | `{action: remember\|forget\|here_is\|reset\|clear_seen\|clear_obstacles, name?}` | the map |
| POST | `/api/places/go` | `{name}` or `{x, y}`, `anyway?: true` | `{ok, started: true, places}` at once: Beni drives round the obstacles in the background (progress in `nav`, the result also goes to the chat). 409 when too dark for its avoidance (unless `anyway`), busy, e-stopped or not connected |
| POST | `/api/places/walls` | — | `{ok, started, places}`: Beni turns round on the spot so its depth camera maps the walls |
| POST | `/api/places/scan` | `{wide?}` | the brain looks round and puts recognised things on the map |

`NavStatus`: `{active, kind: go|walls, label, goal: [x, y], route: [[x, y]...] (goal last), phase:
starting|planning|driving|looking|mapping|done, text, blocks, result, started, ended, dark: string|null (why Beni
can't see obstacles now), ahead_m (its depth camera's free distance ahead), look (settings nav_look: the brain
looks round and picks a way when blocked), sense}`.

## WebSocket `/api/ws`

Client → server:
```json
{"type": "subscribe", "channels": ["link", "state", "events", "messages"]}
{"type": "unsubscribe", "channels": ["messages"]}
{"type": "cmd", "id": "c1", "path": "common/get_version", "data": {}}
```
Server → client:
```json
{"type": "hello", "version": "1", "mode": "live", "link": {...LinkStatus}}
{"type": "link", "data": {...LinkStatus}}                 // on change, and every 1 s while ready
{"type": "state", "key": "status/robot/status", "data": {...StreamValue}}
{"type": "event", "data": {...Event}}
{"type": "message", "data": {...WireMessage}}             // only if subscribed to "messages"
{"type": "cmd_result", "id": "c1", "data": {...CommandResult}}
{"type": "sense", "data": {...SenseEvent}}                // channel "senses": a gesture or touch
```

## Video (later)

`GET /api/video/ws` — binary WebSocket of the video elementary stream once its format is known;
the first text frame describes the codec (`{"codec":"h264|h265","width":…,"height":…}`).

## Simulator mode

`BENI_GATEWAY_MODE=sim` runs a built-in fake Beni: link goes `ready`, streams tick with plausible
values, read commands answer, control commands succeed, destructive commands answer after `confirm`.
The PWA must be fully usable against sim.
