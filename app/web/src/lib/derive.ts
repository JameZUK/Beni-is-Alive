// Turns decoded stream values into UI facts (battery %, storage, recording, tracking, targets).
//
// The stream schemas are still being extracted from the app (plan §6), so field names are not
// final. Every extractor here searches the decoded value for plausible field names, in priority
// order, and the UI always offers the raw value next to the derived one. When the registry is
// complete, tighten these patterns in this one file.
import type { LinkStatus } from '../api/types';

type Obj = Record<string, unknown>;
export const isObj = (v: unknown): v is Obj => !!v && typeof v === 'object' && !Array.isArray(v);

export const STREAM = {
  battery: 'status/pmu/osd_status',
  storage: 'status/storage/status',
  camera: 'status/camera/status',
  captureControls: 'status/camera/capture_controls',
  robot: 'status/robot/status',
  tracking: 'status/tracking/status',
  targets: 'data/tracking/target_data',
  perf: 'data/vt/perf_data',
  media: 'status/media/catalog_changed',
  hmsActive: 'status/hms/active_snapshot',
  hmsEvent: 'status/hms/event_broadcast',
  ota: 'status/ota/upgrade_progress',
  audio: 'status/audio/status',
  mic: 'status/mic/status',
  micSaved: 'status/mic/saved_list',
  micScan: 'status/mic/scan_result',
  voiceLanguage: 'status/capability/voice_language',
  game: 'status/game/status',
  tug: 'status/game/tug_status',
  gameAnalytics: 'status/game/analytics_context',
  scheduler: 'status/scheduler/status',
  snapback: 'status/snapback/ready',
  realRl: 'status/real_rl/status',
  rcFsm: 'status/rc/fsm_state',
  rcJoystick: 'status/rc/joystick_raw',
  rcCalib: 'status/rc/joystick_calib_progress',
  uwb: 'status/uwb/rc_status_list',
  accessoryReport: 'status/common/accessory_activation_report',
  trajectoryStatus: 'status/camera/relative_trajectory_replay_status',
  trajectoryCatalog: 'status/camera/relative_trajectory_replay_catalog',
} as const;

interface Hit {
  key: string;
  value: unknown;
}

/** First key (depth-first, up to maxDepth) matching each pattern in priority order. */
export function findKey(v: unknown, patterns: RegExp[], maxDepth = 4): Hit | undefined {
  for (const re of patterns) {
    const hit = dfs(v, re, maxDepth);
    if (hit) return hit;
  }
  return undefined;
}

function dfs(v: unknown, re: RegExp, depth: number): Hit | undefined {
  if (!isObj(v) || depth < 0) return undefined;
  for (const [k, val] of Object.entries(v)) if (re.test(k)) return { key: k, value: val };
  for (const val of Object.values(v)) {
    if (isObj(val)) {
      const hit = dfs(val, re, depth - 1);
      if (hit) return hit;
    }
  }
  return undefined;
}

export function toNumber(v: unknown): number | undefined {
  if (typeof v === 'number' && Number.isFinite(v)) return v;
  if (typeof v === 'string' && v.trim() !== '' && Number.isFinite(Number(v))) return Number(v);
  return undefined;
}

export function toBool(v: unknown): boolean | undefined {
  if (typeof v === 'boolean') return v;
  if (v === 0 || v === 1) return v === 1;
  if (typeof v === 'string') {
    const s = v.toLowerCase();
    if (['true', 'on', 'yes', 'enabled', 'active', 'recording', 'running'].includes(s)) return true;
    if (['false', 'off', 'no', 'disabled', 'inactive', 'idle', 'stopped'].includes(s)) return false;
  }
  return undefined;
}

export function findNumber(v: unknown, patterns: RegExp[]): number | undefined {
  for (const re of patterns) {
    const n = toNumber(dfs(v, re, 4)?.value);
    if (n !== undefined) return n;
  }
  return undefined;
}

export function findBool(v: unknown, patterns: RegExp[]): boolean | undefined {
  for (const re of patterns) {
    const b = toBool(dfs(v, re, 4)?.value);
    if (b !== undefined) return b;
  }
  return undefined;
}

export function findString(v: unknown, patterns: RegExp[]): string | undefined {
  for (const re of patterns) {
    const val = dfs(v, re, 4)?.value;
    if (typeof val === 'string' && val) return val;
    if (typeof val === 'number') return String(val);
  }
  return undefined;
}

// ---- battery / power --------------------------------------------------------------------------

export interface Battery {
  percent?: number;
  charging?: boolean;
  voltage?: number;
  temperature?: number;
  source?: string;
}

