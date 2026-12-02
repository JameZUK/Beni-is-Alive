// One WebSocket to /api/ws with auto-reconnect (exponential backoff + jitter), ref-counted channel
// subscriptions that are replayed on every reconnect, and request/response for `cmd` frames.
import { transport, wsUrl, type SocketFactory, type SocketLike } from './transport';
import type { Channel, ClientFrame, CommandCall, CommandResult, ServerFrame } from './types';

export type WsPhase = 'idle' | 'connecting' | 'open' | 'closed';

export interface WsStatus {
  phase: WsPhase;
  /** Consecutive failed attempts since the last successful hello. */
  attempt: number;
  /** When the next reconnect fires (ms since epoch), while `closed`. */
  nextRetryAt?: number;
  lastError?: string;
  connectedAt?: number;
  /** Set once the server's hello arrived on the current socket. */
  hello?: { version: string; mode: string };
}

export interface GatewaySocketOptions {
  url?: string | (() => string);
  createSocket?: SocketFactory;
  minDelayMs?: number;
  maxDelayMs?: number;
  factor?: number;
  /** 0..1, fraction of the delay randomised either way. */
  jitter?: number;
  random?: () => number;
  now?: () => number;
  cmdTimeoutMs?: number;
  /** Reconnect when an open socket brings nothing for this long (the gateway pings every 5 s); 0 = never. */
  idleTimeoutMs?: number;
}

const OPEN = 1;
/** More than this queued in the socket = the network has stalled (about half a second of stick frames). */
const STALE_BUFFER_BYTES = 2048;

/** Backoff for attempt n (0-based): min * factor^n, capped, then ± jitter. Exported for tests. */
export function backoffDelay(attempt: number, o: Required<Pick<GatewaySocketOptions, 'minDelayMs' | 'maxDelayMs' | 'factor' | 'jitter'>>, rnd: number): number {
  const base = Math.min(o.maxDelayMs, o.minDelayMs * Math.pow(o.factor, attempt));
  const spread = base * o.jitter * (rnd * 2 - 1);
  return Math.max(o.minDelayMs / 2, Math.round(base + spread));
}

export class GatewaySocket {
  private readonly opts: Required<Omit<GatewaySocketOptions, 'url' | 'createSocket'>>;
  private readonly url: () => string;
  private readonly factory: () => SocketFactory;
  private sock?: SocketLike;
  private retryTimer?: ReturnType<typeof setTimeout>;
  private stopped = true;
  private readonly refs = new Map<Channel, number>();
  private readonly frameListeners = new Set<(f: ServerFrame) => void>();
  private readonly statusListeners = new Set<(s: WsStatus) => void>();
  private readonly pending = new Map<string, { path: string; resolve: (r: CommandResult) => void; timer: ReturnType<typeof setTimeout> }>();
  private nextId = 1;
  private lastRx = 0;
  private watchdog?: ReturnType<typeof setInterval>;
  status: WsStatus = { phase: 'idle', attempt: 0 };

  constructor(o: GatewaySocketOptions = {}) {
    this.opts = {
      minDelayMs: o.minDelayMs ?? 500,
      maxDelayMs: o.maxDelayMs ?? 5000, // the gateway is on the LAN: get back quickly after a restart
      factor: o.factor ?? 2,
      jitter: o.jitter ?? 0.25,
      random: o.random ?? Math.random,
      now: o.now ?? Date.now,
      cmdTimeoutMs: o.cmdTimeoutMs ?? 30000,
      idleTimeoutMs: o.idleTimeoutMs ?? 15000,
    };
    const u = o.url;
    this.url = typeof u === 'function' ? u : () => u ?? wsUrl();
    this.factory = () => o.createSocket ?? transport.createSocket;
  }

  // ---- lifecycle --------------------------------------------------------------------------------

  start(): void {
    if (!this.stopped) return;
    this.stopped = false;
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    this.clearRetry();
    if (this.watchdog !== undefined) clearInterval(this.watchdog);
    this.watchdog = undefined;
    const s = this.sock;
    this.sock = undefined;
    if (s) {
      s.onopen = s.onmessage = s.onerror = s.onclose = null;
      try {
        s.close(1000, 'client stop');
      } catch {
        /* ignore */
      }
    }
    this.failPending('socket stopped');
    this.setStatus({ phase: 'idle', attempt: 0 });
  }

