// Claude as Beni's brain (gateway beni/brain.py), shared by the shell (Beni's face), Home and Talk.
// Turns are asynchronous: POST /brain/ask returns at once and the turn (phase + steps) is followed here
// by polling GET /brain: fast while Beni is hearing, thinking or waiting for a follow-up, slow otherwise.
import { create } from 'zustand';
import { apiBase } from '../api/transport';
import { authEvents, gatewayFetch } from '../api';

export interface BrainStep {
  tool: string;
  input: Record<string, unknown>;
  ts: number;
  done: boolean;
  error?: boolean;
  result?: string;
  /** Pictures this step took (gateway /api/brain/shots/...). */
  images?: string[];
}
export interface BrainTurn {
  id: number;
  text: string;
  source: string;
  started: number;
  phase: 'thinking' | 'acting' | 'speaking';
  steps: BrainStep[];
}
export interface BrainAction {
  tool: string;
  input: Record<string, unknown>;
  error: boolean;
  result?: string;
  images?: string[];
}
export interface BrainSound {
  id: string;
  label: string;
  emoji: string;
}
export interface BrainLogEntry {
  ts: number;
  kind: 'user' | 'heard' | 'beni' | 'wake' | 'system' | 'sense';
  text: string;
  source?: string;
  actions?: BrainAction[];
  /** Sound effects Beni played with this reply (shown as chips; the text has no tags). */
  sounds?: BrainSound[];
  /** The turn was ended with Stop. */
  stopped?: boolean;
  /** kind 'sense': the gesture or touch (gateway beni/senses.py) and what the gateway did about it. */
  sense?: { id?: number; key: string; kind: 'gesture' | 'touch' | 'custom'; code: number; name: string; icon: string; sim?: boolean };
  did?: string;
}
export interface BrainEar {
  listening: boolean;
  hearing: boolean;
  transcribing: boolean;
  followup_until: number | null;
  /** The wake-word spotter: engine in use and Beni's model's live score (gateway kws.CombinedSpotter). */
  kws?: { engine: string; error: string | null; last_engine: string | null; beni_score: number | null; beni_peak: number | null; threshold: number | null } | null;
  levels?: { level: number; floor: number; threshold: number };
}
export interface BrainSettings {
  voice: string;
  effort: string;
  speed: number;
  gear: string;
  listening: boolean;
  chimes: boolean;
  personality?: string;
  mood_eyes?: boolean;
  kws_mode?: 'both' | 'beni' | 'vosk';
  kws_threshold?: number;
  kws_gain?: number;
  /** When a map drive is blocked, the brain looks round with the camera and picks a way past. */
  nav_look?: boolean;
  connect_hello?: boolean;
}
export interface Personality {
  id: string;
  label: string;
  emoji: string;
  hint: string;
  /** The character's own voice (null: the voice chosen below). */
  voice: string | null;
  /** Speaks through a voice effect (ring modulator, robot vocoder...). */
  fx: boolean;
}
export interface BrainStatus {
  enabled: boolean;
  model: string;
  effort: string;
  settings: BrainSettings;
  turn: BrainTurn | null;
  ear?: BrainEar;
  listening: boolean;
  busy: boolean;
  last_error: string | null;
  last_error_ms?: number | null;
  log: BrainLogEntry[];
  overheard?: { ts: number; text: string }[];
  turns: number;
}
export interface VoiceOption {
  id: string;
  label: string;
  accent: string;
  gender: string;
}
export interface WakeTestStatus {
  active: boolean;
  seconds?: number;
  left?: number;
  heard?: number;
  saved?: string | null;
}
export interface BrainSettingsReply {
  settings: BrainSettings;
  efforts: string[];
  gears: string[];
  voices: VoiceOption[];
  personalities?: Personality[];
}

interface BrainState {
  status?: BrainStatus;
  /** Gateway unreachable / brain unavailable (simulator), shown softly, never as a raw HTTP code. */
  offline?: string;
  /** A question sent but not yet visible in the gateway's turn (optimistic bubble). */
  sending?: string;
}

