// In-browser fake of the Beni gateway: every REST endpoint of docs/api_contract.md plus the
// WebSocket feed, with plausible, changing data. Field names follow the real registry snapshot
// (src/mock/data/*.json, captured from the gateway's GET /api/commands and /api/schema).
// It does not depend on the gateway or its simulator.
import { MockBrain } from './brain';
import { MockSenses } from './senses';
import { MockFirmware } from './firmware';
import type {
  Channel,
  ClientFrame,
  CommandCall,
  CommandInfo,
  CommandResult,
  DeviceInfo,
  Field,
  GatewayEvent,
  LinkState,
  LinkStatus,
  Schema,
  ServerFrame,
  StreamValue,
  WireMessage,
} from '../api/types';
import { textToHex } from '../lib/hex';
import { fieldsOf } from '../lib/schema';
import commandsJson from './data/commands.json';
import schemaJson from './data/schema.json';
import { encodeMessage, encodeWrapped, tagsOf } from './encode';
import { zip } from './zip';

type Obj = Record<string, unknown>;
const COMMANDS = commandsJson as unknown as CommandInfo[];
const SCHEMA = { ...(schemaJson as unknown as Schema), commands: Object.fromEntries((commandsJson as unknown as CommandInfo[]).map((c) => [c.path, c])) } as Schema;
const STREAM_DEFS = (schemaJson as unknown as { streams: { key: string; topic: string; message?: string }[] }).streams;

const rnd = (a: number, b: number) => a + Math.random() * (b - a);
const irnd = (a: number, b: number) => Math.round(rnd(a, b));
const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v));

export interface MockClient {
  channels: Set<Channel>;
  push: (f: ServerFrame) => void;
}

const VIDEO_MODES = [
  { id: 5, resolution: '4K', fps: 60, aspect: ['16:9', '4:3'], orientation: 'landscape', w: 3840, h: 2160 },
  { id: 2, resolution: '4K', fps: 30, aspect: ['16:9', '4:3'], orientation: 'landscape', w: 3840, h: 2160 },
  { id: 45, resolution: '3K', fps: 60, aspect: ['16:9', '4:3'], orientation: 'landscape', w: 2880, h: 1620 },
  { id: 8, resolution: '3K', fps: 30, aspect: ['16:9', '4:3'], orientation: 'landscape', w: 2880, h: 1620 },
  { id: 24, resolution: '3K', fps: 60, aspect: ['9:16', '4:3'], orientation: 'vertical', w: 1620, h: 2880 },
  { id: 21, resolution: '3K', fps: 30, aspect: ['9:16', '4:3'], orientation: 'vertical', w: 1620, h: 2880 },
  { id: 17, resolution: '1080P', fps: 60, aspect: ['16:9', '4:3'], orientation: 'landscape', w: 1920, h: 1080 },
  { id: 14, resolution: '1080P', fps: 30, aspect: ['16:9', '4:3'], orientation: 'landscape', w: 1920, h: 1080 },
];

export class MockBeni {
  readonly started = Date.now();
  clients = new Set<MockClient>();
  gatewayDown = false;
  private seq = 1;
  private timers: ReturnType<typeof setInterval>[] = [];
  private link: LinkStatus;
  private streams: Record<string, StreamValue> = {};
  private avoidWant = true; // nudge-mode toggle (POST /drive/avoidance)
  private muteManual = false; // mute toggle (POST /settings/mute)
  private driveOwner: string | null = null; // who stood Beni up / took over (POST /drive/arm, /drive/takeover)
  private drivePaused = false; // STOP pressed (POST /drive/estop) until Resume or Sit
  private driveGearNow = 1;
  private game: { id: number; t0: number } | null = null; // /games: the running game and when it started
  /** Beni up with no drive session standing it (an AI turn, a game or a reconnect left it up): __beniMock.leftStanding() */
  strayUp = false;
  private rateWin: Record<string, number[]> = {};
  private events: GatewayEvent[] = [];
  private messages: WireMessage[] = [];
  private config: Obj = { mode: 'mock', beni_hosts: ['beni.home.arpa', 'host-192-168-1-50.home.arpa'], beni_port: 9007, bind: '127.0.0.1', port: 8770, pair_file_present: true };

  // simulated device state
  private s = {
    soc: 87,
    charging: false,
    recState: 0,
    recStart: 0,
    modeId: 5,
    preRecord: { enabled: 0, durationS: 10 },
    tracking: 0,
    trackingId: 0,
    followMode: null as null | 'spotlight' | 'tail' | 'parallel',
    odom: {
      x: 1.2,
      y: 1.6,
      heading: 35 as number | null,
      distance: 4.8,
      places: [
        { name: 'start', x: 0, y: 0 },
        { name: 'sofa', x: -0.8, y: 2.4 },
      ] as { name: string; x: number; y: number; kind?: 'place' | 'seen' }[],
      trail: Array.from({ length: 60 }, (_, i) => [Math.sin(i / 9) * 1.2, i * 0.03] as [number, number]),
      obstacles: [
        ...Array.from({ length: 14 }, (_, i) => [-1.4 + i * 0.2, 2.1, 'seen'] as [number, number, 'seen' | 'brake' | 'bump']),
        ...Array.from({ length: 9 }, (_, i) => [1.3, 0.4 + i * 0.2, 'seen'] as [number, number, 'seen' | 'brake' | 'bump']),
        [0.4, 1.0, 'brake'], [-0.6, 1.4, 'bump'],
      ] as [number, number, 'seen' | 'brake' | 'bump'][],
      nav: { active: false } as Obj,
    },
    standing: false,
    modelVersion: 2,
    odo: 0,
    sdUsed: 64200,
    mediaRevision: 41,
    game: { type: 0, state: 0, start: 0, duration: 120000 },
    micScanUntil: 0,
    calibUntil: 0,
    replay: { phase: 0, until: 0, id: '' },
    params: new Map<string, number>(),
    trackParams: new Map<number, number>(),
    capture: { isProMode: false, shutterMode: 1, isoMode: 1, wbMode: 1, evMode: 1, shutterNs: 2488892, iso: 1015, wbKelvin: 4755, evCompensation: 0 },
    vibration: 3,
  };

  constructor() {
    for (const d of STREAM_DEFS) this.streams[d.key] = { key: d.key, topic: d.topic, message: d.message, value: null, ts: 0, count: 0, rate_hz: 0 };
    for (let i = 0; i < 12; i++) this.s.params.set(`0:${i}`, +(i * 0.25 + 0.5).toFixed(3));
    for (let i = 0; i < 8; i++) this.s.params.set(`1:${i}`, i * 10);
    for (let i = 0; i < 10; i++) this.s.trackParams.set(i, +(Math.sin(i) * 2 + 3).toFixed(4));
    this.link = this.makeLink('disconnected');
    this.event('info', 'gateway', 'mock gateway started (in-browser, no real Beni)');
    this.cycleLink();
    this.timers.push(setInterval(() => this.tick(), 100));
    this.timers.push(setInterval(() => this.linkTick(), 1000));
    this.timers.push(setInterval(() => this.senses.tick(), 1000));
  }

  // ---- link ---------------------------------------------------------------------------------

  private makeLink(state: LinkState): LinkStatus {
    return {
      state,
      since: Date.now(),
      target: { host: 'beni.home.arpa', ip: '192.168.1.50', port: 9007 },
      error: null,
      ucp: { rx_dgrams: 0, rx_segs: 0, in_order: 0, held: 0, dup: 0, tx_acks: 0, rexmit: 0, rcv_nxt: 0, peer_una: null, rx_kbps: 0, tx_kbps: 0, video_kbps: 0 },
      zenoh: { zid: 'a1b2c3d4e5f60718', keyexprs: 0, lease_ms: 10000 },
      secure: { seq_tx: 0, seq_rx: 0, rekeys: 0 },
    };
  }

