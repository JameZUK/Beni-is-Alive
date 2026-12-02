import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SocketLike } from './transport';
import { backoffDelay, GatewaySocket } from './ws';

class FakeSocket implements SocketLike {
  static all: FakeSocket[] = [];
  readyState = 0;
  sent: unknown[] = [];
  onopen: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  constructor(public url: string) {
    FakeSocket.all.push(this);
  }
  send(data: string) {
    this.sent.push(JSON.parse(data));
  }
  close(code = 1000, reason = '') {
    this.serverClose(code, reason);
  }
  // test helpers
  open() {
    this.readyState = 1;
    this.onopen?.({} as Event);
  }
  frame(f: unknown) {
    this.onmessage?.({ data: JSON.stringify(f) } as MessageEvent);
  }
  serverClose(code = 1006, reason = '') {
    this.readyState = 3;
    this.onclose?.({ code, reason } as CloseEvent);
  }
}

const hello = { type: 'hello', version: '1', mode: 'sim', link: { state: 'ready' } };

describe('GatewaySocket', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    FakeSocket.all = [];
  });
  afterEach(() => vi.useRealTimers());

  const make = () =>
    new GatewaySocket({ url: 'ws://test/api/ws', createSocket: (u) => new FakeSocket(u), minDelayMs: 500, maxDelayMs: 8000, factor: 2, jitter: 0, random: () => 0.5 });

  it('computes capped exponential backoff with jitter', () => {
    const o = { minDelayMs: 500, maxDelayMs: 8000, factor: 2, jitter: 0.25 };
    expect(backoffDelay(0, o, 0.5)).toBe(500);
    expect(backoffDelay(3, o, 0.5)).toBe(4000);
    expect(backoffDelay(10, o, 0.5)).toBe(8000);
    expect(backoffDelay(3, o, 1)).toBe(5000);
    expect(backoffDelay(3, o, 0)).toBe(3000);
  });

  it('reconnects with growing delays and resets the backoff after hello', () => {
    const gw = make();
    const phases: string[] = [];
    gw.onStatus((s) => phases.push(s.phase));
    gw.start();
    expect(FakeSocket.all).toHaveLength(1);

    FakeSocket.all[0].serverClose();
    expect(gw.status.phase).toBe('closed');
    expect(gw.status.attempt).toBe(1);
    vi.advanceTimersByTime(499);
    expect(FakeSocket.all).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(FakeSocket.all).toHaveLength(2);

    FakeSocket.all[1].serverClose();
    expect(gw.status.attempt).toBe(2);
    vi.advanceTimersByTime(999);
    expect(FakeSocket.all).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(FakeSocket.all).toHaveLength(3);

    FakeSocket.all[2].open();
    FakeSocket.all[2].frame(hello);
    expect(gw.status.phase).toBe('open');
    expect(gw.status.attempt).toBe(0);
    expect(gw.status.hello).toEqual({ version: '1', mode: 'sim' });

    FakeSocket.all[2].serverClose();
    vi.advanceTimersByTime(500);
    expect(FakeSocket.all).toHaveLength(4);
    expect(phases).toContain('connecting');
    gw.stop();
  });

  it('replays ref-counted subscriptions on every (re)connect', () => {
    const gw = make();
    const releaseA = gw.retain('link', 'state');
    gw.start();
    FakeSocket.all[0].open();
    expect(FakeSocket.all[0].sent).toEqual([{ type: 'subscribe', channels: ['link', 'state'] }]);

    const releaseMsgs = gw.retain('messages');
    const releaseMsgs2 = gw.retain('messages');
    expect(FakeSocket.all[0].sent.at(-1)).toEqual({ type: 'subscribe', channels: ['messages'] });
    expect(FakeSocket.all[0].sent).toHaveLength(2); // second retain is ref-counted only

    releaseMsgs();
    expect(FakeSocket.all[0].sent).toHaveLength(2);
    releaseMsgs2();
    expect(FakeSocket.all[0].sent.at(-1)).toEqual({ type: 'unsubscribe', channels: ['messages'] });

    FakeSocket.all[0].serverClose();
    vi.advanceTimersByTime(500);
    FakeSocket.all[1].open();
    expect(FakeSocket.all[1].sent).toEqual([{ type: 'subscribe', channels: ['link', 'state'] }]);
    releaseA();
    gw.stop();
  });

  it('resolves cmd() from cmd_result and fails pending commands when the socket drops', async () => {
    const gw = make();
    gw.start();
    FakeSocket.all[0].open();
    FakeSocket.all[0].frame(hello);
    const p = gw.cmd('common/get_version', { data: {} });
    const sent = FakeSocket.all[0].sent.at(-1) as { type: string; id: string; path: string };
    expect(sent).toMatchObject({ type: 'cmd', path: 'common/get_version', data: {} });
    FakeSocket.all[0].frame({ type: 'cmd_result', id: sent.id, data: { ok: true, path: 'common/get_version', seq: 3 } });
    await expect(p).resolves.toMatchObject({ ok: true, seq: 3 });

    const p2 = gw.cmd('common/ping', {});
    FakeSocket.all[0].serverClose();
    await expect(p2).resolves.toMatchObject({ ok: false, path: 'common/ping', error: 'WebSocket closed' });
    gw.stop();
  });

  it('reconnectNow() skips the wait; stop() prevents further reconnects', () => {
    const gw = make();
    gw.start();
    FakeSocket.all[0].serverClose();
    gw.reconnectNow();
    expect(FakeSocket.all).toHaveLength(2);
    gw.stop();
    expect(gw.status.phase).toBe('idle');
    vi.advanceTimersByTime(60_000);
    expect(FakeSocket.all).toHaveLength(2);
  });

  it('reconnects an open socket that has gone quiet, but not one that keeps getting frames', () => {
    let t = 0;
    const gw = new GatewaySocket({ url: 'ws://test/api/ws', createSocket: (u) => new FakeSocket(u), minDelayMs: 500, jitter: 0, now: () => t, idleTimeoutMs: 15000 });
    gw.start();
    FakeSocket.all[0].open();
    FakeSocket.all[0].frame(hello);
    for (let k = 0; k < 10; k++) {                       // pings every 5 s: stays connected
      t += 5000;
      FakeSocket.all[0].frame({ type: 'ping', ts: t });
      vi.advanceTimersByTime(5000);
    }
    expect(FakeSocket.all.length).toBe(1);
    t += 16000;                                           // then silence
    vi.advanceTimersByTime(2000);
    expect(gw.status.phase).not.toBe('open');
    vi.advanceTimersByTime(1000);
    expect(FakeSocket.all.length).toBe(2);                // a fresh socket
    gw.stop();
  });
});