export const useBrain = create<BrainState>(() => ({}));

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await gatewayFetch(`${apiBase()}${path}`, { cache: 'no-store', ...init });
  const j = (await r.json().catch(() => ({}))) as T & { detail?: string };
  if (!r.ok) {
    // The gateway's own reason first (e.g. no brain in simulator mode); a bare 502/503/504 is the proxy while it restarts.
    const msg = j.detail ?? (r.status === 502 || r.status === 503 || r.status === 504 ? 'Beni’s gateway is restarting' : `HTTP ${r.status}`);
    throw new Error(msg);
  }
  return j;
}

let timer: ReturnType<typeof setTimeout> | undefined;
let users = 0;

let loginExpired = false; // the login ran out: poll slowly until the page reloads after signing in
authEvents.addEventListener('expired', () => (loginExpired = true));

function nextDelay(): number {
  if (loginExpired) return 30000;
  if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return 15000;
  const s = useBrain.getState().status;
  const ear = s?.ear;
  const now = Date.now();
  if (s?.busy || s?.turn || ear?.hearing || ear?.transcribing || (ear?.followup_until ?? 0) > now || useBrain.getState().sending) return 600;
  return 2500;
}

async function poll() {
  clearTimeout(timer);
  try {
    const status = await call<BrainStatus>('/brain');
    const st = useBrain.getState();
    // drop the optimistic bubble once the gateway shows the turn (or its log entry)
    const sending = st.sending && (status.turn?.text === st.sending || status.log.some((e) => e.text === st.sending)) ? undefined : st.sending;
    useBrain.setState({ status, offline: undefined, sending });
  } catch (e) {
    useBrain.setState({ offline: (e as Error).message });
  }
  if (users > 0) timer = setTimeout(poll, nextDelay());
}

/** Keep the brain status fresh while a component is mounted. Returns the cleanup. */
export function startBrainPolling(): () => void {
  users += 1;
  if (users === 1) void poll();
  const onVis = () => document.visibilityState === 'visible' && void poll();
  document.addEventListener('visibilitychange', onVis);
  return () => {
    users -= 1;
    document.removeEventListener('visibilitychange', onVis);
    if (users === 0) clearTimeout(timer);
  };
}

export const brain = {
  refresh: () => poll(),
  async ask(text: string, speak = true) {
    useBrain.setState({ sending: text.trim() });
    try {
      await call('/brain/ask', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text, speak }) });
    } catch (e) {
      useBrain.setState({ sending: undefined });
      throw e;
    } finally {
      void poll();
    }
  },
  async askAudio(blob: Blob): Promise<string> {
    const out = await call<{ heard: string; accepted?: boolean }>('/brain/ask_audio', { method: 'POST', headers: { 'Content-Type': blob.type || 'audio/webm' }, body: blob });
    if (out.heard) useBrain.setState({ sending: out.heard });
    void poll();
    return out.heard;
  },
  async listen(on: boolean) {
    const status = await call<BrainStatus>('/brain/listen', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on }) });
    useBrain.setState({ status });
  },
  /** End whatever Beni's brain is doing now (turn, move, speech, follow, docking). */
  async stop() {
    const r = await call<{ stopped: boolean; status: BrainStatus }>('/brain/stop', { method: 'POST' });
    useBrain.setState({ status: r.status });
    void poll();
    return r.stopped;
  },
  async reset() {
    const status = await call<BrainStatus>('/brain/reset', { method: 'POST' });
    useBrain.setState({ status });
  },
  settings: () => call<BrainSettingsReply>('/brain/settings'),
  wakeTest: (seconds = 60) =>
    call<WakeTestStatus>('/brain/wake_test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ seconds }) }),
  wakeTestStatus: () => call<WakeTestStatus>('/brain/wake_test'),
  saveSettings: (patch: Partial<BrainSettings>) =>
    call<BrainSettingsReply>('/brain/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch) }),
  say: (text: string, voice?: string) =>
    call('/voice/say', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text, voice }) }),
};

/** A brain photo URL (/api/brain/shots/...) for this app's gateway base. */
export function shotUrl(u: string): string {
  return u.startsWith('/api/') ? `${apiBase()}${u.slice(4)}` : u;
}