export function deriveBattery(v: unknown): Battery {
  if (v === undefined || v === null) return {};
  let percent = findNumber(v, [/^battery_?(percent|percentage|level|pct|soc)$/i, /^soc$/i, /percent/i, /^capacity$/i, /^battery$/i, /level/i]);
  if (percent !== undefined && percent > 0 && percent <= 1 && !Number.isInteger(percent)) percent *= 100;
  if (percent !== undefined) percent = Math.max(0, Math.min(100, percent));
  let voltage = findNumber(v, [/volt(age)?_?mv$/i]);
  if (voltage !== undefined) voltage /= 1000;
  else {
    voltage = findNumber(v, [/volt/i]);
    if (voltage !== undefined && voltage > 100) voltage /= 1000;
  }
  return {
    percent,
    charging: findBool(v, [/^is_?charging$/i, /^charging$/i, /charg(e|ing)_?(state|status|on)/i, /usb_?in|plugged|adapter/i]),
    voltage,
    temperature: findNumber(v, [/batt(ery)?_?temp/i, /temp/i]),
    source: findString(v, [/power_?source/i, /^source$/i]),
  };
}

// ---- storage ----------------------------------------------------------------------------------

export interface Storage {
  total?: number;
  free?: number;
  used?: number;
  present?: boolean;
  sd?: boolean;
}

function findBytes(v: unknown, patterns: RegExp[]): number | undefined {
  for (const re of patterns) {
    const hit = dfs(v, re, 4);
    if (hit && /bitrate|speed/i.test(hit.key)) continue;
    const n = toNumber(hit?.value);
    if (hit && n !== undefined) {
      const k = hit.key.toLowerCase();
      if (/_?kb$|kib$|_k$/.test(k)) return n * 1024;
      if (/_?mb$|mib$|_m$/.test(k)) return n * 1024 ** 2;
      if (/_?gb$|gib$|_g$/.test(k)) return n * 1024 ** 3;
      if (/bytes?$/.test(k)) return n;
      return n < 5e6 ? n * 1024 ** 2 : n; // unlabelled: small numbers are MB
    }
  }
  return undefined;
}

export function deriveStorage(v: unknown): Storage {
  if (v === undefined || v === null) return {};
  // Beni's real StorageStatusData reports KiB (live 2026-11-17: internalTotalSpace 33554432 = 32 GiB,
  // a 4 s 4K clip raised internalUsedSpace by ~58 000). sdStatus 1 = ready.
  const r = v as Record<string, unknown>;
  if (typeof v === 'object' && ('internalTotalSpace' in r || 'sdTotalSpace' in r)) {
    const kib = (k: string) => {
      const n = toNumber(r[k]);
      return n === undefined ? undefined : n * 1024;
    };
    const sdT = kib('sdTotalSpace');
    const useSd = sdT !== undefined && sdT > 0;
    const total = useSd ? sdT : kib('internalTotalSpace');
    const used = useSd ? kib('sdUsedSpace') : kib('internalUsedSpace');
    const free = total !== undefined && used !== undefined ? Math.max(0, total - used) : undefined;
    return { total, used, free, present: toNumber(r.sdStatus) === 1, sd: useSd };
  }
  // StorageStatusData: sdUsedSpace/sdTotalSpace + internalUsedSpace/internalTotalSpace (units: MB
  // assumed). Prefer the SD card when it reports a size.
  const sdTotal = findBytes(v, [/^sd_?total(_?space)?/i]);
  const useSd = sdTotal !== undefined && sdTotal > 0;
  let total = useSd ? sdTotal : findBytes(v, [/^total/i, /^internal_?total/i, /capacity/i, /^size/i]);
  let used = useSd ? findBytes(v, [/^sd_?used/i]) : findBytes(v, [/^used/i, /^internal_?used/i]);
  let free = findBytes(v, useSd ? [/^sd_?free/i, /^free/i] : [/^free/i, /avail/i, /remain/i]);
  if (total !== undefined && free !== undefined && used === undefined) used = total - free;
  if (total !== undefined && used !== undefined && free === undefined) free = total - used;
  if (total === undefined && used !== undefined && free !== undefined) total = used + free;
  return { total, free, used, present: findBool(v, [/present|inserted|mounted|card_?(ok|state)/i]), sd: useSd };
}

// ---- camera / recording -----------------------------------------------------------------------

export interface Recording {
  recording?: boolean;
  elapsedS?: number;
  modeId?: number;
  preRecord?: boolean;
  width?: number;
  height?: number;
  fps?: number;
  bitrateKbps?: number;
}