  /** Skip the backoff wait (e.g. the browser came back online or the tab became visible). */
  reconnectNow(): void {
    if (this.stopped) return;
    if (this.status.phase === 'open' || this.status.phase === 'connecting') return;
    this.clearRetry();
    this.connect();
  }

  /** Force-drop the current socket and reconnect (debug). */
  bounce(): void {
    if (this.sock) this.sock.close(4000, 'client bounce');
  }

  // ---- subscriptions ----------------------------------------------------------------------------

  /** Ref-counted subscribe; returns the matching release function. */
  retain(...channels: Channel[]): () => void {
    const added: Channel[] = [];
    for (const ch of channels) {
      const n = this.refs.get(ch) ?? 0;
      this.refs.set(ch, n + 1);
      if (n === 0) added.push(ch);
    }
    if (added.length) this.sendFrame({ type: 'subscribe', channels: added });
    let released = false;
    return () => {
      if (released) return;
      released = true;
      const removed: Channel[] = [];
      for (const ch of channels) {
        const n = (this.refs.get(ch) ?? 1) - 1;
        if (n <= 0) {
          this.refs.delete(ch);
          removed.push(ch);
        } else this.refs.set(ch, n);
      }
      if (removed.length) this.sendFrame({ type: 'unsubscribe', channels: removed });
    };
  }

  subscribedChannels(): Channel[] {
    return [...this.refs.keys()];
  }

  onFrame(fn: (f: ServerFrame) => void): () => void {
    this.frameListeners.add(fn);
    return () => this.frameListeners.delete(fn);
  }

  onStatus(fn: (s: WsStatus) => void): () => void {
    this.statusListeners.add(fn);
    fn(this.status);
    return () => this.statusListeners.delete(fn);
  }

  // ---- commands over the socket -----------------------------------------------------------------

  cmd(path: string, call: CommandCall = {}): Promise<CommandResult> {
    const id = `c${this.nextId++}`;
    return new Promise((resolve) => {
      if (!this.isOpen()) {
        resolve({ ok: false, path, seq: -1, error: 'WebSocket not connected' });
        return;
      }
      const timeout = (call.timeout_ms ?? this.opts.cmdTimeoutMs) + 5000;
      const timer = setTimeout(() => {
        this.pending.delete(id);
        resolve({ ok: false, path, seq: -1, error: `No cmd_result within ${timeout} ms` });
      }, timeout);
      this.pending.set(id, { path, resolve, timer });
      this.sendFrame({ type: 'cmd', id, path, ...call });
    });
  }

  /** High-rate drive input / engage keep-alive. Not queued or replayed: stale stick input must never
   *  reach Beni late (the gateway's dead-man treats silence as 'stop'). */
  drive(f: { engage?: boolean; client?: string; axes?: Record<string, number> }): void {
    // a stalled network queues frames in the socket and delivers them late in a burst: drop stick input
    // while the buffer is backed up (Beni's dead-man stops it meanwhile, which is right)
    if (f.axes && (this.sock?.bufferedAmount ?? 0) > STALE_BUFFER_BYTES) return;
    this.sendFrame({ type: 'drive', ...f });
  }

  /** Phone motion for the tilt games (gateway games.feed_input -> game/player_input). Not queued either. */
  gameInput(f: { acc: number[]; gyro: number[]; att: number[]; period_us: number }): void {
    if ((this.sock?.bufferedAmount ?? 0) > STALE_BUFFER_BYTES) return;
    this.sendFrame({ type: 'game_input', ...f });
  }

  isOpen(): boolean {
    return !!this.sock && this.sock.readyState === OPEN && this.status.phase === 'open';
  }

  // ---- internals --------------------------------------------------------------------------------

