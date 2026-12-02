// App state: one zustand store fed by the shared WebSocket (batched) and REST bootstraps.
import { pushSense } from '../lib/senses';
import { create } from 'zustand';
import { api, authEvents, gateway, AuthError } from '../api';
import type {
  CommandCall,
  CommandInfo,
  CommandOutcome,
  DeviceInfo,
  GatewayEvent,
  Health,
  LinkStatus,
  Schema,
  ServerFrame,
  StreamValue,
  WireMessage,
} from '../api';
import type { WsStatus } from '../api/ws';
import { transport } from '../api/transport';
import { loadPref, savePref } from '../lib/prefs';

export const LIMITS = { events: 1000, messages: 4000, linkHistory: 300, streamHistory: 90, toasts: 4, consoleHistory: 60 };

export interface Toast {
  id: number;
  kind: 'info' | 'ok' | 'warn' | 'error';
  text: string;
  detail?: string;
}

export interface ConfirmRequest {
  path: string;
  title: string;
  body?: string;
  resolve: (ok: boolean) => void;
}

export interface LinkSample {
  ts: number;
  rx: number;
  tx: number;
  video: number;
  rtt?: number;
}

export interface StreamSample {
  ts: number;
  value: unknown;
}

export interface ConsoleEntry {
  id: number;
  ts: number;
  path: string;
  call: CommandCall;
  via: 'rest' | 'ws';
  result: CommandOutcome;
}

export interface AppState {
  ws: WsStatus;
  authExpired: boolean;
  mock: boolean;
  health?: Health;
  healthError?: string;
  link?: LinkStatus;
  linkHistory: LinkSample[];
  device?: DeviceInfo;
  deviceError?: string;
  deviceLoading: boolean;
  streams: Record<string, StreamValue>;
  streamHistory: Record<string, StreamSample[]>;
  streamsLoaded: boolean;
  events: GatewayEvent[];
  messages: WireMessage[];
  messagesSeen: number;
  commands?: CommandInfo[];
  commandsError?: string;
  schema?: Schema;
  schemaError?: string;
  toasts: Toast[];
  confirm?: ConfirmRequest;
  consoleHistory: ConsoleEntry[];
  swUpdate?: () => void;
}

export const useApp = create<AppState>(() => ({
  ws: gateway.status,
  authExpired: false,
  mock: transport.mock,
  linkHistory: [],
  deviceLoading: false,
  streams: {},
  streamHistory: {},
  streamsLoaded: false,
  events: [],
  messages: [],
  messagesSeen: 0,
  toasts: [],
  consoleHistory: loadPref<ConsoleEntry[]>('beni.console.history', []),
}));

const set = useApp.setState;
const get = useApp.getState;

// ---- toasts & confirmation ----------------------------------------------------------------------

let toastId = 1;
export function toast(kind: Toast['kind'], text: string, detail?: string, ms = kind === 'error' ? 6000 : 3000): void {
  const id = toastId++;
  set((s) => ({ toasts: [...s.toasts, { id, kind, text, detail }].slice(-LIMITS.toasts) }));
  setTimeout(() => dismissToast(id), ms);
}

export function dismissToast(id: number): void {
  set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }));
}

/** Typed confirmation for destructive commands; resolves true only if the path was typed. */
export function confirmDestructive(path: string, title?: string, body?: string): Promise<boolean> {
  return new Promise((resolve) => {
    const prev = get().confirm;
    if (prev) prev.resolve(false);
    set({
      confirm: {
        path,
        title: title ?? `Run ${path}?`,
        body,
        resolve: (ok) => {
          set({ confirm: undefined });
          resolve(ok);
        },
      },
    });
  });
}

// ---- commands ---------------------------------------------------------------------------------

export function commandInfo(path: string): CommandInfo | undefined {
  return get().commands?.find((c) => c.path === path);
}

export interface RunOptions {
  label?: string;
  silent?: boolean;
  raw_hex?: string;
  timeout_ms?: number;
  via?: 'rest' | 'ws';
  /** Skip the typed confirmation (the caller already did it). */
  confirmed?: boolean;
  confirmBody?: string;
}

export type RunOutcome = CommandOutcome & { cancelled?: boolean; call: CommandCall };

async function send(path: string, call: CommandCall, via: 'rest' | 'ws' = 'rest'): Promise<CommandOutcome> {
  try {
    if (via === 'ws') {
      const t0 = performance.now();
      const r = await gateway.cmd(path, call);
      return { ...r, path, client_ms: Math.round(performance.now() - t0) };
    }
    return await api.cmd(path, call);
  } catch (e) {
    if (e instanceof AuthError) set({ authExpired: true });
    return { ok: false, path, seq: -1, error: (e as Error).message, client_ms: 0 };
  }
}

/** {fieldName: v} → {"<tag>": v} using the catalogue; undefined if any name is unknown. */
export function toTagKeys(info: CommandInfo | undefined, data: Record<string, unknown>): Record<string, unknown> | undefined {
  if (!info?.fields?.length) return undefined;
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(data)) {
    if (/^\d+$/.test(k)) {
      out[k] = v;
      continue;
    }
    const f = info.fields.find((x) => x.name === k);
    if (!f) return undefined;
    out[String(f.tag)] = v;
  }
  return out;
}

