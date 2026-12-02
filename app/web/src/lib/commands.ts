// The command paths and request bodies the friendly screens use.
//
// Paths and field names come from the gateway catalogue (GET /api/commands, generated from the app's
// protobuf registry). Field *values* come from the app's own code (docs/command_semantics.md) —
// static analysis, not all confirmed on the robot yet; every builder resolves names through the schema fields
// (`fieldNamed`, case/underscore-insensitive) so camelCase or snake_case both work. Commands whose
// request schema is not extracted yet are shown disabled with a link to the Lab console.
// Value tables live here, in one place.
import type { Field, VideoMode } from '../api/types';
import { textToHex } from './hex';
import { fieldNamed } from './schema';

export const CMD = {
  // camera
  record: 'camera/record',
  preRecordGet: 'camera/pre_record_get',
  preRecordSet: 'camera/pre_record_set',
  captureControlsSet: 'camera/capture_controls_set',
  configSwitch: 'camera/config_switch',
  unified: 'camera/unified',
  shotCatalog: 'camera/relative_trajectory_replay_catalog_query',
  shotQuery: 'camera/relative_trajectory_replay_query',
  shotUploadStart: 'camera/relative_trajectory_replay_upload_and_start',
  shotReplay: 'camera/relative_trajectory_replay',
  hardwareSnapshot: 'capability/hardware_snapshot',
  softwareSnapshot: 'capability/software_snapshot',
  vtSetMode: 'vt/set_mode',
  vtResetConn: 'vt/reset_conn',
  // tracking
  trackingCtrl: 'tracking/ctrl',
  trackingAlgo: 'tracking/algo_switch',
  trackingModel: 'tracking/model_switch',
  trackingParamQuery: 'tracking/param_query',
  trackingParamUpdate: 'tracking/param_update',
  // parameters / common
  paramQuery: 'parameter/query',
  paramUpdate: 'parameter/update',
  getParameter: 'common/get_parameter',
  setParameter: 'common/set_parameter',
  ping: 'common/ping',
  getVersion: 'common/get_version',
  getModuleVersion: 'common/get_module_version',
  getCryptoInfo: 'common/get_crypto_info',
  getPartitionSize: 'common/get_partition_size',
  robotSn: 'robot/sn',
  coreBoardSn: 'security/core_board_sn',
  activationState: 'security/device_activation_state',
  localTlsIdentity: 'security/local_tls_identity',
  timeCorrection: 'time/correction',
  // games & modes
  gameControl: 'game/control',
  gameMenuGet: 'game/menu_get',
  gameMenuSet: 'game/menu_set',
  gamePlayerInput: 'game/player_input',
  chaseParams: 'data/robot/chase_game_params',
  snapback: 'snapback/capture_control',
  mission: 'mission/request',
  realRl: 'real_rl/control_request',
  // audio / mics
  audioOp: 'audio/op',
  playFile: 'audio/play_file',
  speakerPlay: 'speaker/play',
  micScan: 'mic/scan',
  micForget: 'mic/forget',
  micSource: 'mic/source_select',
  // accessories / remote
  accessoryList: 'common/accessory_list',
  accessoryControl: 'common/accessory_control',
  accessoryDeactivate: 'common/accessory_deactivate',
  vibrationGet: 'rc/vibration_get',
  vibrationSet: 'rc/vibration_set',
  functionKeyMode: 'rc/function_key_mode',
  joystickCalib: 'rc/joystick_calib',
  // network
  wifiScan: 'nm/wifi_scan',
  wifiConnect: 'nm/wifi_connect',
  wifiProvisionResult: 'nm/wifi_provision_result',
  // storage / ota / system
  storageOp: 'storage/op',
  otaControl: 'ota/upgrade_control',
  factoryReset: 'system/factory_reset',
  deactivate: 'security/device_deactivate',
  pnlQuery: 'pnl/mode_query',
  pnlCtrl: 'pnl/mode_ctrl',
} as const;

/** Read-only commands shown on the device-info page. */
export const DEVICE_READS = [
  CMD.getVersion,
  CMD.getModuleVersion,
  CMD.getCryptoInfo,
  CMD.getPartitionSize,
  CMD.robotSn,
  CMD.coreBoardSn,
  CMD.activationState,
  CMD.localTlsIdentity,
  CMD.hardwareSnapshot,
  CMD.softwareSnapshot,
] as const;

type F = Field[] | undefined;

/** A small client request id (uint32-safe). */
export const requestId = () => Math.floor(Date.now() / 1000) % 0x7fffffff;

/** camera/record requestId: the app sends native-time << 4 | counter and Beni echoes it. ms·16 + counter
 *  keeps it a safe JS integer (Beni only echoes it). docs/command_semantics.md */