  private connect(): void {
    if (this.stopped) return;
    this.setStatus({ ...this.status, phase: 'connecting', nextRetryAt: undefined, hello: undefined });
    let s: SocketLike;
    try {
      s = this.factory()(this.url());
    } catch (e) {
      this.status.lastError = (e as Error).message;
      this.scheduleRetry();
      return;
    }
    this.sock = s;
    s.onopen = () => {
      if (this.sock !== s) return;
      this.lastRx = this.opts.now();
      this.startWatchdog();
      this.setStatus({ ...this.status, phase: 'open', connectedAt: this.opts.now(), lastError: undefined });
      const chans = this.subscribedChannels();
      if (chans.length) this.sendFrame({ type: 'subscribe', channels: chans });
    };
    s.onmessage = (ev: MessageEvent) => {
      if (this.sock !== s) return;
      this.lastRx = this.opts.now();
      let frame: ServerFrame;
      try {
        frame = JSON.parse(typeof ev.data === 'string' ? ev.data : String(ev.data)) as ServerFrame;
      } catch {
        return;
      }
      if (!frame || typeof frame !== 'object' || typeof (frame as { type?: unknown }).type !== 'string') return;
      if (frame.type === 'hello') {
        // A healthy session: reset the backoff.
        this.setStatus({ ...this.status, attempt: 0, hello: { version: frame.version, mode: frame.mode } });
      } else if (frame.type === 'cmd_result') {
        const p = this.pending.get(frame.id);
        if (p) {
          clearTimeout(p.timer);
          this.pending.delete(frame.id);
          p.resolve(frame.data);
        }
      }
      for (const fn of this.frameListeners) {
        try {
          fn(frame);
        } catch (e) {
          console.error('ws listener failed', e);
        }
      }
    };
    s.onerror = () => {
      if (this.sock !== s) return;
      this.status.lastError = 'WebSocket error';
    };
    s.onclose = (ev: CloseEvent) => {
      if (this.sock !== s) return;
      this.sock = undefined;
      const why = ev.reason || (ev.code && ev.code !== 1000 ? `closed (${ev.code})` : this.status.lastError) || 'closed';
      this.status.lastError = why;
      this.failPending('WebSocket closed');
      if (!this.stopped) this.scheduleRetry();
    };
  }

  /** A socket can look open through a network stall (the browser only notices much later): if nothing at all
   *  arrives for idleTimeoutMs, reconnect, so the banner tells the truth and commands don't hang. */
  private startWatchdog(): void {
    if (this.watchdog !== undefined || !this.opts.idleTimeoutMs) return;
    this.watchdog = setInterval(() => {
      if (!this.sock || this.status.phase !== 'open') return;
      if (this.opts.now() - this.lastRx > this.opts.idleTimeoutMs) {
        this.status.lastError = `no data from the gateway for ${Math.round(this.opts.idleTimeoutMs / 1000)} s`;
        this.bounce();
      }
    }, 2000);
  }

  private scheduleRetry(): void {
    this.clearRetry();
    const delay = backoffDelay(this.status.attempt, this.opts, this.opts.random());
    const attempt = this.status.attempt + 1;
    this.setStatus({ ...this.status, phase: 'closed', attempt, nextRetryAt: this.opts.now() + delay, hello: undefined });
    this.retryTimer = setTimeout(() => {
      this.retryTimer = undefined;
      this.connect();
    }, delay);
  }

  private clearRetry(): void {
    if (this.retryTimer !== undefined) clearTimeout(this.retryTimer);
    this.retryTimer = undefined;
  }

  private failPending(error: string): void {
    for (const [id, p] of this.pending) {
      clearTimeout(p.timer);
      p.resolve({ ok: false, path: p.path, seq: -1, error });
      this.pending.delete(id);
    }
  }

  private sendFrame(f: ClientFrame): void {
    if (!this.sock || this.sock.readyState !== OPEN) return; // replayed on (re)connect
    try {
      this.sock.send(JSON.stringify(f));
    } catch {
      /* the close handler deals with it */
    }
  }

  private setStatus(s: WsStatus): void {
    this.status = s;
    for (const fn of this.statusListeners) fn(s);
  }
}