/**
 * Run a command through the gateway. Destructive commands (per /api/commands) ask for the typed
 * confirmation first and carry `confirm: <path>` as the contract requires.
 */
export async function runCommand(path: string, data?: Record<string, unknown>, o: RunOptions = {}): Promise<RunOutcome> {
  const info = commandInfo(path);
  const call: CommandCall = {};
  if (o.raw_hex !== undefined) call.raw_hex = o.raw_hex;
  else if (data !== undefined) call.data = data;
  if (o.timeout_ms) call.timeout_ms = o.timeout_ms;
  if (info?.danger === 'destructive') {
    if (!o.confirmed) {
      const ok = await confirmDestructive(path, o.label ? `${o.label}?` : undefined, o.confirmBody ?? info.notes ?? undefined);
      if (!ok) return { ok: false, path, seq: -1, error: 'Cancelled', cancelled: true, client_ms: 0, call };
    }
    call.confirm = path;
  }
  let result = await send(path, call, o.via);
  // The gateway can run without a decoded schema for a command ("send fields by tag number"):
  // retry once with tag-number keys when every field name is known from the catalogue.
  const tagged = call.data && result.http_status === 400 && /no schema/i.test(result.error ?? '') ? toTagKeys(info, call.data) : undefined;
  if (tagged) {
    call.data = tagged;
    result = await send(path, call, o.via);
  }
  if (!o.silent) {
    const label = o.label ?? path;
    const ms = result.latency_ms ?? result.client_ms;
    if (result.ok) toast('ok', `${label}`, `${path} · ${ms} ms`);
    else toast('error', `${label} failed`, result.error ?? `${path}`);
  }
  return { ...result, call };
}

export function recordConsole(entry: Omit<ConsoleEntry, 'id'>): void {
  set((s) => {
    const next = [{ ...entry, id: Date.now() + Math.random() }, ...s.consoleHistory].slice(0, LIMITS.consoleHistory);
    savePref('beni.console.history', next);
    return { consoleHistory: next };
  });
}

export function clearConsoleHistory(): void {
  savePref('beni.console.history', []);
  set({ consoleHistory: [] });
}

// ---- REST bootstraps --------------------------------------------------------------------------

function handleErr(e: unknown): string {
  if (e instanceof AuthError) set({ authExpired: true });
  return (e as Error).message;
}

export async function refreshHealth(): Promise<void> {
  try {
    set({ health: await api.health(), healthError: undefined });
  } catch (e) {
    set({ healthError: handleErr(e) });
  }
}

export async function refreshDevice(): Promise<void> {
  set({ deviceLoading: true });
  try {
    set({ device: await api.device(), deviceError: undefined, deviceLoading: false });
  } catch (e) {
    set({ deviceError: handleErr(e), deviceLoading: false });
  }
}

export async function refreshState(): Promise<void> {
  try {
    const { streams } = await api.state();
    set((s) => ({ streams: { ...s.streams, ...streams }, streamsLoaded: true }));
  } catch (e) {
    handleErr(e);
  }
}

export async function refreshLink(): Promise<void> {
  try {
    applyLink(await api.link());
  } catch (e) {
    handleErr(e);
  }
}

export async function refreshCatalog(force = false): Promise<void> {
  const s = get();
  if (!s.commands || force) {
    try {
      set({ commands: await api.commands(), commandsError: undefined });
    } catch (e) {
      set({ commandsError: handleErr(e) });
    }
  }
  if (!s.schema || force) {
    try {
      set({ schema: await api.schema(), schemaError: undefined });
    } catch (e) {
      set({ schemaError: handleErr(e) });
    }
  }
}

export async function refreshEvents(): Promise<void> {
  const last = get().events.at(-1)?.ts;
  try {
    const evs = await api.events(last, 300); // the gateway sends ts > since; duplicates are merged away
    if (evs.length) appendEvents(evs);
  } catch (e) {
    handleErr(e);
  }
}

export async function loadRecentMessages(limit = 300): Promise<void> {
  try {
    const msgs = await api.messages(limit);
    set((s) => {
      const seen = new Set(s.messages.map((m) => `${m.ts}|${m.topic}|${m.seq}|${m.dir}`));
      const fresh = msgs.filter((m) => !seen.has(`${m.ts}|${m.topic}|${m.seq}|${m.dir}`));
      const merged = [...fresh, ...s.messages].sort((a, b) => a.ts - b.ts).slice(-LIMITS.messages);
      return { messages: merged };
    });
  } catch (e) {
    handleErr(e);
  }
}

export function clearMessages(): void {
  set({ messages: [], messagesSeen: 0 });
}

export function clearEvents(): void {
  set({ events: [] });
}

// ---- WebSocket feed (batched) -----------------------------------------------------------------