  private setLinkState(state: LinkState, error?: string) {
    this.link = { ...this.link, state, since: Date.now(), error: error ?? null };
    if (state === 'ready') {
      this.link.zenoh = { ...this.link.zenoh, peer_zid: 'aabbccddeeffbeef', keyexprs: 99 };
      this.link.secure = { ...this.link.secure, sid: 'c0ffee' + Math.floor(Math.random() * 0xffff).toString(16), established_at: Date.now() };
    }
    this.event(state === 'error' ? 'error' : 'info', 'link', `state -> ${state}${error ? ` (${error})` : ''}`);
    this.broadcast('link', { type: 'link', data: this.link });
  }

  cycleLink() {
    this.setLinkState('connecting');
    setTimeout(() => this.setLinkState('handshake'), 500);
    setTimeout(() => {
      this.setLinkState('ready');
      this.emitAllOnce();
    }, 1200);
  }

  linkError() {
    this.setLinkState('error', 'no UCP reply from 192.168.1.50:9007 (mock)');
    setTimeout(() => this.cycleLink(), 4000);
  }

  private linkTick() {
    if (this.link.state !== 'ready') {
      return;
    }
    const u = this.link.ucp;
    const video = this.s.recState ? rnd(9500, 11500) : rnd(8800, 10200);
    const segs = irnd(850, 1100);
    this.link.ucp = {
      ...u,
      rx_dgrams: u.rx_dgrams + segs + irnd(0, 30),
      rx_segs: u.rx_segs + segs,
      in_order: u.in_order + segs - irnd(0, 3),
      held: u.held + (Math.random() < 0.1 ? 1 : 0),
      dup: u.dup + (Math.random() < 0.05 ? 1 : 0),
      tx_acks: u.tx_acks + irnd(40, 60),
      rexmit: u.rexmit + (Math.random() < 0.08 ? 1 : 0),
      rcv_nxt: (u.rcv_nxt + segs) % 65536,
      peer_una: (u.rcv_nxt + irnd(0, 20)) % 65536,
      rtt_ms: +rnd(9, 38).toFixed(1),
      rx_kbps: +(video + rnd(30, 80)).toFixed(0),
      tx_kbps: +rnd(10, 18).toFixed(1),
      video_kbps: +video.toFixed(0),
    };
    this.link.secure = { ...this.link.secure, seq_tx: this.link.secure.seq_tx + irnd(1, 3), seq_rx: this.link.secure.seq_rx + irnd(8, 20) };
    this.broadcast('link', { type: 'link', data: this.link });
    if (Math.random() < 0.15) this.wire('tx', 'app/ucp/keepalive', 'ctl', undefined, undefined, '0a0408' + irnd(10, 99));
  }

  // ---- streams ------------------------------------------------------------------------------

  private last: Record<string, number> = {};

