// Types for the Beni gateway API v1 — mirrors docs/api_contract.md exactly.

export type Ts = number; // Unix milliseconds

export type LinkState = 'disconnected' | 'connecting' | 'handshake' | 'ready' | 'error';

export interface LinkStatus {
  state: LinkState;
  since: Ts;
  target: { host: string; ip: string; port: number };
  error?: string | null;
  ucp: {
    rx_dgrams: number;
    rx_segs: number;
    in_order: number;
    held: number;
    dup: number;
    tx_acks: number;
    rexmit: number;
    rcv_nxt: number;
    peer_una: number | null;
    rtt_ms?: number;
    rx_kbps: number;
    tx_kbps: number;
    video_kbps: number;
  };
  zenoh: { zid?: string; peer_zid?: string; lease_ms?: number; keyexprs: number };
  secure: { sid?: string; seq_tx: number; seq_rx: number; established_at?: Ts; rekeys: number };
}

export interface VideoMode {
  id: number;
  resolution: string;
  fps: number;
  aspect?: string[];
}

export interface DeviceInfo {
  sn: string;
  core_board_sn?: string;
  name?: string;
  firmware?: string;
  hardware?: string;
  loader?: string;
  crypto?: { batch_id?: string; [k: string]: unknown };
  activation_state?: number;
  activated?: boolean;
  network?: { ip?: string; hostname?: string; ssid?: string; mac?: string };
  capabilities?: { video_modes?: VideoMode[]; [k: string]: unknown };
  raw: Record<string, unknown>;
}

export interface StreamValue {
  key: string;
  topic: string;
  message?: string;
  value: unknown;
  ts: Ts;
  count: number;
  rate_hz: number;
}

export type Danger = 'read' | 'control' | 'destructive';

export interface Field {
  tag: number;
  name: string;
  type: string;
  message?: string | null;
  enum?: string | null;
  repeated?: boolean;
  max_len?: number | null;
}

export interface CommandInfo {
  path: string;
  req_topic: string;
  rsp_topic?: string;
  timeout_ms?: number;
  danger: Danger;
  req_message?: string;
  rsp_message?: string;
  fields?: Field[];
  rsp_fields?: Field[];
  /** false when the gateway has no request/response schema (send by tag number or raw hex). */
  schema?: boolean;
  notes?: string | null;
}

export interface CommandCall {
  data?: Record<string, unknown>;
  raw_hex?: string;
  timeout_ms?: number;
  confirm?: string;
}

export interface CommandResult {
  ok: boolean;
  path: string;
  seq: number;
  latency_ms?: number;
  response?: Record<string, unknown>;
  response_raw_hex?: string;
  error?: string;
  /** Sent without a reply: one-way commands, and ones Beni never acknowledges (gateway NO_ACK). */
  oneway?: boolean;
  unconfirmed?: boolean;
  note?: string;
}

export type EventLevel = 'debug' | 'info' | 'warn' | 'error';

export interface GatewayEvent {
  ts: Ts;
  level: EventLevel;
  source: string;
  message: string;
  data?: unknown;
}

export interface WireMessage {
  ts: Ts;
  dir: 'tx' | 'rx';
  topic: string;
  kind: 'ctl' | 'sealed' | 'plain';
  seq?: number;
  message?: string;
  decoded?: unknown;
  raw_hex: string;
  size: number;
}

export interface Health {
  ok: boolean;
  version: string;
  mode: 'live' | 'sim' | string;
  uptime_s: number;
}

/** A message definition in the registry: either a bare field list or an object with `fields`. */
export type SchemaMessage = Field[] | { fields: Field[]; [k: string]: unknown };

export interface Schema {
  messages: Record<string, SchemaMessage>;
  enums: Record<string, Record<string, number>>;
  commands?: unknown;
  streams?: unknown;
  [k: string]: unknown;
}

export type GatewayConfig = { beni_host?: string; beni_port?: number; [k: string]: unknown };

// ---- WebSocket ---------------------------------------------------------------------------------

export type Channel = 'link' | 'state' | 'events' | 'messages' | 'drive' | 'senses';