let recordCounter = 0;
export const recordRequestId = () => Date.now() * 16 + (recordCounter++ & 0xf);

export const build = {
  /** CameraRecordReqData{action, requestId}: action 1 = start, 2 = stop [C, app 0x12a22a4/0x12a32e4];
   *  the reply echoes both and reports state 2 = recording / 0 = idle. */
  record: (f: F, start: boolean) => ({
    [fieldNamed(f, 'action', 'op', 'cmd')]: start ? 1 : 2,
    [fieldNamed(f, 'requestId', 'request_id')]: recordRequestId(),
  }),
  /** CameraPreRecordSetReqData{enabled, durationS}. */
  preRecord: (f: F, enabled: boolean, seconds: number) => ({
    [fieldNamed(f, 'enabled', 'enable')]: enabled ? 1 : 0,
    [fieldNamed(f, 'durationS', 'duration_s', 'duration')]: seconds,
  }),
  /** CameraConfigSwitchCmd{profileId} (firmware descriptor; the record profile id from capability/hardware_snapshot). */
  videoMode: (f: F, mode: VideoMode, _aspect?: string) => ({ [fieldNamed(f, 'profileId', 'profile_id')]: mode.id }),
  /** TrackingCtrlCmd{selectedId, startTracking, selectedPosX, selectedPosY, requestMode, ...}. */
  tracking: (f: F, enabled: boolean, target?: { id: number; x: number; y: number }) => {
    // startTracking 1 = start / 0 = cancel; selectedId 0..255; pos = normalised tap point; requestMode 0 [C]
    const out: Record<string, unknown> = {
      [fieldNamed(f, 'startTracking', 'start_tracking', 'enable')]: enabled ? 1 : 0,
      [fieldNamed(f, 'requestMode', 'request_mode')]: 0,
    };
    if (target) {
      out[fieldNamed(f, 'selectedId', 'selected_id')] = target.id;
      out[fieldNamed(f, 'selectedPosX', 'selected_pos_x')] = target.x;
      out[fieldNamed(f, 'selectedPosY', 'selected_pos_y')] = target.y;
    }
    return out;
  },
  /** tracking/algo_switch {modelVersion} → rsp {currentModelVersion}. */
  trackingAlgo: (f: F, version: number) => ({ [fieldNamed(f, 'modelVersion', 'model_version', 'algoId')]: version }),
  /** TrackingModelSwitchCmd{targetType 0 person / 1 dog, reserved0..2} (firmware descriptor). Beni's tracker
   *  ignores it on purpose ("disabled by design S53"): to follow a dog, select the dog on the video instead. */
  trackingModel: (f: F, id: number) => ({ [fieldNamed(f, 'targetType', 'target_type')]: id }),
  /** speaker/play {soundEffectId}. */
  speaker: (f: F, id: number) => ({ [fieldNamed(f, 'soundEffectId', 'sound_effect_id')]: id }),
  /** CameraRelativeTrajectoryReplayCmdData{version, action, trajectoryIdLen, trajectoryId, clientRequestId}. */
  shot: (f: F, trajectoryIdHex: string, action = 1) => ({
    [fieldNamed(f, 'version')]: 1,
    [fieldNamed(f, 'action')]: action,
    [fieldNamed(f, 'trajectoryIdLen', 'trajectory_id_len')]: trajectoryIdHex.length / 2,
    [fieldNamed(f, 'trajectoryId', 'trajectory_id')]: trajectoryIdHex,
    [fieldNamed(f, 'clientRequestId', 'client_request_id')]: requestId(),
  }),
  shotCatalog: (f: F) => ({ [fieldNamed(f, 'version')]: 1, [fieldNamed(f, 'clientRequestId')]: requestId() }),
  /** GameControlReqData{gameType, action, version, flags, sessionId, ...}: types/actions from the app [C];
   *  version/flags/paramHash meanings still open. */
  gameControl: (f: F, gameType: number, action: number) => ({
    [fieldNamed(f, 'version')]: 1,
    [fieldNamed(f, 'gameType', 'game_type', 'gameId')]: gameType,
    [fieldNamed(f, 'action')]: action,
  }),
  /** TimeCorrectionReqData{timestamp, offset}: phone epoch ms + one-way latency ms (= average RTT / 2) [C]. */
  timeSync: (f: F, rttMs = 0) => ({
    [fieldNamed(f, 'timestamp', 'timestampMs')]: Date.now(),
    [fieldNamed(f, 'offset', 'tzOffset')]: Math.max(0, Math.round(rttMs / 2)),
  }),
  ping: (f: F) => ({ [fieldNamed(f, 'pingData', 'ping_data')]: textToHex('beni-local') }),
  /** NmWifiConnectReqData — explicit length fields next to each byte field, real lengths (no padding). */
  wifiConnect: (f: F, ssid: string, psk: string, security: number) => {
    const ssidHex = textToHex(ssid);
    const pskHex = textToHex(psk);
    return {
      [fieldNamed(f, 'ssidLen', 'ssid_len')]: ssidHex.length / 2,
      [fieldNamed(f, 'ssid')]: ssidHex,
      [fieldNamed(f, 'pskLen', 'psk_len')]: pskHex.length / 2,
      [fieldNamed(f, 'psk')]: pskHex,
      [fieldNamed(f, 'security')]: security,
    };
  },
  wifiScan: (f: F) => ({ [fieldNamed(f, 'forceScan', 'force_scan')]: 1, [fieldNamed(f, 'maxCount', 'max_count')]: 30 }),
  micScan: (f: F, start: boolean, seconds = 0) => ({   // action 1 start / 0 stop; the app sends durationS 0 [C]
    [fieldNamed(f, 'action')]: start ? 1 : 0,
    [fieldNamed(f, 'durationS', 'duration_s')]: seconds,
  }),
  micSource: (f: F, kind: number, macHex = '') => ({ [fieldNamed(f, 'kind')]: kind, [fieldNamed(f, 'mac')]: macHex }),
  micForget: (f: F, macHex: string) => ({ [fieldNamed(f, 'macs', 'mac')]: macHex }),
  receiver: (f: F, receiverType: number, receiverIndex: number, extra: Record<string, unknown> = {}) => {
    const out: Record<string, unknown> = {
      [fieldNamed(f, 'receiverType', 'receiver_type')]: receiverType,
      [fieldNamed(f, 'receiverIndex', 'receiver_index')]: receiverIndex,
    };
    for (const [k, v] of Object.entries(extra)) out[fieldNamed(f, k)] = v;
    return out;
  },
};

