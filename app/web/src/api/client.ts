// REST client for the gateway API v1 (docs/api_contract.md). Relative URLs only.
import { apiBase, transport, type FetchLike } from './transport';
import type {
  FirmwareJob,
  FirmwarePackage,
  FirmwareStatus,
  CommandCall,
  CommandInfo,
  CommandResult,
  DeviceInfo,
  CameraSummary,
  DriveStatus,
  EgoStatus,
  SenseBinding,
  SenseCapture,
  SenseEvent,
  SensesStatus,
  GatewayConfig,
  GatewayEvent,
  Health,
  LinkStatus,
  OdometryStatus,
  Schema,
  StreamValue,
  WireMessage,
} from './types';

export class ApiError extends Error {
  readonly status: number;
  readonly body: unknown;
  constructor(message: string, status: number, body?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.body = body;
  }
}

/** The front proxy (Authelia) wants a fresh login: the request was redirected or refused. */
export class AuthError extends ApiError {
  constructor(status: number) {
    super('Your sign-in has expired. Reload to sign in again.', status);
    this.name = 'AuthError';
  }
}

/** The gateway (or the whole server) could not be reached. */
export class NetworkError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'NetworkError';
  }
}

/** A command result plus what the browser measured. */
export type CommandOutcome = CommandResult & { client_ms: number; http_status?: number };

export interface ApiClientOptions {
  base?: string | (() => string);
  fetch?: FetchLike;
  timeoutMs?: number;
  onAuthError?: (err: AuthError) => void;
  now?: () => number;
}

interface RequestOpts {
  body?: unknown;
  /** Raw bytes for the body (sent as application/octet-stream). */
  bytes?: Blob | ArrayBuffer;
  timeoutMs?: number;
  raw?: boolean;
}

/** Path segments are encoded one by one so `status/robot/status` stays a path. */
export function encodePath(path: string): string {
  return path
    .split('/')
    .filter((s) => s.length > 0)
    .map(encodeURIComponent)
    .join('/');
}

function errorMessage(body: unknown, fallback: string): string {
  if (body && typeof body === 'object') {
    const b = body as Record<string, unknown>;
    if (typeof b.error === 'string') return b.error;
    if (typeof b.detail === 'string') return b.detail;
    if (typeof b.message === 'string') return b.message;
  }
  if (typeof body === 'string' && body.length > 0 && body.length < 300) return body;
  return fallback;
}

export function filenameFromDisposition(cd: string | null, fallback: string): string {
  const m = (cd ?? '').match(/filename\*?=(?:UTF-8'')?"?([^";]+)"?/i);
  return m ? decodeURIComponent(m[1]) : fallback;
}