function applyLink(link: LinkStatus): void {
  set((s) => {
    const sample: LinkSample = {
      ts: Date.now(),
      rx: link.ucp?.rx_kbps ?? 0,
      tx: link.ucp?.tx_kbps ?? 0,
      video: link.ucp?.video_kbps ?? 0,
      rtt: link.ucp?.rtt_ms,
    };
    const hist = [...s.linkHistory, sample];
    if (hist.length > LIMITS.linkHistory) hist.splice(0, hist.length - LIMITS.linkHistory);
    return { link, linkHistory: hist };
  });
}

/** Events from REST and the WebSocket overlap on (re)connect: merge without duplicates, in time order. */
function mergeEvents(have: GatewayEvent[], add: GatewayEvent[]): GatewayEvent[] {
  const key = (e: GatewayEvent) => `${e.ts}|${e.source}|${e.message}`;
  const seen = new Set(have.map(key));
  const fresh = add.filter((e) => !seen.has(key(e)) && (seen.add(key(e)), true));
  if (!fresh.length) return have;
  const lastTs = have.at(-1)?.ts ?? -Infinity;
  const next = fresh.every((e) => e.ts >= lastTs) ? have.concat(fresh) : have.concat(fresh).sort((a, b) => a.ts - b.ts);
  if (next.length > LIMITS.events) next.splice(0, next.length - LIMITS.events);
  return next;
}

function appendEvents(evs: GatewayEvent[]): void {
  set((s) => ({ events: mergeEvents(s.events, evs) }));
}

let pendingState: Record<string, StreamValue> = {};
let pendingEvents: GatewayEvent[] = [];
let pendingMessages: WireMessage[] = [];
let flushTimer: ReturnType<typeof setTimeout> | undefined;
const FLUSH_MS = 120;

function scheduleFlush(): void {
  if (flushTimer === undefined) flushTimer = setTimeout(flush, FLUSH_MS);
}

function flush(): void {
  flushTimer = undefined;
  const st = pendingState;
  const evs = pendingEvents;
  const msgs = pendingMessages;
  pendingState = {};
  pendingEvents = [];
  pendingMessages = [];
  set((s) => {
    const out: Partial<AppState> = {};
    const keys = Object.keys(st);
    if (keys.length) {
      out.streams = { ...s.streams, ...st };
      const hist = { ...s.streamHistory };
      for (const k of keys) {
        if (st[k].value === null || st[k].value === undefined || !st[k].ts) continue;
        const prevArr = hist[k];
        if (prevArr && prevArr.at(-1)?.ts === st[k].ts) continue;
        const arr = (prevArr ?? []).concat({ ts: st[k].ts, value: st[k].value });
        if (arr.length > LIMITS.streamHistory) arr.splice(0, arr.length - LIMITS.streamHistory);
        hist[k] = arr;
      }
      out.streamHistory = hist;
    }
    if (evs.length) out.events = mergeEvents(s.events, evs);
    if (msgs.length) {
      const next = s.messages.concat(msgs);
      if (next.length > LIMITS.messages) next.splice(0, next.length - LIMITS.messages);
      out.messages = next;
      out.messagesSeen = s.messagesSeen + msgs.length;
    }
    return out;
  });
}

function onFrame(f: ServerFrame): void {
  switch (f.type) {
    case 'hello':
      applyLink(f.link);
      // A (re)connect: resync what may have been missed.
      void refreshHealth();
      void refreshState();
      void refreshEvents();
      void refreshCatalog();
      if (!get().device) void refreshDevice();
      break;
    case 'link': {
      const prev = get().link?.state;
      applyLink(f.data);
      if (prev && prev !== 'ready' && f.data.state === 'ready') void refreshDevice();
      break;
    }
    case 'state':
      pendingState[f.key ?? f.data.key] = f.data;
      scheduleFlush();
      break;
    case 'event':
      pendingEvents.push(f.data);
      scheduleFlush();
      break;
    case 'message':
      pendingMessages.push(f.data);
      scheduleFlush();
      break;
    case 'sense':
      pushSense(f.data);
      break;
    case 'cmd_result':
      break;
  }
}

let booted = false;

/** Start the WebSocket and the initial REST loads. Idempotent. */
export function boot(): void {
  if (booted) return;
  booted = true;
  set({ mock: transport.mock });
  authEvents.addEventListener('expired', () => set({ authExpired: true }));
  let probed = false;
  gateway.onStatus((ws) => {
    set({ ws });
    // After repeated failures, check whether the proxy wants a login (a WS upgrade can't tell us).
    if (ws.phase === 'closed' && ws.attempt >= 2 && !probed) {
      probed = true;
      void refreshHealth();
    }
    if (ws.phase === 'open') probed = false;
  });
  gateway.onFrame(onFrame);
  gateway.retain('link', 'state', 'events', 'senses');
  gateway.start();
  window.addEventListener('online', () => gateway.reconnectNow());
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') gateway.reconnectNow();
  });
  void refreshHealth();
  void refreshDevice();
  void refreshState();
  void refreshEvents();
  void refreshCatalog();
}

/** Stream value selector helper. */
export function useStream(key: string): StreamValue | undefined {
  return useApp((s) => s.streams[key]);
}

export function useCommandInfo(path: string): CommandInfo | undefined {
  return useApp((s) => s.commands?.find((c) => c.path === path));
}