  // follow-me + standing, enough for the Drive screen's follow bar (beni/follow.py, beni/drive.py)
  private followStatus() {
    const s = this.s;
    return {
      mode: s.followMode,
      target: s.followMode ? s.trackingId : null,
      tracking: s.tracking ? 'tracking' : 'idle',
      tracking_id: s.tracking ? s.trackingId : null,
      scheduler: { mode: s.tracking ? 2 : 1, sub_mode: s.followMode === 'spotlight' ? 'spotlight' : s.followMode ? 'follow' : 'manual', source: 0 },
      follow_state: null,
    };
  }
  private driveStatus() {
    const st = this.s.standing;
    return { state: st ? (this.drivePaused ? 'paused' : 'armed') : 'off', reason: st ? (this.drivePaused ? 'estop' : 'standing') : 'folded', owner: st ? (this.driveOwner ?? 'mock') : null, gear: this.driveGearNow, robot_state: st || this.strayUp ? 3 : 0, stunt: null, cap: 1, max_cap: 1, mapping_confirmed: true, axes: ['forward', 'turn', 'pan', 'pitch'], input: {}, input_age_ms: null, deadman_ms: 500, autofold_ms: 10000, robot: { isLocked: 0, isPaused: 0 }, frames: 0, frame_hex: null, frame: null, odometry: this.odoStatus(), avoidance: { flags: 9, known: true, requested: true, on: false, braking: false, want: this.avoidWant }, muted: this.muteManual || this.s.standing, lux: 6, bump: this.s.standing ? { age_ms: 4000, speed_cms: 55, source: 'sudden stop at 55 cm/s' } : null, follow: { kind: this.s.followMode === 'spotlight' ? 'watch' : this.s.followMode ? 'follow' : null, target: this.s.followMode ? this.s.trackingId : null, notice: null } };
  }
  private ego = { enabled: false, until: 0 };
  private rset: Obj = { robot_volume_db: 0, intercom_volume_db: 0, noise_reduction: true, voice_language: 'english', wake_word: true, wake_head_turn: true, wake_led: false, name: '' };
  private cam = { profile_id: 5, recording: false, zoom: 1, eis_level: 1, size: [3840, 2160] as [number, number], fps: 60, lux: 30 };
  private odoStatus() {
    const o = this.s.odom;
    const places = o.places.map((p) => {
      const dx = p.x - o.x;
      const dy = p.y - o.y;
      const b = (((Math.atan2(dx, dy) * 180) / Math.PI - (o.heading ?? 0) + 540) % 360) - 180;
      return { ...p, distance: Math.round(Math.hypot(dx, dy) * 100) / 100, bearing: Math.round(b) };
    });
    const nav = { ...o.nav, dark: "it's too dark for Beni to see obstacles (6 lux; its avoidance needs 15)", ahead_m: this.s.standing ? 0.84 : null, look: true };
    return { x: o.x, y: o.y, heading: o.heading, distance: o.distance, places, trail: [...o.trail, [o.x, o.y] as [number, number]], notice: null, tracking: { source: this.s.standing ? ('camera' as const) : null, age_s: 0.6, error: null, corrected_m: 0.4 }, obstacles: o.obstacles, obstacles_rev: o.obstacles.length, nav, robot: { radius: 0.133, front: 0.07, back: 0.102, half_width: 0.086, wheel_radius: 0.038, wheel_track: 0.096 } };
  }
  private placesRoute(p: string, body: Obj) {
    const o = this.s.odom;
    const name = String(body.name ?? '').trim().toLowerCase();
    const place = o.places.find((q) => q.name === name);
    if (p === '/places/scan') {
      const things = [
        { name: 'sofa', dx: -1.2, dy: 1.8 },
        { name: 'tv', dx: 1.5, dy: 2.2 },
        { name: 'door', dx: 2.4, dy: -0.6 },
      ];
      for (const t of things) {
        // as the gateway: a seen thing never takes a named place's name (it becomes "sofa 2")
        const name = o.places.some((q) => q.name === t.name && q.kind !== 'seen') ? `${t.name} 2` : t.name;
        o.places = [...o.places.filter((q) => q.name !== name), { name, x: o.x + t.dx, y: o.y + t.dy, kind: 'seen' as const }];
      }
      return { status: 200, body: { ok: true, result: 'Put 3 things on the map: sofa, tv, door.', places: this.odoStatus() } };
    }
    if (p === '/places/walls') {
      // as Beni's depth camera would: a 4 x 3.5 m room round Beni, with a sofa
      const pts: [number, number, 'seen'][] = [];
      for (let t = -2; t <= 2; t += 0.1) pts.push([o.x + t, o.y + 2.2, 'seen'], [o.x + t, o.y - 1.3, 'seen']);
      for (let t = -1.3; t <= 2.2; t += 0.1) if (t < 0.4 || t > 1.2) pts.push([o.x + 2, o.y + t, 'seen']);
      for (let t = -1.3; t <= 2.2; t += 0.1) pts.push([o.x - 2, o.y + t, 'seen']);
      for (let t = -1.6; t <= -0.4; t += 0.1) pts.push([o.x + t, o.y + 1.3, 'seen'], [o.x + t, o.y + 1.8, 'seen']);
      o.obstacles = pts.map(([x, y, k]) => [Math.round(x * 10) / 10, Math.round(y * 10) / 10, k]);
      o.nav = { active: true, kind: 'walls', label: 'the walls', phase: 'mapping', text: 'Mapping the walls: 3 of 8', route: [], started: Date.now() };
      setTimeout(() => (o.nav = { active: false, phase: 'done', text: 'done', result: `Turned all the way round: ${o.obstacles.length} new obstacle cells.`, ended: Date.now() }), 4000);
      return { status: 200, body: { ok: true, started: true, places: this.odoStatus() } };
    }
    if (p === '/places/explore') {
      if ((body as Obj).anyway !== true) return { status: 409, body: { detail: "Not driving: it's too dark for Beni to see obstacles (6 lux; its avoidance needs 15). Turn a light on, or drive anyway (slowly: it may bump)." } };
      const legs: [number, number][] = [[o.x + 1.5, o.y + 0.6], [o.x + 1.2, o.y + 2.2], [o.x - 1.1, o.y + 1.8]];
      const started = Date.now();
      o.nav = { active: true, kind: 'explore', label: 'the area', phase: 'scanning', text: 'Looking around to start the map', route: [], areas: 0, started };
      let step = 0;
      const tick = () => {
        if (step >= legs.length) {
          o.nav = { active: false, phase: 'done', text: 'done', result: `Explored ${legs.length} new areas; the map has ${o.obstacles.length} obstacle cells now. Looks like I've mapped everywhere I can reach.`, ended: Date.now() };
          return;
        }
        const g = legs[step];
        step += 1;
        o.trail.push([o.x, o.y]);
        o.distance += Math.hypot(g[0] - o.x, g[1] - o.y);
        [o.x, o.y] = g;
        for (let t = -1.4; t <= 1.4; t += 0.2) o.obstacles.push([Math.round((g[0] + t) * 10) / 10, Math.round((g[1] + 2) * 10) / 10, 'seen']);
        o.nav = { active: true, kind: 'explore', label: 'the area', phase: 'driving', areas: step, goal: g, route: [g], text: `Exploring: heading to a new area (${step}, 1.6 m off)`, started };
        setTimeout(tick, 2500);
      };
      setTimeout(tick, 1500);
      return { status: 200, body: { ok: true, started: true, places: this.odoStatus() } };
    }
    if (p === '/places/go') {
      const target = (body as Obj).x !== undefined ? ([Number((body as Obj).x), Number((body as Obj).y)] as [number, number]) : place ? ([place.x, place.y] as [number, number]) : null;
      if (!target) return { status: 404, body: { detail: `no place called '${name}'` } };
      if ((body as Obj).anyway !== true) return { status: 409, body: { detail: "Not driving: it's too dark for Beni to see obstacles (6 lux; its avoidance needs 15). Turn a light on, or drive anyway (slowly: it may bump)." } };
      const label = place ? `'${name}'` : 'the spot you picked';
      const mid: [number, number] = [(o.x + target[0]) / 2 + 0.6, (o.y + target[1]) / 2];
      o.nav = { active: true, kind: 'go', label, goal: target, route: [mid, target], phase: 'driving', text: `Driving to ${label} (2.1 m to go)`, blocks: 0, started: Date.now() };
      setTimeout(() => Object.assign(o.nav, { phase: 'looking', text: "Something's in the way: looking for a way round", blocks: 1 }), 2000);
      setTimeout(() => {
        o.trail.push([o.x, o.y], mid);
        o.distance += Math.hypot(target[0] - o.x, target[1] - o.y);
        [o.x, o.y] = target;
        o.obstacles = [...o.obstacles, [Math.round(mid[0] * 10) / 10 - 0.3, Math.round(mid[1] * 10) / 10, 'brake']];
        o.nav = { active: false, phase: 'done', result: `You went 2.1 m towards ${label} and are now 0.08 m from it (got round 1 obstacle on the way).`, ended: Date.now() };
      }, 5000);
      return { status: 200, body: { ok: true, started: true, places: this.odoStatus() } };
    }
    const action = String(body.action ?? '');
    if (action === 'remember') o.places = [...o.places.filter((q) => q.name !== name), { name, x: o.x, y: o.y }];
    else if (action === 'forget') o.places = o.places.filter((q) => q.name !== name);
    else if (action === 'clear_seen') o.places = o.places.filter((q) => q.kind !== 'seen');
    else if (action === 'clear_obstacles') o.obstacles = [];
    else if (action === 'here_is' && place) [o.x, o.y] = [place.x, place.y];
    else if (action === 'reset') Object.assign(o, { x: 0, y: 0, distance: 0, trail: [], places: [{ name: 'start', x: 0, y: 0 }] });
    return { status: 200, body: this.odoStatus() };
  }
  private followRoute(method: string, p: string, body: Obj) {
    const s = this.s;
    if (p === '/drive') return { status: 200, body: this.driveStatus() };
    if (p === '/drive/arm') {
      s.standing = true;
      this.strayUp = false;
      this.drivePaused = false;
      this.driveOwner = typeof body.client === 'string' ? body.client : 'mock';
      this.event('info', 'drive', 'standing up');
      return { status: 200, body: this.driveStatus() };
    }
    if (p === '/drive/disarm') {
      s.standing = false;
      this.strayUp = false; // the gateway's Sit folds Beni whatever stood it up
      this.drivePaused = false;
      this.driveOwner = null;
      return { status: 200, body: this.driveStatus() };
    }
    if (p === '/drive/estop') {
      if (s.standing) this.drivePaused = true;
      return { status: 200, body: this.driveStatus() };
    }
    if (p === '/drive/gear') {
      this.driveGearNow = Math.max(0, Math.min(2, Number(body.gear ?? 1)));
      return { status: 200, body: this.driveStatus() };
    }
    if (p === '/drive/takeover') {
      if (typeof body.client === 'string') this.driveOwner = body.client;
      return { status: 200, body: this.driveStatus() };
    }
    if (p === '/drive/stunt') return { status: 200, body: this.driveStatus() };
    if (p === '/drive/engage') return { status: 200, body: this.driveStatus() };
    if (method === 'GET') return { status: 200, body: this.followStatus() };
    if (p === '/follow/stop') {
      s.followMode = null;
      s.tracking = 0;
      return { status: 200, body: this.followStatus() };
    }
    const mode = String(body.mode ?? 'spotlight') as 'spotlight' | 'tail' | 'parallel';
    if (mode !== 'spotlight' && !s.standing) return { status: 409, body: { detail: 'Beni has to be standing to follow (hold Stand up first)' } };
    s.followMode = mode;
    s.tracking = 1;
    s.trackingId = body.target_id !== undefined ? Number(body.target_id) : s.trackingId || 1;
    this.event('info', 'tracking', `${mode} #${s.trackingId}`);
    return { status: 200, body: this.followStatus() };
  }

  private due(key: string, periodMs: number, now: number): boolean {
    if (now - (this.last[key] ?? 0) >= periodMs) {
      this.last[key] = now;
      return true;
    }
    return false;
  }

  private emitAllOnce() {
    const now = Date.now();
    for (const k of Object.keys(this.last)) this.last[k] = 0;
    this.tick(now, true);
  }