export function createApiClient(opts: ApiClientOptions = {}) {
  const base = () => (typeof opts.base === 'function' ? opts.base() : (opts.base ?? apiBase()));
  const doFetch: FetchLike = (i, init) => (opts.fetch ?? transport.fetch)(i, init);
  const defaultTimeout = opts.timeoutMs ?? 15000;
  const now = opts.now ?? (() => performance.now());

  async function send(method: string, path: string, o: RequestOpts = {}): Promise<Response> {
    const ctrl = new AbortController();
    const timeout = o.timeoutMs ?? defaultTimeout;
    const timer = setTimeout(() => ctrl.abort(), timeout);
    let res: Response;
    try {
      res = await doFetch(base() + path, {
        method,
        headers: {
          Accept: o.raw ? '*/*' : 'application/json',
          ...(o.bytes !== undefined ? { 'Content-Type': 'application/octet-stream' } : o.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        },
        body: o.bytes !== undefined ? o.bytes : o.body !== undefined ? JSON.stringify(o.body) : undefined,
        credentials: 'same-origin',
        // Authelia answers an expired session with a redirect to its portal (another origin);
        // following it would surface as an opaque CORS failure, so stop and detect it instead.
        redirect: 'manual',
        signal: ctrl.signal,
      });
    } catch (e) {
      const aborted = ctrl.signal.aborted;
      throw new NetworkError(aborted ? `Timed out after ${timeout} ms` : `Gateway unreachable (${(e as Error).message})`);
    } finally {
      clearTimeout(timer);
    }
    if (res.type === 'opaqueredirect' || res.status === 401 || (res.status >= 300 && res.status < 400)) {
      const err = new AuthError(res.status);
      opts.onAuthError?.(err);
      throw err;
    }
    const ctype = res.headers.get('content-type') ?? '';
    if (!o.raw && res.ok && ctype.includes('text/html')) {
      // A login page served in place of JSON.
      const err = new AuthError(res.status);
      opts.onAuthError?.(err);
      throw err;
    }
    return res;
  }

  async function parse(res: Response): Promise<unknown> {
    const text = await res.text();
    if (!text) return undefined;
    try {
      return JSON.parse(text);
    } catch {
      return text;
    }
  }

  async function json<T>(method: string, path: string, o: RequestOpts = {}): Promise<T> {
    const res = await send(method, path, o);
    const body = await parse(res);
    if (!res.ok) throw new ApiError(errorMessage(body, `HTTP ${res.status}`), res.status, body);
    return body as T;
  }

  return {
    health: () => json<Health>('GET', '/health'),
    link: () => json<LinkStatus>('GET', '/link'),
    reconnect: () => json<{ ok: boolean }>('POST', '/link/reconnect', { body: {} }),
    device: () => json<DeviceInfo>('GET', '/device'),
    state: () => json<{ streams: Record<string, StreamValue> }>('GET', '/state'),
    stateKey: (key: string) => json<StreamValue>('GET', `/state/${encodePath(key)}`),
    schema: () => json<Schema>('GET', '/schema'),
    commands: () => json<CommandInfo[]>('GET', '/commands'),
    events: (since?: number, limit?: number) => {
      const q = new URLSearchParams();
      if (since !== undefined) q.set('since', String(since));
      if (limit !== undefined) q.set('limit', String(limit));
      const qs = q.toString();
      return json<GatewayEvent[]>('GET', `/events${qs ? `?${qs}` : ''}`);
    },
    messages: (limit?: number, topic?: string) => {
      const q = new URLSearchParams();
      if (limit !== undefined) q.set('limit', String(limit));
      if (topic) q.set('topic', topic);
      const qs = q.toString();
      return json<WireMessage[]>('GET', `/messages${qs ? `?${qs}` : ''}`);
    },
    config: () => json<GatewayConfig>('GET', '/config'),
    drive: () => json<DriveStatus>('GET', '/drive'),
    driveEngage: () => json<DriveStatus>('POST', '/drive/engage', { body: {} }),
    driveArm: (cap: number, client?: string) => json<DriveStatus>('POST', '/drive/arm', { body: { confirm: 'drive', cap, client } }),
    driveDisarm: () => json<DriveStatus>('POST', '/drive/disarm', { body: {} }),
    driveEstop: () => json<DriveStatus>('POST', '/drive/estop', { body: {} }),
    driveGear: (gear: number) => json<DriveStatus>('POST', '/drive/gear', { body: { gear } }),
    driveStunt: (action: string, client?: string) => json<DriveStatus>('POST', '/drive/stunt', { body: { action, client, confirm: 'stunt' } }),
    driveStop: () => json<DriveStatus>('POST', '/drive/stop', { body: {} }),
    driveTakeover: (client: string) => json<DriveStatus>('POST', '/drive/takeover', { body: { client } }),
    driveOmni: (on: boolean) => json<{ omni: boolean }>('POST', '/drive/omni', { body: { on } }),
    driveAvoidance: (on: boolean) => json<DriveStatus>('POST', '/drive/avoidance', { body: { on } }),
    robotMute: (on: boolean) => json<{ muted: boolean }>('POST', '/settings/mute', { body: { on } }),
    driveHeight: (cm: number) => json<DriveStatus>('POST', '/drive/height', { body: { cm } }),
    places: (sinceRev?: number) => json<OdometryStatus>('GET', sinceRev === undefined ? '/places' : `/places?since_rev=${sinceRev}`),
    camera: () => json<CameraSummary>('GET', '/camera'),
    cameraSet: (body: { profile_id?: number; zoom?: number; eis_level?: number; highlight?: boolean; raw?: boolean }) =>
      json<{ ok: boolean; camera: CameraSummary }>('POST', '/camera', { body }),
    senses: () => json<SensesStatus>('GET', '/senses'),
    sensesUpdate: (body: { settings?: Partial<SensesStatus['settings']>; bindings?: Record<string, SenseBinding> }) =>
      json<SensesStatus>('POST', '/senses/settings', { body }),
    sensesLabel: (raw: number, name: string) => json<SensesStatus>('POST', '/senses/label', { body: { raw, name } }),
    sensesName: (key: string, name: string) => json<SensesStatus>('POST', '/senses/name', { body: { key, name } }),
    sensesCapture: (name: string, seconds = 3) => json<SenseCapture>('POST', '/senses/capture', { body: { name, seconds } }),
    sensesTest: (key: string) => json<SenseEvent>('POST', '/senses/test', { body: { key } }),
    ego: () => json<EgoStatus>('GET', '/ego'),
    egoSet: (enabled: boolean) => json<EgoStatus>('POST', '/ego', { body: { enabled } }),
    egoStand: (minutes: number) => json<EgoStatus>('POST', '/ego/stand', { body: { minutes } }),
    placesEdit: (action: 'remember' | 'forget' | 'here_is' | 'reset' | 'clear_seen' | 'clear_obstacles', name = '') => json<OdometryStatus>('POST', '/places', { body: { action, name } }),
    // the gateway answers these when Beni has arrived / finished looking round: allow for a long drive
    // Beni drives there by itself in the background: progress and the result are in places().nav
    placesGo: (name: string, anyway = false) => json<{ ok: boolean; started: boolean; places: OdometryStatus }>('POST', '/places/go', { body: { name, anyway } }),
    placesGoPoint: (x: number, y: number, anyway = false) => json<{ ok: boolean; started: boolean; places: OdometryStatus }>('POST', '/places/go', { body: { x, y, anyway } }),
    firmware: (refresh = false) => json<FirmwareStatus>('GET', `/firmware${refresh ? '?refresh=1' : ''}`, { timeoutMs: 45000 }),
    firmwareUploadChunk: (name: string, offset: number, total: number, chunk: Blob) =>
      json<{ received: number; total: number; done: boolean; package?: FirmwarePackage }>('POST', `/firmware/packages/upload?${new URLSearchParams({ name, offset: String(offset), total: String(total) })}`, { bytes: chunk, timeoutMs: 180000 }),
    firmwareDelete: (name: string) => json<{ ok: boolean; packages: FirmwarePackage[] }>('DELETE', `/firmware/packages/${encodeURIComponent(name)}?confirm=${encodeURIComponent(name)}`),
    firmwareStage: (pkg: string) => json<FirmwareJob>('POST', '/firmware/stage', { body: { package: pkg }, timeoutMs: 30000 }),
    firmwareInstall: (confirm: string) => json<FirmwareJob>('POST', '/firmware/install', { body: { confirm }, timeoutMs: 30000 }),
    firmwareCancel: () => json<FirmwareJob>('POST', '/firmware/cancel', { body: {} }),
    firmwareClear: () => json<{ ok: boolean }>('POST', '/firmware/clear', { body: {} }),
    placesWalls: () => json<{ ok: boolean; started: boolean; places: OdometryStatus }>('POST', '/places/walls'),
    placesExplore: (anyway = false) => json<{ ok: boolean; started: boolean; places: OdometryStatus }>('POST', '/places/explore', { body: { anyway } }),
    placesScan: (wide = true) => json<{ ok: boolean; result: string; places: OdometryStatus }>('POST', '/places/scan', { body: { wide }, timeoutMs: 120000 }),
    putConfig: (partial: GatewayConfig) => json<{ ok: boolean }>('PUT', '/config', { body: partial }),

    /**
     * Run a command. Always resolves (HTTP and network failures become `ok:false` results) so UI
     * code can render the outcome uniformly; only an expired login rejects (AuthError).
     */
    async cmd(path: string, call: CommandCall = {}): Promise<CommandOutcome> {
      const [group, ...rest] = path.split('/');
      const name = rest.join('/');
      const started = now();
      const timeoutMs = (call.timeout_ms ?? 30000) + 5000;
      try {
        const res = await send('POST', `/cmd/${encodePath(group)}/${encodePath(name)}`, { body: call, timeoutMs });
        const body = await parse(res);
        const client_ms = Math.round(now() - started);
        if (body && typeof body === 'object' && 'ok' in body) {
          return { ...(body as CommandResult), path, client_ms, http_status: res.status };
        }
        return {
          ok: false,
          path,
          seq: -1,
          error: errorMessage(body, `HTTP ${res.status}`),
          client_ms,
          http_status: res.status,
        };
      } catch (e) {
        if (e instanceof AuthError) throw e;
        return { ok: false, path, seq: -1, error: (e as Error).message, client_ms: Math.round(now() - started) };
      }
    },

    /** GET /api/debug/bundle as a Blob + a filename (from Content-Disposition when present). */
    async debugBundle(): Promise<{ blob: Blob; filename: string }> {
      const res = await send('GET', '/debug/bundle', { raw: true, timeoutMs: 60000 });
      if (!res.ok) throw new ApiError(`Debug bundle failed: HTTP ${res.status}`, res.status);
      const stamp = new Date().toISOString().replace(/[:.]/g, '-');
      const filename = filenameFromDisposition(res.headers.get('content-disposition'), `beni-debug-${stamp}.zip`);
      return { blob: await res.blob(), filename };
    },
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;