/** Drive controller (gateway beni/drive.py): off -> locked (folded, idle frames) -> armed (standing,
 *  islock=0) -> paused (e-stop, ispause=1). */
export interface PlaceInfo {
  name: string;
  x: number;
  y: number;
  distance: number;
  /** deg, + = to the right of where Beni faces now */
  bearing: number;
  /** 'place' = a spot the person named; 'seen' = something Beni recognised while scanning (gateway beni/scan.py) */
  kind?: 'place' | 'seen';
}
/** Dead reckoning from wheel speed + heading (gateway beni/odometry.py). Metres; y = ahead at heading 0. */
export interface OdometryStatus {
  x: number;
  y: number;
  heading: number | null;
  distance: number;
  places: PlaceInfo[];
  trail: [number, number][];
  notice: string | null;
  /** Beni's own pose from its black-box log (gateway beni/bbpose.py) correcting the dead reckoning. */
  tracking?: { source: 'camera' | 'wheels' | null; age_s: number | null; error: string | null; corrected_m: number } | null;
  /** Obstacles on the map (gateway beni/nav.py), 10 cm cells: walls and furniture Beni's depth camera saw,
   * and spots where it braked or bumped. */
  /** null when obstacles_unchanged (the app asked with since_rev and already has them). */
  obstacles?: [number, number, ObstacleSource][] | null;
  obstacles_unchanged?: boolean;
  obstacles_rev?: number;
  /** The drive Beni is doing by itself (places go / map walls), and whether it can see obstacles now. */
  nav?: NavStatus | null;
  /** Beni's real size, from the Open-Beni model (gateway beni/geometry.py), so the map can draw it to scale. */
  robot?: RobotFootprint;
}
/** Metres, Beni's frame: +front ahead, +half_width to each side. */
export interface RobotFootprint {
  radius: number;
  front: number;
  back: number;
  half_width: number;
  wheel_radius: number;
  wheel_track: number;
}
export type ObstacleSource = 'seen' | 'brake' | 'bump';
export interface NavStatus {
  active: boolean;
  kind?: 'go' | 'walls' | 'explore';
  label?: string;
  goal?: [number, number];
  /** The planned waypoints, the goal last. */
  route?: [number, number][];
  phase?: 'starting' | 'planning' | 'driving' | 'looking' | 'mapping' | 'scanning' | 'done';
  text?: string;
  /** explore: how many new areas it has driven to so far. */
  areas?: number;
  blocks?: number;
  result?: string | null;
  started?: number;
  ended?: number;
  ts?: number;
  /** Why Beni can't see obstacles right now (too dark), or null. */
  dark: string | null;
  /** Beni's distance ahead (m) from its depth camera, if it is reporting one. */
  ahead_m: number | null;
  /** The brain looks round and picks a way when Beni is blocked. */
  look: boolean;
}
export interface DriveStatus {
  state: 'off' | 'locked' | 'armed' | 'paused';
  reason: string;
  owner: string | null;
  gear: number;
  /** Stand height: heartbeat raw 4..31 (16 = 0.111 m) and metres. */
  height?: number;
  height_m?: number;
  robot_state: number | null;
  /** Body heading, deg, + = turned right; arbitrary zero, unwrapped (gateway drive.heading). */
  heading?: number | null;
  /** Head direction relative to the body, deg, + = right (gateway drive.head_angle). */
  head_deg?: number | null;
  /** Beni's speaker muted (manual toggle, or auto while driving/nudging to hush the HMS error beep). */
  muted?: boolean;
  /** Beni's obstacle avoidance (scheduler obstacleAvoidanceFlags): requested, actually on, braking now.
   * `want` is the gateway's drive intent — false = nudge mode (driving with avoidance off). */
  avoidance?: { flags: number | null; known: boolean; requested: boolean; on: boolean; braking: boolean; want?: boolean };
  /** The camera's light level (curLux): avoidance switches off below 10 lux and returns at 15. */
  lux?: number | null;
  /** The last bump (wheel speed collapsing while driving, or Beni's collision detector). */
  bump?: { age_ms: number; speed_cms: number | null; source: string } | null;
  stunt: string | null;
  cap: number;
  max_cap: number;
  mapping_confirmed: boolean;
  axes: string[];
  input: Record<string, number>;
  input_age_ms: number | null;
  deadman_ms: number;
  autofold_ms: number;
  robot: { isLocked?: number; isPaused?: number };
  /** Follow / Watch (gateway follow.brief()): the drive stick ends Follow, STOP and Sit end both. */
  follow?: { kind: 'follow' | 'watch' | null; target: number | null; omni?: boolean; notice: { text: string; age_ms: number } | null };
  odometry?: OdometryStatus;
  input_stats?: { inputs: number; max_gap_ms: number; gaps_over_deadman: number; deadman_ticks: number };
  frames: number;
  frame_hex: string | null;
  frame: Record<string, number> | null;
}