  private publish(key: string, value: Obj) {
    const def = this.streams[key];
    if (!def) return;
    const now = Date.now();
    const msgName = def.message ? `${def.message}Data` : undefined;
    const fields = fieldsOf(SCHEMA.messages[msgName ?? '']) ?? fieldsOf(SCHEMA.messages[def.message ?? '']) ?? [];
    const decoded: Obj = { ...value, _tags: tagsOf(fields, value, SCHEMA) };
    const win = (this.rateWin[key] ??= []);
    win.push(now);
    while (win.length && now - win[0] > 5000) win.shift();
    const sv: StreamValue = { ...def, value: decoded, ts: now, count: def.count + 1, rate_hz: +(win.length / Math.min(5, Math.max(1, (now - win[0]) / 1000 || 1))).toFixed(2) };
    this.streams[key] = sv;
    this.broadcast('state', { type: 'state', key, data: sv });
    const body = encodeMessage(fields, value, SCHEMA);
    const hex = body.map((b) => b.toString(16).padStart(2, '0')).join('');
    this.wire('rx', def.topic, 'sealed', undefined, def.message, hex, value);
  }

  private tick(nowArg?: number, force = false) {
    const now = nowArg ?? Date.now();
    if (this.link.state !== 'ready') return;
    const s = this.s;
    const t = now / 1000;
    const mode = VIDEO_MODES.find((m) => m.id === s.modeId) ?? VIDEO_MODES[0];

    if (this.due('pmu', 1000, now) || force) {
      if (s.charging) s.soc = Math.min(100, s.soc + 0.25);
      else s.soc = Math.max(0, s.soc - (s.recState ? 0.06 : 0.025));
      if (s.soc < 12) s.charging = true;
      if (s.soc >= 99) s.charging = false;
      this.publish('status/pmu/osd_status', { soc: Math.round(s.soc), powerBits: s.charging ? 1 : 0, abnormalFlags: 0 });
    }
    if (this.due('perf', 1000, now) || force) {
      this.publish('data/vt/perf_data', { ucpConn: 1, wifiConn: 1, rssi: irnd(-58, -47), resv: 0, txBitrate: irnd(10, 16), rxBitrate: irnd(9500, 10800), txThroughput: irnd(10, 16), rxThroughput: irnd(9000, 10200), videoDelay: irnd(55, 95), hbPs: 50, fps: 30, videoTransMode: 0 });
    }
    if (this.due('robot', 500, now) || force) {
      const v = s.tracking ? Math.round(Math.sin(t / 3) * 40) : 0;
      s.odo += Math.abs(v) / 100 / 2;
      this.publish('status/robot/status', { robotState: s.standing || this.strayUp ? 3 : 0, velocity: v, tripOdomDis: +s.odo.toFixed(2), obstacleDis: irnd(80, 220), pitchAngle: irnd(-2, 2), gimbalAngle: Math.round(Math.sin(t / 5) * 12), rollAngle: irnd(-1, 1), height: 16, sportMode: s.game.state === 1 ? 2 : 0, abnormalFlags: 0, sessionOdomDis: +s.odo.toFixed(2) });
    }
    if (this.due('camera', 1000, now) || force) {
      if (s.recState) s.sdUsed += (mode.w >= 3800 ? 60 : 35) / 8;
      this.publish('status/camera/status', { recState: s.recState, curRecWidth: mode.w, curRecHeight: mode.h, curRecBitrate: s.recState ? (mode.w >= 3800 ? 120000 : 60000) : 0, curSnapWidth: mode.w, curSnapHeight: mode.h, cameraWidth: mode.w, cameraHeight: mode.h, recFrameRate: mode.fps, vtWidth: 1280, vtHeight: 720, vtFrameRate: 30, vtBitrate: 9800, eisStatus: 1, curLux: 199, zoomData: 10, currentProfileId: 5, recordingState: s.recState });
    }
    if (this.due('storage', 5000, now) || force) {
      this.publish('status/storage/status', { internalUsedSpace: 2112, internalTotalSpace: 8192, sdUsedSpace: Math.round(s.sdUsed), sdTotalSpace: 121800, storageType: 1, sdStatus: 1, sdTransferSpeed: 90, sdFsType: 2, internalThresholdAlert: 0, sdThresholdAlert: 0, internalExportedToHost: 0, msdActive: 0, recordingMinFreeSpaceMb: 500 });
    }
    if (this.due('tracking', 500, now) || force) {
      this.publish('status/tracking/status', { status: s.tracking, trackingId: s.tracking ? s.trackingId : 0, targetType: 1, horizontalDis: s.tracking ? irnd(140, 260) : 0, horizontalSpeed: s.tracking ? irnd(0, 60) : 0, uwbFollowEnabled: 0 });
    }
    if (this.due('targets', 100, now) || force) {
      const targets = [
        { id: 1, centerPosX: 0.5 + Math.sin(t / 2.3) * 0.22, centerPosY: 0.55 + Math.sin(t / 3.1) * 0.06, width: 0.16, height: 0.52, targetState: s.tracking && s.trackingId === 1 ? 1 : 0 },
        { id: 2, centerPosX: 0.78 + Math.cos(t / 4) * 0.06, centerPosY: 0.6, width: 0.1, height: 0.34, targetState: s.tracking && s.trackingId === 2 ? 1 : 0 },
      ].filter((_x, i) => i === 0 || Math.sin(t / 7) > -0.3);
      this.publish('data/tracking/target_data', { targetCount: targets.length, targets: targets.map((x) => ({ ...x, centerPosX: +x.centerPosX.toFixed(4), centerPosY: +x.centerPosY.toFixed(4), reservedStateFlags: 0 })) });
    }
    if (this.due('capture', 10000, now) || force) this.publish('status/camera/capture_controls', { ...s.capture });
    if (this.due('joystick', 250, now) || force) this.publish('status/rc/joystick_raw', { x: 2048 + irnd(-14, 14) + Math.round(Math.sin(t) * 30), y: 2048 + irnd(-14, 14) });
    if (this.due('fsm', 8000, now) || force) this.publish('status/rc/fsm_state', { timestampMs: (now - this.started) >>> 0, prevState: 1, prevSub: 0, keyId: irnd(0, 4), eventType: 1, nextState: 1, nextSub: 0 });
    if (this.due('uwb', 5000, now) || force) this.publish('status/uwb/rc_status_list', { entries: [{ battery: 76, isCharging: 0, rssi: irnd(-55, -42), receiverType: 1, receiverIndex: 0, snSuffix: 'A7F3' }] });
    if (this.due('mic', 1000, now) || force) this.publish('status/mic/status', { activeKind: 1, activeMac: 'a4c138112233', switching: 0, targetMac: '', lastEventKind: 2, lastEventReason: 0, resultSeq: 7, inputValid: 1, inputLevel: irnd(8, 64), recordAudioEnabled: 1 });
    if (this.due('micSaved', 30000, now) || force)
      this.publish('status/mic/saved_list', { entries: [{ mac: 'a4c138112233', name: textToHex('Lapel Mic 1'), state: 1, batteryValid: 1, batteryPct: 64, lastSuccessSeq: 3, lastSuccessMs: now - 3600_000, supported: 1 }] });
    if (s.micScanUntil && (this.due('micScan', 1000, now) || force)) {
      const scanning = now < s.micScanUntil ? 1 : 0;
      this.publish('status/mic/scan_result', {
        scanning,
        entries: [
          { mac: 'a4c138112233', name: textToHex('Lapel Mic 1'), rssi: irnd(-60, -45), modelId: 3, saved: 1 },
          ...(now - (s.micScanUntil - 15000) > 3000 ? [{ mac: 'f0f5bd4455aa', name: textToHex('Wireless Mic 2'), rssi: irnd(-75, -62), modelId: 3, saved: 0 }] : []),
        ],
      });
      if (!scanning) s.micScanUntil = 0;
    }
    if (this.due('audio', 10000, now) || force) this.publish('status/audio/status', { recordEnabled: 1, recordExecutorVersion: 2 });
    if (this.due('voice', 30000, now) || force) this.publish('status/capability/voice_language', { version: 1, sourceMonotonicNs: now * 1000, supportedMask: 0x0f, currentLanguage: 1 });
    if (this.due('sched', 5000, now) || force) this.publish('status/scheduler/status', { currentMode: s.game.state ? 3 : s.tracking ? 2 : 1, subMode: 0, requestSource: 0, isLocked: 0, isPaused: s.game.state === 2 ? 1 : 0, timestampNs: now * 1000, egoActive: 1, obstacleAvoidanceFlags: 1 });
    if (this.due('hmsSnap', 15000, now) || force) this.publish('status/hms/active_snapshot', { atOffset: 0, count: 0, retCode: 0, recoveryState: 0, stateRevision: 12 });
    if (this.due('ota', 30000, now) || force) this.publish('status/ota/upgrade_progress', { returnCode: 0, upgradeStage: 0, progressPercent: 0, currentBytes: 0, totalBytes: 0 });
    if (this.due('catalog', 60000, now) || force)
      this.publish('status/camera/relative_trajectory_replay_catalog', {
        trajectoryCount: 3,
        catalogFormatVersion: 1,
        descriptors: [
          ['orbit-left', 'Orbit left', 120],
          ['dolly-in', 'Dolly in', 90],
          ['reveal-rise', 'Reveal', 150],
        ].map(([id, name, n]) => ({ idLen: String(id).length, id: textToHex(String(id)), nameLen: String(name).length, name: textToHex(String(name)), sampleCount: n })),
      });
    if (s.game.state && (this.due('game', 1000, now) || force)) {
      const elapsed = s.game.state === 1 ? now - s.game.start : 0;
      const remaining = Math.max(0, s.game.duration - elapsed);
      this.publish('status/game/status', { timestampNs: now * 1000, gameType: s.game.type, state: s.game.state, subState: 1, playerCount: 1, sessionId: 77, elapsedMs: elapsed, remainingMs: remaining, progress: +(elapsed / s.game.duration).toFixed(3), winner: 0, pauseReason: 0, recordHint: 0 });
      if (remaining === 0 && s.game.state === 1) {
        s.game.state = 0;
        this.event('info', 'game', 'game finished');
        this.publish('status/game/status', { timestampNs: now * 1000, gameType: s.game.type, state: 0, subState: 0, playerCount: 1, sessionId: 77, elapsedMs: s.game.duration, remainingMs: 0, progress: 1, winner: 1 });
      }
    }
    if (s.game.state === 1 && s.game.type === 2 && this.due('tug', 200, now)) {
      this.publish('status/game/tug_status', { timestampNs: now * 1000, sessionId: 77, p1Force: +rnd(10, 40).toFixed(1), p2Force: +rnd(10, 40).toFixed(1), ropePosition: +(Math.sin(t / 2) * 0.6).toFixed(3), ropeVelocity: 0.1, countdownRemainingMs: 0, onlineMask: 3, schemaVersion: 1, p1Source: 1 });
    }
    if (s.calibUntil && this.due('calib', 500, now)) {
      const p = clamp(Math.round(100 - ((s.calibUntil - now) / 8000) * 100), 0, 100);
      this.publish('status/rc/joystick_calib_progress', { status: p >= 100 ? 2 : 1, progress: p });
      if (p >= 100) s.calibUntil = 0;
    }
    if (s.replay.phase && this.due('replay', 500, now)) {
      const done = now >= s.replay.until;
      this.publish('status/camera/relative_trajectory_replay_status', { phase: done ? 0 : 2, acceptedClientRequestId: 1, replaySessionId: 5, trajectoryIdLen: s.replay.id.length / 2, trajectoryId: s.replay.id, sampleIndex: 0, terminalReason: done ? 1 : 0, elapsedMs: 0, durationMs: 6000 });
      if (done) s.replay.phase = 0;
    }
    if (!force && Math.random() < 0.0025) {
      const ev = { offset: 0, moduleId: irnd(1, 9), faultCode: irnd(1000, 1100), instanceId: 0, kind: 1, severity: 1, timestampMs: now, daemonInstanceId: 1, stateRevision: 13, origin: 0, recoveryState: 1 };
      this.publish('status/hms/event_broadcast', ev);
      this.event('warn', 'hms', `HMS event module ${ev.moduleId} fault ${ev.faultCode} (auto-recovered)`, ev);
    }
  }