export function deriveRecording(v: unknown): Recording {
  if (v === undefined || v === null) return {};
  let elapsed: number | undefined;
  const hit = findKey(v, [/^rec(ord(ing)?)?_?(seconds|secs|duration|elapsed|time)(_?m?s)?$/i, /^elapsed(_?m?s)?$/i]);
  const n = toNumber(hit?.value);
  if (hit && n !== undefined) elapsed = /ms$/i.test(hit.key) ? n / 1000 : n;
  let recording = findBool(v, [/^is_?recording$/i, /^recording$/i, /^rec$/i]);
  if (recording === undefined) {
    // CameraStatusData.recState: 0 = idle, anything else treated as recording.
    const st = findNumber(v, [/^rec(ord)?_?state$/i, /^record(ing)?_?status$/i]);
    if (st !== undefined) recording = st !== 0;
  }
  return {
    recording,
    elapsedS: elapsed,
    modeId: findNumber(v, [/video_?mode(_?id)?$/i, /^mode_?id$/i]),
    preRecord: findBool(v, [/pre_?record/i]),
    width: findNumber(v, [/^cur_?rec_?width$/i, /^rec_?width$/i]),
    height: findNumber(v, [/^cur_?rec_?height$/i, /^rec_?height$/i]),
    fps: findNumber(v, [/^rec_?frame_?rate$/i, /^fps$/i]),
    bitrateKbps: findNumber(v, [/^cur_?rec_?bitrate$/i]),
  };
}

// ---- tracking ---------------------------------------------------------------------------------

export interface Tracking {
  enabled?: boolean;
  mode?: string;
  algo?: string;
  model?: string;
  locked?: boolean;
  targetCount?: number;
  targetId?: number;
  distance?: number;
  speed?: number;
}

export function deriveTracking(v: unknown): Tracking {
  if (v === undefined || v === null) return {};
  let enabled = findBool(v, [/^(is_?)?enabled?$/i, /tracking_?(on|enabled|state|active)$/i, /^active$/i]);
  if (enabled === undefined) {
    // TrackingStatusData.status: 0 = idle (assumed), non-zero = tracking.
    const st = findNumber(v, [/^status$/i, /^state$/i]);
    if (st !== undefined) enabled = st !== 0;
  }
  return {
    enabled,
    mode: findString(v, [/^mode(_?name)?$/i, /track(ing)?_?mode/i, /^target_?type$/i]),
    algo: findString(v, [/^algo(rithm)?(_?(id|name))?$/i]),
    model: findString(v, [/^model(_?(id|name))?$/i]),
    locked: findBool(v, [/lock/i]),
    targetCount: findNumber(v, [/target_?count|num_?targets|targets_?num/i]),
    targetId: findNumber(v, [/^tracking_?id$/i, /^target_?id$/i]),
    distance: findNumber(v, [/^horizontal_?dis/i, /distance/i]),
    speed: findNumber(v, [/^horizontal_?speed/i, /speed/i]),
  };
}

export interface Box {
  id: string;
  label?: string;
  score?: number;
  /** Normalised 0..1, top-left origin. */
  x: number;
  y: number;
  w: number;
  h: number;
  primary?: boolean;
}

export interface TargetFrame {
  width?: number;
  height?: number;
  boxes: Box[];
}

function boxFrom(o: Obj, idx: number): Omit<Box, 'x' | 'y' | 'w' | 'h'> & { x?: number; y?: number; w?: number; h?: number } {
  const num = (res: RegExp[]) => {
    for (const re of res) for (const [k, val] of Object.entries(o)) if (re.test(k) && toNumber(val) !== undefined) return toNumber(val);
    return undefined;
  };
  let x = num([/^x$/i, /^left$/i, /^x_?min$/i, /^x1$/i]);
  let y = num([/^y$/i, /^top$/i, /^y_?min$/i, /^y1$/i]);
  let w = num([/^w$/i, /^width$/i]);
  let h = num([/^h$/i, /^height$/i]);
  const x2 = num([/^x_?max$/i, /^x2$/i, /^right$/i]);
  const y2 = num([/^y_?max$/i, /^y2$/i, /^bottom$/i]);
  const cx = num([/^cx$/i, /^center_?x$/i, /^center_?pos_?x$/i]);
  const cy = num([/^cy$/i, /^center_?y$/i, /^center_?pos_?y$/i]);
  const bbox = Object.entries(o).find(([k, val]) => /^(bbox|box|rect)$/i.test(k) && Array.isArray(val))?.[1] as unknown[] | undefined;
  if (bbox && bbox.length >= 4) [x, y, w, h] = bbox.map((n) => toNumber(n) ?? 0);
  if (w === undefined && x !== undefined && x2 !== undefined) w = x2 - x;
  if (h === undefined && y !== undefined && y2 !== undefined) h = y2 - y;
  if (x === undefined && cx !== undefined && w !== undefined) x = cx - w / 2;
  if (y === undefined && cy !== undefined && h !== undefined) y = cy - h / 2;
  const idv = Object.entries(o).find(([k]) => /^(id|track_?id|target_?id)$/i.test(k))?.[1];
  // Beni's tracker: reservedStateFlags & 0x30 = 0x10 person, 0x20 dog (re_work/media/FOLLOW.md §3)
  const flags = num([/^reserved_?state_?flags$/i]);
  const label =
    flags !== undefined && (flags & 0x30) === 0x20
      ? 'dog'
      : Object.entries(o).find(([k, val]) => /^(label|cls|class|type|name|category)$/i.test(k) && (typeof val === 'string' || typeof val === 'number'))?.[1];
  const score = num([/score|conf/i]);
  const primary = Object.entries(o).find(([k]) => /primary|locked|selected|main|target_?state/i.test(k))?.[1];
  return {
    id: idv !== undefined ? String(idv) : String(idx),
    label: label !== undefined ? String(label) : undefined,
    score,
    primary: toBool(primary),
    x,
    y,
    w,
    h,
  };
}