export type ClientFrame =
  | { type: 'subscribe'; channels: Channel[] }
  | { type: 'unsubscribe'; channels: Channel[] }
  | { type: 'cmd'; id: string; path: string; data?: Record<string, unknown>; raw_hex?: string; timeout_ms?: number; confirm?: string }
  | { type: 'drive'; engage?: boolean; client?: string; axes?: Record<string, number> }
  | { type: 'game_input'; acc: number[]; gyro: number[]; att: number[]; period_us: number };

export type ServerFrame =
  | { type: 'hello'; version: string; mode: string; link: LinkStatus }
  | { type: 'link'; data: LinkStatus }
  | { type: 'state'; key: string; data: StreamValue }
  | { type: 'event'; data: GatewayEvent }
  | { type: 'message'; data: WireMessage }
  | { type: 'cmd_result'; id: string; data: CommandResult }
  | { type: 'drive'; data: DriveStatus }
  | { type: 'drive_error'; data: { error: string; state: string } }
  | { type: 'sense'; data: SenseEvent }
  | { type: 'ping'; ts: number };

/** A gesture Beni saw or a touch it felt (gateway beni/senses.py). key: g<code> Beni's gestures, t<code>
 *  touches, r<class> custom gestures named in the gesture lab, m<motion> other motions (feed only). */
export interface SenseEvent {
  id: number;
  ts: number;
  key: string;
  kind: 'gesture' | 'touch' | 'custom' | 'motion';
  code: number;
  name: string;
  icon: string;
  beni_does?: string | null;
  /** Where it was read: motion (Beni's reflex), gesture (the gesture topic), vote (ours), test. */
  sources: string[];
  sim: boolean;
  action: SenseActionId;
  claimed?: boolean;
  did?: string | null;
  tracking_id?: number;
  confidence?: number;
  far?: boolean;
  distance_m?: number;
}
export type SenseActionId = 'none' | 'brain' | 'sound' | 'eyes' | 'stop' | 'follow' | 'dance';
export interface SenseBinding {
  action: SenseActionId;
  arg: string | null;
}
export interface SenseItem {
  key: string;
  kind: 'gesture' | 'touch' | 'custom';
  code: number;
  name: string;
  default_name?: string;
  icon: string;
  beni_does: string | null;
  named?: boolean;
  /** What Beni's own config says this classifier class is, if anything. */
  hint?: string | null;
  binding: SenseBinding;
  stats?: { frames: number; last_ms: number; best: number } | null;
}
export interface SenseCapture {
  name: string;
  state: 'recording' | 'done' | 'known' | 'failed';
  seconds: number;
  left_s: number;
  frames: number;
  counts: Record<string, number>;
  result: { raw?: number; frames?: number; of?: number; is?: string; top?: [number, number][] } | null;
}
export interface SensesStatus {
  reading: boolean;
  error: string | null;
  settings: { react: boolean; notes: boolean; custom: boolean };
  events: SenseEvent[];
  live: { raw: number; name: string; conf: number; tracking_id: number | null; age_s: number; event: string | null } | null;
  gestures: SenseItem[];
  touches: SenseItem[];
  custom: SenseItem[];
  raw_stats: Record<string, { frames: number; last_ms: number; best: number }>;
  labels: Record<string, string>;
  actions: Record<SenseActionId, string>;
  eye_shows: string[];
  suggested_names: string[];
  capture: SenseCapture | null;
  counts: Record<string, number>;
  unparsed: Record<string, { len: number; ts: number }>;
  layouts: Record<string, string[]>;
}