  // ---- events & messages ----------------------------------------------------------------------

  event(level: GatewayEvent['level'], source: string, message: string, data?: unknown) {
    const e: GatewayEvent = { ts: Date.now(), level, source, message, data: data ?? null };
    this.events.push(e);
    if (this.events.length > 1000) this.events.shift();
    this.broadcast('events', { type: 'event', data: e });
  }

  private wire(dir: 'tx' | 'rx', topic: string, kind: WireMessage['kind'], seq: number | undefined, message: string | undefined, raw_hex: string, decoded?: unknown) {
    const m: WireMessage = { ts: Date.now(), dir, topic, kind, seq, message, decoded: decoded ?? null, raw_hex, size: raw_hex.length / 2 };
    this.messages.push(m);
    if (this.messages.length > 2000) this.messages.shift();
    this.broadcast('messages', { type: 'message', data: m });
  }

  private broadcast(ch: Channel, f: ServerFrame) {
    for (const c of this.clients) if (c.channels.has(ch)) c.push(f);
  }

  // ---- commands ---------------------------------------------------------------------------------

  async command(path: string, call: CommandCall): Promise<{ status: number; body: CommandResult | Obj }> {
    const info = COMMANDS.find((c) => c.path === path);
    if (!info) return { status: 404, body: { detail: `unknown command ${path}` } };
    if (info.danger === 'destructive' && call.confirm !== path) return { status: 409, body: { detail: "destructive command: repeat the path in 'confirm' to proceed" } };
    if (this.link.state !== 'ready') return { status: 503, body: { detail: `link not ready (${this.link.state})` } };
    const data = (call.data ?? {}) as Obj;
    if (info.schema === false && Object.keys(data).some((k) => !/^\d+$/.test(k))) {
      return { status: 400, body: { detail: `no schema for ${path} yet: send fields by tag number or raw_hex` } };
    }
    const fields = info.fields ?? [];
    const unknown = Object.keys(data).filter((k) => !/^\d+$/.test(k) && !fields.some((f) => f.name === k));
    if (unknown.length) return { status: 400, body: { detail: `unknown field(s) for ${path}: ${unknown.join(', ')}` } };

    const seq = this.seq++;
    const reqHex = call.raw_hex ?? encodeWrapped(seq, fields, data, SCHEMA);
    this.wire('tx', info.req_topic, 'sealed', seq, info.req_message, reqHex, call.raw_hex ? undefined : data);
    const latency = path === 'nm/wifi_scan' ? rnd(1200, 2200) : rnd(18, 85);
    await new Promise((r) => setTimeout(r, latency));
    if (!info.rsp_topic) {
      this.effects(path, data);
      return { status: 200, body: { ok: true, path, seq, latency_ms: +latency.toFixed(1) } };
    }
    const rsp = this.respond(path, data);
    const rspFields = info.rsp_fields ?? [];
    const rspHex = encodeWrapped(seq, rspFields, rsp, SCHEMA);
    const response = { ...rsp, _tags: tagsOf(rspFields, rsp, SCHEMA), _seq: seq };
    this.wire('rx', info.rsp_topic, 'sealed', seq, info.rsp_message, rspHex, rsp);
    this.event('debug', 'rpc', `${path} seq=${seq} ok (${latency.toFixed(0)} ms)`);
    return { status: 200, body: { ok: true, path, seq, latency_ms: +latency.toFixed(1), response, response_raw_hex: rspHex } };
  }

