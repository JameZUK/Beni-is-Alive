// In-browser stand-in for the gateway's senses (beni/senses.py): Beni's gestures and touches, their actions,
// the gesture lab (a recording that "sees" shape #118) and pretend events that go to the chat like real ones.
import type { MockBrain } from './brain';
import type { SenseActionId, SenseBinding, SenseEvent, SenseItem, SensesStatus } from '../api/types';

type Obj = Record<string, unknown>;

const GESTURES: [number, string, string, string][] = [
  [101, 'Open palm', 'palm', 'greets you; from over 1.5 m away it waves and comes over'],
  [102, 'Thumbs-up', 'thumbs-up', 'celebration jumps'],
  [103, 'OK sign', 'ok', 'a cheerful nod'],
  [104, 'Thumb to your left', 'thumb-left', 'a flip'],
  [105, 'Thumb to your right', 'thumb-right', 'a flip the other way'],
  [107, 'V sign', 'peace', 'records a 15 s video'],
];
const TOUCHES: [number, string, string, string][] = [
  [201, 'Head stroked', 'head', 'happy hums'],
  [202, 'Head turned', 'head-turn', 'a head shake'],
  [203, 'Pressed down', 'press', 'a charge jump'],
  [204, 'Picked up', 'lift', 'looks round, a bit startled'],
  [205, 'Pushed', 'push', 'nothing (switched off in Beni)'],
  [206, 'Back up after a fall', 'fall', 'a dizzy head shake'],
];
const CUSTOM = [110, 112, 113, 114, 115, 116, 118, 119, 120, 122, 124, 125, 126, 127, 128, 129, 130];
const ACTIONS: Record<SenseActionId, string> = {
  none: 'Nothing (just note it)',
  brain: 'Claude reacts',
  sound: 'Play a sound',
  eyes: 'Light show on the eyes',
  stop: 'Stop everything',
  follow: 'Follow the person',
  dance: 'Dance',
};
const REACT: Record<string, string> = {
  g101: 'Hello to you too! I see that wave.',
  g102: 'A thumbs-up! I’ll take that as a compliment.',
  g103: 'OK it is! Everything’s grand here.',
  g104: 'Over that way? Gotcha.',
  g105: 'That way? Lead on.',
  g107: 'Peace! Smile, I’m filming.',
  t201: 'Ooh, that’s the spot. Keep going!',
  t202: 'Hey, I was looking at that!',
  t203: 'Boing! You squished me.',
  t204: 'Whoa, up we go! Put me down gently?',
  t205: 'Steady on!',
  t206: 'Phew, back on my wheels. The room is still spinning.',
};

export class MockSenses {
  settings = { react: true, notes: true, custom: true };
  labels: Record<number, string> = { 118: 'fist' };
  names: Record<string, string> = {};
  bindings: Record<string, SenseBinding> = { r118: { action: 'stop', arg: null } };
  events: SenseEvent[] = [];
  stats: Record<number, { frames: number; last_ms: number; best: number }> = {
    118: { frames: 42, last_ms: Date.now() - 300000, best: 0.91 },
    126: { frames: 12, last_ms: Date.now() - 900000, best: 0.74 },
  };
  private seq = Date.now();
  private reactAt = 0;
  private capture: { name: string; until: number; started: number } | null = null;
  private captureResult: SensesStatus['capture'] = null;
  private liveUntil = 0;
  private liveRaw = 0;

  constructor(
    private brain: MockBrain,
    private push: (ev: SenseEvent) => void,
  ) {
    const now = Date.now();
    this.events.push(this.make('t201', now - 420000, false), this.make('g102', now - 180000, false));
  }

  private info(key: string): Omit<SenseItem, 'binding'> {
    const k = key[0];
    const code = Number(key.slice(1));
    const g = (k === 'g' ? GESTURES : TOUCHES).find((x) => x[0] === code);
    if (k === 'r') return { key, kind: 'custom', code, name: this.labels[code] ?? `gesture #${code}`, icon: 'hand', beni_does: null, named: code in this.labels };
    return { key, kind: k === 'g' ? 'gesture' : 'touch', code, name: this.names[key] ?? g?.[1] ?? key, default_name: g?.[1], icon: g?.[2] ?? 'hand', beni_does: g?.[3] ?? null };
  }

  binding(key: string): SenseBinding {
    return this.bindings[key] ?? { action: key[0] === 'r' ? 'none' : 'brain', arg: null };
  }

  private make(key: string, ts: number, sim: boolean): SenseEvent {
    const i = this.info(key);
    return { id: this.seq++, ts, key, kind: i.kind, code: i.code, name: i.name, icon: i.icon, beni_does: i.beni_does, sources: [sim ? 'test' : 'motion'], sim, action: this.binding(key).action };
  }

  emit(key: string, sim: boolean): SenseEvent {
    const ev = this.make(key, Date.now(), sim);
    this.events.push(ev);
    if (this.events.length > 200) this.events.shift();
    const act = ev.action;
    if (act !== 'none' && act !== 'brain') ev.did = act === 'sound' ? `played ${this.binding(key).arg}` : act === 'eyes' ? `eyes: ${this.binding(key).arg}` : act === 'stop' ? 'stopped' : act === 'follow' ? 'following' : 'danced';
    this.push(ev);
    const react = act === 'brain' && this.settings.react && !this.brain.turn && Date.now() - this.reactAt > 6000;
    if (react) this.reactAt = Date.now();
    if (react || this.settings.notes || ev.did) this.brain.sense(ev, react ? (REACT[key] ?? 'Ooh, what was that?') : null);
    return ev;
  }