/** Beni's own personality (gateway beni/ego.py, parameter 5). */
export interface EgoStatus {
  enabled: boolean | null;
  on_beni: boolean | null;
  active: boolean | null;
  paused_for: string[];
  error: string | null;
  stay_standing_s: number;
  standing: boolean;
}

/** Camera settings as the gateway reads them (beni/camera.py, status/camera/status). */
export interface CameraSummary {
  profile_id: number | null;
  recording: boolean;
  zoom: number;
  eis_level: number | null;
  size: [number | null, number | null];
  fps: number | null;
  lux: number | null;
}

/** Firmware (gateway beni/firmware.py): parts, the package library, installs through Beni's own update service. */
export type FirmwareGroup = 'core' | 'motors' | 'accessories';
export interface FirmwarePart {
  part: string;
  name: string;
  group: FirmwareGroup;
  running: string | null;
  /** From the part itself (get_module_version): hardware revision, bootloader version, mass-production build. */
  hardware?: string | null;
  loader?: string | null;
  mass_product?: boolean;
}
export type FirmwareAction = 'update' | 'up to date' | 'not fitted' | 'not in package' | 'reflash (older)';
export interface FirmwarePlanRow extends FirmwarePart {
  package: string | null;
  action: FirmwareAction;
}
export interface FirmwarePackage {
  file: string;
  size: number;
  version?: string;
  board?: string | null;
  batch?: string | null;
  package_id?: string;
  created_at?: string;
  parts?: Record<string, string>;
  sha256?: string | null;
  hashing?: boolean;
  matches_board?: boolean | null;
  added?: number;
  error?: string;
  details?: FirmwarePackageDetails;
}
/** What a package says about itself (there is no changelog). */
export interface FirmwarePackageDetails {
  strategy?: { max_concurrent?: number; global_timeout?: number };
  entries: { part: string; version: string; built: string; mode: string; plain: boolean; signed: boolean; type?: string; size: number; sha256?: string | null; required?: boolean }[];
  main_board?: { system?: string; partitions: { name: string; slots?: string; anti_rollback: boolean; medium?: string }[] };
  camera_board?: { board?: string; build?: string; built?: string | null; commit?: string | null; sdk_commit?: string; layout?: string; security?: string; root?: string };
}
export interface FirmwareHistoryEntry {
  ts: number;
  version: string;
  package: string;
  result: string;
  changed: Record<string, [string | null, string]>;
  started?: number;
}
export type FirmwarePhase = 'hashing' | 'uploading' | 'verifying' | 'ready' | 'installing' | 'rebooting' | 'confirming' | 'done' | 'failed' | 'cancelled';
export interface FirmwareJob {
  id: string;
  package: string;
  version: string;
  size: number;
  phase: FirmwarePhase;
  sent?: number;
  total?: number;
  rate?: number;
  started?: number;
  updated?: number;
  install_started?: number;
  error?: string;
  beni_state?: string;
  sha256?: string;
  log: { ts: number; text: string }[];
  changed?: Record<string, [string | null, string]>;
  result?: string;
}
export interface FirmwareCheck {
  id: string;
  ok: boolean;
  text: string;
}
export interface FirmwareStatus {
  device: { firmware?: string | null; hardware?: string | null; sn?: string | null };
  versions: Record<string, string | null>;
  versions_ts: number;
  versions_error: string | null;
  parts: FirmwarePart[];
  packages: FirmwarePackage[];
  plans: Record<string, FirmwarePlanRow[]>;
  job: FirmwareJob | null;
  selected: string | null;
  preflight: FirmwareCheck[];
  service: {
    checked: number;
    healthy?: boolean;
    active?: boolean;
    error?: string;
    last?: { upgradeId?: string; version?: string; state?: string; errorCode?: string | null; completedAt?: number; rebootAttempts?: number; size?: number } | null;
  };
  progress: Record<string, unknown> | null;
  min_battery: number;
  history?: FirmwareHistoryEntry[];
}