  /** Side effects for one-way commands. */
  private effects(path: string, d: Obj) {
    if (path === 'camera/relative_trajectory_replay') {
      this.s.replay = { phase: 2, until: Date.now() + 6000, id: String(d.trajectoryId ?? '') };
      this.event('info', 'camera', `one-tap shot started (${String(d.trajectoryId ?? '?')})`);
    }
    if (path === 'rc/joystick_calib') this.s.calibUntil = Date.now() + 8000;
  }

  private defaults(fields: Field[]): Obj {
    const out: Obj = {};
    for (const f of fields) {
      if (f.repeated || f.message) continue;
      if (/^(ret|return|result|error)_?code$|^result$/i.test(f.name)) out[f.name] = 0;
    }
    return out;
  }

  private respond(path: string, d: Obj): Obj {
    const s = this.s;
    const info = COMMANDS.find((c) => c.path === path)!;
    const base = this.defaults(info.rsp_fields ?? []);
    const num = (k: string, dflt = 0) => Number(d[k] ?? dflt);
    switch (path) {
      case 'common/get_version':
      case 'common/get_module_version':
        return { retCode: 0, majorVersion: 1, minorVersion: 0, hardwareVersion: textToHex('0x3001'), loaderVersion: '00000000', firmwareVersion: '1a0a1c04', isMassProduct: 0 };
      case 'common/get_crypto_info':
        return { retCode: 0, cmdVersion: 2, isEncrypted: 1, batchId: textToHex('lz100-PRE-20260601-001'), reserved: '00000000000000000000000000' };
      case 'common/ping':
        return { retCode: 0, pingData: d.pingData ?? '' };
      case 'robot/sn':
        return { ...base, sn: textToHex('RAARDXXXXXXXXXXX') };
      case 'security/core_board_sn':
        return { retCode: 0, coreBoardSn: textToHex('MZHXDXXXXXXXXXXX') };
      case 'security/device_activation_state':
        return { retCode: 0, state: 1, stateChangedAt: 1794670263 };
      case 'camera/record': {
        const action = num('action');
        if (action === 1 && !s.recState) {
          s.recState = 1;
          s.recStart = Date.now();
          this.event('info', 'camera', 'recording started');
        } else if (action !== 1 && s.recState) {
          s.recState = 0;
          s.mediaRevision++;
          this.event('info', 'camera', `recording stopped after ${Math.round((Date.now() - s.recStart) / 1000)} s`);
          setTimeout(() => this.publish('status/media/catalog_changed', { revision: s.mediaRevision, storageKind: 1, changeReason: 1, reserved: 0, mountGeneration: 3 }), 600);
        }
        this.last.camera = 0;
        return { action, requestId: d.requestId ?? 0, retCode: 0, state: s.recState };
      }
      case 'camera/pre_record_get':
        return { retCode: 0, ...s.preRecord };
      case 'camera/pre_record_set':
        s.preRecord = { enabled: num('enabled'), durationS: num('durationS', 10) };
        return { errorCode: 0 };
      case 'camera/capture_controls_set':
        for (const k of Object.keys(s.capture)) if (d[k] !== undefined) (s.capture as Obj)[k] = d[k];
        this.last.capture = 0;
        return { result: 0, appliedMask: num('updateMask', 0xff), failedMask: 0 };
      case 'camera/relative_trajectory_replay_catalog_query':
        this.last.catalog = 0;
        return { trajectoryCount: 3, retCode: 0, catalogFormatVersion: 1, descriptors: ['orbit-left', 'dolly-in', 'reveal-rise'].map((id, i) => ({ idLen: id.length, id: textToHex(id), nameLen: 0, name: textToHex(['Orbit left', 'Dolly in', 'Reveal'][i]), sampleCount: 100 + i * 20 })) };
      case 'tracking/ctrl':
        s.tracking = num('startTracking') ? 1 : 0;
        if (d.selectedId !== undefined) s.trackingId = num('selectedId');
        else if (s.tracking && !s.trackingId) s.trackingId = 1;
        this.event('info', 'tracking', s.tracking ? `tracking target #${s.trackingId}` : 'tracking stopped');
        this.last.tracking = 0;
        return { result: 0, selectedId: s.trackingId, startTracking: s.tracking, reserved: 0 };
      case 'tracking/algo_switch':
        s.modelVersion = num('modelVersion', s.modelVersion);
        return { retCode: 0, currentModelVersion: s.modelVersion };
      case 'tracking/param_query': {
        const v = s.trackParams.get(num('paramId'));
        return v === undefined ? { paramId: num('paramId'), retCode: 2 } : { paramId: num('paramId'), retCode: 0, reserved: 0, paramValue: v };
      }
      case 'tracking/param_update':
        s.trackParams.set(num('paramId'), num('paramValue'));
        return { retCode: 0 };
      case 'parameter/query': {
        const v = s.params.get(`${num('modeType')}:${num('paramId')}`);
        return v === undefined ? { modeType: num('modeType'), paramId: num('paramId'), retCode: 2 } : { modeType: num('modeType'), paramId: num('paramId'), retCode: 0, reserved: 0, paramValue: v };
      }
      case 'parameter/update':
        s.params.set(`${num('modeType')}:${num('paramId')}`, num('paramValue'));
        return { retCode: 0 };
      case 'common/get_parameter':
        return { returnCode: 0, category: num('category'), parameterId: num('parameterId'), type: 1, len: 4, value: '0a000000' };
      case 'game/control': {
        const action = num('action');
        s.game.type = num('gameType', s.game.type);
        if (action === 1) s.game = { ...s.game, state: 1, start: Date.now() };
        else if (action === 2) s.game.state = 2;
        else if (action === 3) s.game = { ...s.game, state: 1 };
        else s.game.state = 0;
        this.event('info', 'game', `game ${s.game.type} action ${action}`);
        this.last.game = 0;
        return { retCode: 0, subRetCode: 0, timestampNs: Date.now() * 1000, gameType: s.game.type, action, sessionId: 77 };
      }
      case 'game/menu_get':
      case 'game/menu_set':
        return { retCode: 0, configuration: (d.configuration as Obj) ?? { version: 1 }, effectiveSlots: '01020304', temporaryFallback: 0 };
      case 'nm/wifi_scan':
        return {
          result: 0,
          apCount: 4,
          totalFound: 4,
          aps: [
            ['HOMEWIFI', -48, 6, 3],
            ['HOMEWIFI-5G', -52, 36, 5],
            ['Neighbour-5G', -78, 44, 3],
            ['Guest', -70, 11, 0],
          ].map(([ssid, rssi, ch, sec]) => ({ ssidLen: String(ssid).length, ssid: textToHex(String(ssid)), bssid: 'a0b1c2d3e4f5', channel: ch, rssi, security: sec })),
          recentSsidLen: 8,
          recentSsid: textToHex('HOMEWIFI'),
        };
      case 'nm/wifi_connect':
        this.event('warn', 'nm', `wifi_connect to ${String(d.ssid ?? '')} accepted (mock: nothing changes)`);
        return { result: 0, ssidLen: num('ssidLen'), ssid: d.ssid ?? '' };
      case 'mic/scan':
        s.micScanUntil = num('action') ? Date.now() + num('durationS', 15) * 1000 : Date.now();
        return { retCode: 0 };
      case 'rc/vibration_get':
        return { level: s.vibration };
      case 'rc/vibration_set':
        s.vibration = num('level', s.vibration);
        return { level: s.vibration };
      case 'common/accessory_list':
        return { retCode: 0, count: 1, entriesLen: 6, entries: '0100a7f30100' };
      case 'system/factory_reset':
        this.event('warn', 'system', 'factory reset requested (mock): link restarts');
        setTimeout(() => this.cycleLink(), 500);
        return { retCode: 0 };
      default:
        return base;
    }
  }