export function deriveTargets(v: unknown): TargetFrame {
  if (v === undefined || v === null) return { boxes: [] };
  const width = findNumber(v, [/^(frame_?|image_?|img_?)?width$/i, /^frame_?w$/i]);
  const height = findNumber(v, [/^(frame_?|image_?|img_?)?height$/i, /^frame_?h$/i]);
  let list: unknown[] | undefined;
  if (Array.isArray(v)) list = v;
  else if (isObj(v)) {
    const hit = findKey(v, [/^(targets|objects|boxes|detections|persons|items|list|entries)$/i]);
    if (hit && Array.isArray(hit.value)) list = hit.value;
    else if (findNumber(v, [/^x$/i]) !== undefined) list = [v];
  }
  const raw = (list ?? []).filter(isObj).map(boxFrom);
  const complete = raw.filter((b) => b.x !== undefined && b.y !== undefined && b.w !== undefined && b.h !== undefined) as Box[];
  if (complete.length === 0) return { width, height, boxes: [] };
  const maxCoord = Math.max(...complete.map((b) => Math.max(b.x + b.w, b.y + b.h)));
  const pixel = maxCoord > 1.5;
  const W = pixel ? (width ?? 1920) : 1;
  const H = pixel ? (height ?? 1080) : 1;
  const boxes = complete.map((b) => ({ ...b, x: b.x / W, y: b.y / H, w: b.w / W, h: b.h / H }));
  return { width, height, boxes };
}

// ---- link quality -----------------------------------------------------------------------------

export interface LinkQuality {
  level: 0 | 1 | 2 | 3 | 4;
  label: string;
}

export function linkQuality(link: LinkStatus | undefined, wsOpen = true): LinkQuality {
  if (!wsOpen) return { level: 0, label: 'Gateway offline' };
  if (!link) return { level: 0, label: 'Unknown' };
  if (link.state !== 'ready') return { level: 0, label: link.state === 'error' ? 'Link error' : titleState(link.state) };
  const rtt = link.ucp.rtt_ms;
  if (rtt === undefined) return { level: 3, label: 'Connected' };
  if (rtt < 60) return { level: 4, label: 'Excellent' };
  if (rtt < 120) return { level: 3, label: 'Good' };
  if (rtt < 250) return { level: 2, label: 'Fair' };
  return { level: 1, label: 'Poor' };
}

function titleState(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

// ---- misc -------------------------------------------------------------------------------------

/** First array found under a list-like key, or the value itself if it is an array. */
export function findList(v: unknown, patterns: RegExp[] = [/^(entries|list|items|aps|mics|devices|codes|alerts|events|active|slots|effective_slots|descriptors|rcs|catalog)$/i]): unknown[] | undefined {
  if (Array.isArray(v)) return v;
  const hit = findKey(v, patterns);
  return hit && Array.isArray(hit.value) ? hit.value : undefined;
}

/** Collect numeric leaves as dotted paths (for history sparklines). */
export function numericLeaves(v: unknown, prefix = '', out: Record<string, number> = {}, depth = 3): Record<string, number> {
  if (typeof v === 'number' && Number.isFinite(v)) {
    out[prefix || 'value'] = v;
    return out;
  }
  if (typeof v === 'boolean') {
    out[prefix || 'value'] = v ? 1 : 0;
    return out;
  }
  if (depth < 0) return out;
  if (isObj(v)) for (const [k, val] of Object.entries(v)) numericLeaves(val, prefix ? `${prefix}.${k}` : k, out, depth - 1);
  return out;
}

export function resolutionLabel(res: string): string {
  const m = res.match(/(\d{3,5})\s*[x×*]\s*(\d{3,5})/i);
  if (!m) return res;
  const w = Math.max(+m[1], +m[2]);
  if (w >= 3800) return '4K';
  if (w >= 2800) return '3K';
  if (w >= 2500) return '2.7K';
  if (w >= 1900) return '1080p';
  if (w >= 1270) return '720p';
  return res;
}
