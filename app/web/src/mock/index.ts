// Mock mode: replaces fetch('/api/…') and the /api/ws WebSocket with an in-browser fake gateway.
// Enabled by VITE_MOCK=1 (npm run dev:mock). Debug hooks on window.__beniMock:
//   .dropSocket()        close the WebSocket (watch the reconnect banner)
//   .gatewayDown(true)   make REST + WS fail until called with false
//   .linkError()         put the Beni link into "error" for a few seconds
//   .leftStanding()      Beni up with no drive session standing it (what an AI turn or a reconnect can leave)
import { setTransport, type SocketLike } from '../api/transport';
import type { Channel, ClientFrame, ServerFrame } from '../api/types';
import testCard from './data/testcard.jpg';
import { MockBeni, type MockClient } from './server';

const CONNECTING = 0;
const OPEN = 1;
const CLOSED = 3;

class MockSocket implements SocketLike {
  readyState = CONNECTING;
  onopen: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  private client?: MockClient;

  constructor(private readonly beni: MockBeni) {
    setTimeout(() => {
      if (this.readyState !== CONNECTING) return;
      if (beni.gatewayDown) {
        this.onerror?.(new Event('error'));
        this.finish(1006, '');
        return;
      }
      this.readyState = OPEN;
      this.client = { channels: new Set<Channel>(), push: (f) => this.deliver(f) };
      beni.clients.add(this.client);
      sockets.add(this);
      this.onopen?.(new Event('open'));
      this.deliver(beni.hello());
    }, 120);
  }

  private deliver(f: ServerFrame) {
    if (this.readyState !== OPEN) return;
    // async like a real socket
    queueMicrotask(() => this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(f) })));
  }

  send(data: string): void {
    if (this.readyState !== OPEN || !this.client) throw new Error('mock socket not open');
    let f: ClientFrame;
    try {
      f = JSON.parse(data) as ClientFrame;
    } catch {
      return;
    }
    void this.beni.onClientFrame(this.client, f);
  }

  close(code = 1000, reason = ''): void {
    if (this.readyState === CLOSED) return;
    setTimeout(() => this.finish(code, reason), 10);
  }

  finish(code: number, reason: string) {
    if (this.readyState === CLOSED) return;
    this.readyState = CLOSED;
    if (this.client) this.beni.clients.delete(this.client);
    sockets.delete(this);
    this.onclose?.(new CloseEvent('close', { code, reason, wasClean: code === 1000 }));
  }
}

const sockets = new Set<MockSocket>();

export function installMock(): MockBeni {
  const beni = new MockBeni();
  const realFetch = globalThis.fetch.bind(globalThis);

  setTransport({
    mock: true,
    createSocket: () => new MockSocket(beni),
    fetch: async (input, init) => {
      const url = new URL(input, location.href);
      if (!url.pathname.startsWith('/api')) return realFetch(input, init);
      await new Promise((r) => setTimeout(r, 15 + Math.random() * 45));
      if (beni.gatewayDown) throw new TypeError('Failed to fetch (mock gateway down)');
      if (url.pathname === '/api/snapshot.jpg') {
        // What the gateway simulator serves (beni/snapshot.py test_pattern: ffmpeg's testsrc2): no camera here.
        const card = await realFetch(testCard);
        return new Response(await card.blob(), { status: 200, headers: { 'content-type': 'image/jpeg', 'x-beni-mode': 'sim', 'x-beni-age-ms': '0' } });
      }
      let body: unknown;
      if (typeof init?.body === 'string' && init.body) {
        try {
          body = JSON.parse(init.body);
        } catch {
          body = undefined;
        }
      }
      else if (init?.body instanceof Blob) body = { __bytes: init.body.size }; // chunked uploads: only the size matters
      const r = await beni.handle((init?.method ?? 'GET').toUpperCase(), url.pathname, url.searchParams, body);
      const headers = r.headers ?? { 'content-type': 'application/json' };
      const payload = r.raw ? new Blob([r.raw.slice().buffer as ArrayBuffer]) : JSON.stringify(r.body);
      return new Response(payload, { status: r.status, headers });
    },
  });

  (window as unknown as { __beniMock: unknown }).__beniMock = {
    beni,
    dropSocket: () => sockets.forEach((s) => s.finish(1006, 'mock: dropped')),
    gatewayDown: (down = true) => {
      beni.gatewayDown = down;
      if (down) sockets.forEach((s) => s.finish(1006, 'mock: gateway down'));
    },
    linkError: () => beni.linkError(),
    leftStanding: (on = true) => {
      beni.strayUp = on;
    },
  };
  console.info('%cBeni Local mock mode', 'color:#ff7a45;font-weight:bold', '— in-browser fake gateway. window.__beniMock has debug hooks.');
  return beni;
}