  // ---- REST ---------------------------------------------------------------------------------

  readonly brain = new MockBrain();
  readonly senses = new MockSenses(this.brain, (ev) => this.broadcast('senses', { type: 'sense', data: ev }));
  readonly firmware = new MockFirmware();
  readonly deletedClips = new Set<string>();

  device(): DeviceInfo {
    return {
      sn: 'RAARDXXXXXXXXXXX',
      core_board_sn: 'MZHXDXXXXXXXXXXX',
      name: 'Beni (mock)',
      firmware: '26.10.28.4',
      hardware: '0x3001',
      loader: '00000000',
      crypto: { batch_id: 'lz100-PRE-20260601-001' },
      activation_state: 1,
      activated: true,
      network: { ip: '192.168.1.50', hostname: 'host-192-168-1-50.home.arpa', ssid: 'HOMEWIFI', mac: 'AA:BB:CC:DD:EE:FF' },
      capabilities: { video_modes: VIDEO_MODES.map(({ id, resolution, fps, aspect, orientation }) => ({ id, resolution, fps, aspect, orientation })) },
      raw: {
        'common/get_version': { retCode: 0, majorVersion: 1, minorVersion: 0, hardwareVersion: textToHex('0x3001'), loaderVersion: '00000000', firmwareVersion: '1a0a1c04', isMassProduct: 0 },
        'common/get_crypto_info': { retCode: 0, cmdVersion: 2, isEncrypted: 1, batchId: textToHex('lz100-PRE-20260601-001') },
        'security/core_board_sn': { retCode: 0, coreBoardSn: textToHex('MZHXDXXXXXXXXXXX') },
        'security/device_activation_state': { retCode: 0, state: 1, stateChangedAt: 1794670263 },
        _note: 'in-browser mock',
      },
    };
  }

