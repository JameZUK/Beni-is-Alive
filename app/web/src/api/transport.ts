// The two I/O primitives the API layer uses. Mock mode swaps them for in-browser fakes, tests swap
// them for stubs; nothing else in the app touches fetch() or WebSocket directly.

/** The subset of the browser WebSocket the client uses. */
export interface SocketLike {
  /** Bytes queued but not yet sent (browsers); a stalled network makes it grow. */
  readonly bufferedAmount?: number;
  readonly readyState: number;
  onopen: ((ev: Event) => void) | null;
  onclose: ((ev: CloseEvent) => void) | null;
  onmessage: ((ev: MessageEvent) => void) | null;
  onerror: ((ev: Event) => void) | null;
  send(data: string): void;
  close(code?: number, reason?: string): void;
}

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;
export type SocketFactory = (url: string) => SocketLike;

export const transport: { fetch: FetchLike; createSocket: SocketFactory; mock: boolean } = {
  fetch: (input, init) => globalThis.fetch(input, init),
  createSocket: (url) => new WebSocket(url) as unknown as SocketLike,
  mock: false,
};

export function setTransport(t: Partial<typeof transport>): void {
  Object.assign(transport, t);
}

/** Relative API base. Deployed at the site root behind nginx, so this is `/api`. */
export function apiBase(): string {
  const base = (import.meta.env?.BASE_URL as string | undefined) ?? '/';
  return base.replace(/\/$/, '') + '/api';
}

/** ws(s)://<host>/api/ws derived from the page location. */
export function wsUrl(loc: { protocol: string; host: string } = globalThis.location): string {
  const proto = loc.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${loc.host}${apiBase()}/ws`;
}