  /** A hand now and then, for the "sees now" read-out. */
  tick() {
    if (Date.now() > this.liveUntil && Math.random() < 0.08) {
      this.liveRaw = [117, 102, 118, 126][Math.floor(Math.random() * 4)];
      this.liveUntil = Date.now() + 2500;
      const s = (this.stats[this.liveRaw] ??= { frames: 0, last_ms: 0, best: 0 });
      s.frames += 20;
      s.last_ms = Date.now();
      s.best = Math.max(s.best, 0.8);
    }
  }

  private rawName(raw: number) {
    return this.labels[raw] ?? ({ 117: 'Open palm', 102: 'Thumbs-up' } as Record<number, string>)[raw] ?? `gesture #${raw}`;
  }

  status(): SensesStatus {
    const now = Date.now();
    if (this.capture && now >= this.capture.until) {
      this.labels[118] = this.capture.name;
      this.captureResult = { name: this.capture.name, state: 'done', seconds: 3, left_s: 0, frames: 27, counts: { '118': 24, '126': 3 }, result: { raw: 118, frames: 24, of: 27 } };
      this.capture = null;
    }
    const withB = (i: Omit<SenseItem, 'binding'>): SenseItem => ({ ...i, binding: this.binding(i.key) });
    const live = now < this.liveUntil ? { raw: this.liveRaw, name: this.rawName(this.liveRaw), conf: 0.84, tracking_id: 3, age_s: 0.2, event: this.liveRaw === 117 ? 'g101' : this.liveRaw === 102 ? 'g102' : `r${this.liveRaw}` } : null;
    return {
      reading: true,
      error: null,
      settings: { ...this.settings },
      events: this.events.slice(-60),
      live,
      gestures: GESTURES.map(([c]) => withB(this.info(`g${c}`))),
      touches: TOUCHES.map(([c]) => withB(this.info(`t${c}`))),
      custom: CUSTOM.map((c) => ({ ...withB(this.info(`r${c}`)), stats: this.stats[c] ?? null })),
      raw_stats: Object.fromEntries(Object.entries(this.stats)),
      labels: Object.fromEntries(Object.entries(this.labels)),
      actions: ACTIONS,
      eye_shows: ['rainbow', 'party', 'police', 'scanner', 'breathe', 'pirate', 'computer'],
      suggested_names: ['fist', 'point', 'call me', 'rock', 'stop', 'dislike', 'mute', 'one', 'two up', 'three', 'four', 'heart'],
      capture: this.capture
        ? { name: this.capture.name, state: 'recording', seconds: 3, left_s: Math.max(0, (this.capture.until - now) / 1000), frames: Math.round((now - this.capture.started) / 100), counts: {}, result: null }
        : this.captureResult,
      counts: { play: 412, '/data/target/gesture': 3800, '/data/gesture/candidates': 3790 },
      unparsed: {},
      layouts: { '/cmd/motion/play_cmd': [], '/data/target/gesture': ['k2'], '/data/gesture/candidates': ['n8B'] },
    };
  }

  handle(method: string, p: string, body: unknown): { status: number; body: unknown } | null {
    if (!p.startsWith('/senses')) return null;
    const b = (body ?? {}) as Obj;
    const bad = (detail: string) => ({ status: 400, body: { detail } });
    if (method === 'GET' && p === '/senses') return { status: 200, body: this.status() };
    if (method === 'POST' && p === '/senses/settings') {
      for (const [k, v] of Object.entries((b.settings ?? {}) as Obj)) {
        if (!(k in this.settings)) return bad(`unknown setting '${k}'`);
        (this.settings as Record<string, boolean>)[k] = !!v;
      }
      for (const [k, v] of Object.entries((b.bindings ?? {}) as Record<string, SenseBinding>)) {
        if (!(v.action in ACTIONS)) return bad('unknown action');
        this.bindings[k] = { action: v.action, arg: v.action === 'sound' || v.action === 'eyes' ? v.arg : null };
      }
      return { status: 200, body: this.status() };
    }
    if (method === 'POST' && p === '/senses/label') {
      const raw = Number(b.raw);
      const name = String(b.name ?? '').trim();
      if (name) this.labels[raw] = name.slice(0, 32);
      else delete this.labels[raw];
      return { status: 200, body: this.status() };
    }
    if (method === 'POST' && p === '/senses/name') {
      const key = String(b.key ?? '');
      const name = String(b.name ?? '').trim();
      if (!/^g\d+$/.test(key)) return bad("not one of Beni's gestures");
      if (name) this.names[key] = name.slice(0, 32);
      else delete this.names[key];
      return { status: 200, body: this.status() };
    }
    if (method === 'POST' && p === '/senses/capture') {
      const name = String(b.name ?? '').trim();
      if (!name) return bad('give the gesture a name first');
      this.capture = { name, until: Date.now() + 3000, started: Date.now() };
      this.captureResult = null;
      return { status: 200, body: this.status().capture };
    }
    if (method === 'POST' && p === '/senses/test') {
      const key = String(b.key ?? '');
      if (!/^[gtr]\d+$/.test(key)) return bad(`unknown gesture or touch '${key}'`);
      return { status: 200, body: this.emit(key, true) };
    }
    if (method === 'GET' && p === '/senses/unparsed') return { status: 200, body: {} };
    return { status: 404, body: { detail: 'no route' } };
  }
}