/** Tracking presets used when the registry has no enum for them yet. */
/** tracking/algo_switch modelVersion: 0 human model, 1 dog model [I, app labels 人模型/狗模型]. */
export const TRACKING_ALGOS = [
  { id: 0, label: 'Human' },
  { id: 1, label: 'Dog' },
];
/** tracking/model_switch targetType (firmware descriptor): 0 person, 1 dog. */
export const TRACKING_MODELS = [
  { id: 0, label: 'Person' },
  { id: 1, label: 'Dog' },
];
/** game/control gameType values from the app (docs/command_semantics.md) [C]. */
export const GAMES = [
  { id: 16, label: 'Treasure hunt', icon: 'eye', desc: 'Find the hidden treasure with Beni.' },
  { id: 17, label: 'Motion sense', icon: 'music', desc: 'Beni reacts to your movements (phone or Motion Tracker).' },
  { id: 18, label: 'Tug of war', icon: 'rope', desc: 'Pull against Beni; live forces below.' },
  { id: 19, label: 'AR racing', icon: 'run', desc: 'Race Beni around an AR track.' },
  { id: 20, label: 'Camera battle', icon: 'eye', desc: 'Camera duel game.' },
  { id: 21, label: 'Hold ground', icon: 'rope', desc: 'Balance/hold-your-ground game.' },
] as const;
/** GameControlReqData.action values from the app [C] (also: 5 reset, 6 restart, 9 join, 11 leave). */
export const GAME_ACTIONS = { start: 1, stop: 2, pause: 3, resume: 4, reset: 5, restart: 6 } as const;

/** storage/op operationType [C]: 0/1 choose the recording target; 2/3 FORMAT (erase everything). */
export const STORAGE_OPS = [
  { id: 0, label: 'Record to internal storage', destructive: false },
  { id: 1, label: 'Record to SD card', destructive: false },
  { id: 2, label: 'Format internal storage', destructive: true },
  { id: 3, label: 'Format SD card', destructive: true },
] as const;
/** audio/op operationType [C]: 0 start intercom, 1 stop. */
export const AUDIO_OPS = { startIntercom: 0, stopIntercom: 1 } as const;

/** Confirmed enum (scripts/beni/beni_ap_session.py SECURITY). Live: WPA3 → supplicantFail; use WPA2. */
export const WIFI_SECURITY = [
  { id: 3, label: 'WPA2' },
  { id: 5, label: 'WPA2/WPA3' },
  { id: 4, label: 'WPA3' },
  { id: 2, label: 'WPA' },
  { id: 1, label: 'WEP' },
  { id: 0, label: 'Open' },
];