  async handle(method: string, path: string, query: URLSearchParams, body: unknown): Promise<{ status: number; body: unknown; headers?: Record<string, string>; raw?: Uint8Array }> {
    const p = path.replace(/^\/api/, '');
    if (method === 'GET' && p === '/health') return { status: 200, body: { ok: true, version: '0.1.0-mock', mode: 'mock', uptime_s: Math.round((Date.now() - this.started) / 1000), schema: true } };
    if (method === 'GET' && p === '/link') return { status: 200, body: this.link };
    if (method === 'POST' && p === '/link/reconnect') {
      this.event('info', 'link', 'reconnect requested');
      this.cycleLink();
      return { status: 200, body: { ok: true } };
    }
    if (method === 'GET' && p === '/device') {
      if (this.link.state !== 'ready') return { status: 503, body: { detail: 'link not ready' } };
      return { status: 200, body: this.device() };
    }
    if (method === 'GET' && p === '/state') return { status: 200, body: { streams: this.streams } };
    if (method === 'GET' && p.startsWith('/state/')) {
      const key = decodeURIComponent(p.slice('/state/'.length));
      const s = this.streams[key];
      return s ? { status: 200, body: s } : { status: 404, body: { detail: `unknown stream ${key}` } };
    }
    if (method === 'GET' && p === '/sfx')
      return {
        status: 200,
        body: {
          groups: [
            { id: 'beni', label: 'Beni', hint: '', sounds: [{ id: 'hello', label: 'Hello', emoji: '👋', ready: true }, { id: 'happy', label: 'Happy', emoji: '😊', ready: true }] },
            { id: 'dalek', label: 'Dalek', hint: 'Doctor Who', sounds: [{ id: 'dalek_exterminate', label: 'Exterminate!', emoji: '🔫', ready: false }, { id: 'dalek_ray', label: 'Ray gun', emoji: '💥', ready: true }] },
            { id: 'trek', label: 'Starship', hint: 'Star Trek', sounds: [{ id: 'trek_comm', label: 'Communicator', emoji: '📟', ready: true }, { id: 'trek_beam', label: 'Transporter', emoji: '✨', ready: true }] },
          ],
        },
      };
    if (method === 'POST' && p.startsWith('/sfx/')) {
      await new Promise((r) => setTimeout(r, 900));
      return { status: 200, body: { ok: true, id: p.slice(5), seconds: 1.2 } };
    }
    if (method === 'POST' && p === '/drive/avoidance') {
      this.avoidWant = (body as Obj)?.on !== false;
      return { status: 200, body: this.driveStatus() };
    }
    if (method === 'POST' && p === '/settings/mute') {
      this.muteManual = (body as Obj)?.on !== false;
      return { status: 200, body: { muted: this.muteManual } };
    }
    if (p === '/games' || p.startsWith('/games/')) {
      const b = (body ?? {}) as Obj;
      if (p === '/games/start') this.game = { id: Number(b.game), t0: Date.now() };
      else if (p === '/games/exit') this.game = null;
      const g = this.game;
      // the board walks through get ready / finding its spot / players / countdown, then plays
      const phase = g ? [1, 2, 3, 5, 6][Math.min(4, Math.floor((Date.now() - g.t0) / 3000))] : 0;
      return { status: 200, body: { active: g?.id ?? null, tilt_game: g ? [17, 21].includes(g.id) : false, inputs: 0, board: g ? { gameType: g.id, state: phase, sessionId: 1, players: 1 } : null } };
    }
    if (p === '/follow' || p.startsWith('/follow/') || ['/drive', '/drive/arm', '/drive/engage', '/drive/disarm', '/drive/estop', '/drive/gear', '/drive/takeover', '/drive/stunt'].includes(p)) return this.followRoute(method, p, (body ?? {}) as Obj);
    if (p === '/diag') {
      return {
        status: 200,
        body: {
          link: { state: 'ready', error: null },
          perf: { fps: 59, txThroughput: 620, rxThroughput: 12, hbPs: 34, videoDelay: 0, videoTransMode: 1 },
          safety: { avoidance: { flags: 9, on: false, requested: true, braking: false }, lux: 6 },
          pose: { source: 'camera', age_s: 0.5, corrected_m: 1.2, disagreed: 0, error: null },
          faults: { active: [{ code: '0xF0080002', title: 'Too dark', detail: 'Obstacle avoidance switches off in low light.' }], prompts: [] },
          battery: 88,
          sorties: [{ id: 'sortie_0063', start: '2026-11-19T03:04:42+08:00', duration: '39m7s', size_mb: '693.90', crash: false }],
          params: { 'md_control.speed_unlock.total_mileage_m': '1292.9', 'function.nav_level': '2' },
        },
      };
    }
    if (p === '/settings/robot') {
      if (method === 'POST') Object.assign(this.rset, (body ?? {}) as Obj);
      return { status: 200, body: method === 'POST' ? (body ?? {}) : { ...this.rset } };
    }
    if (p === '/camera') {
      const b = (body ?? {}) as Obj;
      if (method === 'POST') {
        if (b.profile_id !== undefined) this.cam.profile_id = Number(b.profile_id);
        if (b.zoom !== undefined) this.cam.zoom = Math.max(1, Math.min(2, Number(b.zoom)));
        if (b.eis_level !== undefined) this.cam.eis_level = Number(b.eis_level);
        return { status: 200, body: { ok: true, camera: { ...this.cam } } };
      }
      return { status: 200, body: { ...this.cam } };
    }
    if (p === '/ego' || p === '/ego/stand') {
      const b = (body ?? {}) as Obj;
      if (method === 'POST' && p === '/ego') this.ego.enabled = !!b.enabled;
      if (method === 'POST' && p === '/ego/stand') this.ego.until = Number(b.minutes ?? 0) > 0 ? Date.now() + Number(b.minutes) * 60000 : 0;
      const left = Math.max(0, Math.round((this.ego.until - Date.now()) / 1000));
      return { status: 200, body: { enabled: this.ego.enabled, on_beni: this.ego.enabled, active: this.ego.enabled && left > 0, paused_for: [], error: null, stay_standing_s: left, standing: left > 0 } };
    }
    if (method === 'GET' && p === '/places') return { status: 200, body: this.odoStatus() };
    if (method === 'POST' && (p === '/places' || p === '/places/go' || p === '/places/scan' || p === '/places/walls' || p === '/places/explore')) return this.placesRoute(p, (body ?? {}) as Obj);
    if (method === 'GET' && p === '/schema') return { status: 200, body: SCHEMA };
    if (method === 'GET' && p === '/commands') return { status: 200, body: COMMANDS };
    if (method === 'POST' && p.startsWith('/cmd/')) {
      const cmdPath = p.slice('/cmd/'.length).split('/').map(decodeURIComponent).join('/');
      const r = await this.command(cmdPath, (body ?? {}) as CommandCall);
      return r;
    }
    if (method === 'GET' && p === '/events') {
      const since = Number(query.get('since') ?? 0);
      const limit = Number(query.get('limit') ?? 200);
      return { status: 200, body: this.events.filter((e) => e.ts >= since).slice(-limit) };
    }
    if (method === 'GET' && p === '/messages') {
      const limit = Number(query.get('limit') ?? 200);
      const topic = query.get('topic') ?? '';
      return { status: 200, body: this.messages.filter((m) => !topic || m.topic.includes(topic)).slice(-limit) };
    }
    if (method === 'GET' && p === '/config') return { status: 200, body: this.config };
    if (method === 'PUT' && p === '/config') {
      Object.assign(this.config, body as Obj);
      this.event('info', 'config', 'config updated');
      return { status: 200, body: { ok: true } };
    }
    if (method === 'GET' && p === '/debug/bundle') {
      const stampS = Math.floor(Date.now() / 1000);
      const raw = zip([
        { name: 'README.txt', data: 'Beni Local debug bundle (in-browser mock). No secrets.\n' },
        { name: 'link.json', data: JSON.stringify(this.link, null, 2) },
        { name: 'events.json', data: JSON.stringify(this.events, null, 2) },
        { name: 'messages.json', data: JSON.stringify(this.messages.slice(-500), null, 2) },
        { name: 'config.json', data: JSON.stringify(this.config, null, 2) },
        { name: 'streams.json', data: JSON.stringify(this.streams, null, 2) },
      ]);
      return { status: 200, body: null, raw, headers: { 'content-type': 'application/zip', 'content-disposition': `attachment; filename="beni-debug-${stampS}.zip"` } };
    }
    if (method === 'GET' && p === '/gallery/recordings') {
      const day = 86400000;
      const now = Date.now();
      const items = [0, 1, 2, 3, 4, 5, 6, 7, 8]
        .filter((i) => !this.deletedClips.has(`VID_MOCK_${i}`))
        .map((i) => {
          const started = now - [0.2, 1.5, 3, 26, 27.5, 30, 72, 75, 200][i] * 3600000;
          const dur = [37687, 4087, 125000, 18200, 61000, 9000, 240000, 33000, 15000][i];
          return {
            session_id: `VID_MOCK_${i}`,
            started_at: started - (started % 1000),
            duration_ms: dur,
            status: 'complete',
            video: { id: 100 + i * 3, file_name: `VID_MOCK_${i}_000.mp4`, file_size: Math.round(dur * 12700), width: 3840, height: 2160, fps: 60 },
            preview_id: 101 + i * 3,
            thumb_id: 102 + i * 3,
            files: [],
          };
        });
      void day;
      return { status: 200, body: { items, next_cursor: null, has_more: false } };
    }
    if (method === 'DELETE' && p.startsWith('/gallery/sessions/')) {
      this.deletedClips.add(decodeURIComponent(p.split('/').pop() ?? '').split('?')[0]);
      return { status: 200, body: { ok: true, status: 204 } };
    }
    if (method === 'GET' && p === '/faults/boot') {
      // as the gateway's beni/bootlog.py reads Beni's own events.log: the two start-up beeps, labelled harmless
      const up = Math.round((Date.now() - this.started) / 1000) + 40;
      return {
        status: 200,
        body: {
          available: true, sortie: 'sortie_0071', booted: '2026-11-20T21:56:03+08:00', uptime_s: up,
          faults: [
            { code: '0xF0080003', name: 'perception::obstacle_avoidance_software_data_error', title: 'Obstacle avoidance not working', detail: 'Restart Beni.', asserts: 2, sounds: ['error beep (a low beep and a mew)', 'error beep (a low beep and a mew)'], first_s: 1.7, cleared_s: 7.2, active: false, startup_glitch: true, label: 'Start-up glitch (harmless)', explanation: 'Beni checks its obstacle avoidance a few seconds before that system is ready, so it flags an error and plays its sad error beep, usually twice. It clears by itself about 10 s after power-on. Nothing is wrong.' },
            { code: '0xF0090003', name: 'imaging::soiling_detection_unavailable', title: 'Lens check not ready', detail: 'Lens soiling detection is temporarily unavailable.', asserts: 1, sounds: [], first_s: 10, cleared_s: 15.6, active: false, startup_glitch: true, label: 'Start-up check (harmless)', explanation: 'The lens-cleanliness check hadn’t formed a result yet. It’s silent and clears itself.' },
          ],
          glitches: [
            { code: '0xF0080003', label: 'Start-up glitch (harmless)', explanation: 'Beni checks its obstacle avoidance a few seconds before that system is ready, so it flags an error and plays its sad error beep, usually twice. It clears by itself about 10 s after power-on. Nothing is wrong.', asserts: 2, sounds: ['error beep (a low beep and a mew)', 'error beep (a low beep and a mew)'] },
          ],
          events: [],
        },
      };
    }
    const fwr = this.firmware.handle(method, p, query, body);
    if (fwr) return fwr;
    const se = this.senses.handle(method, p, body);
    if (se) return se;
    const br = this.brain.handle(method, p, body);
    if (br) return br;
    return { status: 404, body: { detail: `no route ${method} ${p}` } };
  }

  // ---- WebSocket ----------------------------------------------------------------------------

  hello(): ServerFrame {
    return { type: 'hello', version: '1', mode: 'mock', link: this.link };
  }

  async onClientFrame(c: MockClient, f: ClientFrame) {
    if (f.type === 'subscribe') {
      for (const ch of f.channels) c.channels.add(ch);
      if (f.channels.includes('state')) for (const sv of Object.values(this.streams)) c.push({ type: 'state', key: sv.key, data: sv });
    } else if (f.type === 'unsubscribe') {
      for (const ch of f.channels) c.channels.delete(ch);
    } else if (f.type === 'cmd') {
      const { id, path, ...call } = f;
      const r = await this.command(path, call);
      const body = r.body as Obj;
      const data: CommandResult = 'ok' in body ? (body as unknown as CommandResult) : { ok: false, path, seq: -1, error: String(body.detail ?? `HTTP ${r.status}`) };
      c.push({ type: 'cmd_result', id, data });
    }
  }
}
