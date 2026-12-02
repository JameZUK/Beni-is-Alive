import { describe, expect, it, vi } from 'vitest';
import { AuthError, createApiClient, encodePath, filenameFromDisposition, NetworkError } from './client';

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json', ...headers } });
}

describe('api client', () => {
  it('uses relative /api URLs and encodes path segments separately', async () => {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => jsonResponse({ key: "status/robot/status" }));
    const api = createApiClient({ base: '/api', fetch });
    await api.stateKey('status/robot/status');
    expect(fetch).toHaveBeenCalledWith('/api/state/status/robot/status', expect.objectContaining({ method: 'GET', redirect: 'manual' }));
    expect(encodePath('a b/c')).toBe('a%20b/c');
  });

  it('builds events/messages query strings', async () => {
    const fetch = vi.fn(async (_url: string, _init?: RequestInit) => jsonResponse([]));
    const api = createApiClient({ base: '/api', fetch });
    await api.events(123, 50);
    await api.messages(10, 'camera');
    expect(fetch.mock.calls[0][0]).toBe('/api/events?since=123&limit=50');
    expect(fetch.mock.calls[1][0]).toBe('/api/messages?limit=10&topic=camera');
  });

  it('posts commands to /api/cmd/{group}/{name} and returns the CommandResult', async () => {
    const fetch = vi.fn(async (_url: string, init?: RequestInit) => {
      expect(JSON.parse(String(init?.body))).toEqual({ data: { action: 1 }, confirm: 'system/factory_reset' });
      return jsonResponse({ ok: true, path: 'system/factory_reset', seq: 7, latency_ms: 40, response: { retCode: 0 } });
    });
    const api = createApiClient({ base: '/api', fetch, now: () => 0 });
    const r = await api.cmd('system/factory_reset', { data: { action: 1 }, confirm: 'system/factory_reset' });
    expect(fetch.mock.calls[0][0]).toBe('/api/cmd/system/factory_reset');
    expect(r).toMatchObject({ ok: true, seq: 7, latency_ms: 40, http_status: 200 });
  });

  it('turns HTTP errors without a CommandResult into ok:false (FastAPI {detail})', async () => {
    const fetch = vi.fn(async () => jsonResponse({ detail: "destructive command: repeat the path in 'confirm' to proceed" }, 409));
    const api = createApiClient({ base: '/api', fetch });
    const r = await api.cmd('system/factory_reset', {});
    expect(r.ok).toBe(false);
    expect(r.http_status).toBe(409);
    expect(r.error).toMatch(/confirm/);
  });

  it('never throws from cmd() on network failure', async () => {
    const fetch = vi.fn(async () => {
      throw new TypeError('Failed to fetch');
    });
    const api = createApiClient({ base: '/api', fetch });
    const r = await api.cmd('common/ping', {});
    expect(r.ok).toBe(false);
    expect(r.error).toMatch(/unreachable/i);
  });

  it('rejects REST reads with NetworkError when unreachable', async () => {
    const api = createApiClient({
      base: '/api',
      fetch: async () => {
        throw new TypeError('Failed to fetch');
      },
    });
    await expect(api.health()).rejects.toBeInstanceOf(NetworkError);
  });

  it('detects an Authelia redirect / login page as AuthError and notifies', async () => {
    const onAuthError = vi.fn();
    const redirect = { type: 'opaqueredirect', status: 0, ok: false, headers: new Headers() } as unknown as Response;
    const api = createApiClient({ base: '/api', fetch: async () => redirect, onAuthError });
    await expect(api.device()).rejects.toBeInstanceOf(AuthError);
    const html = createApiClient({ base: '/api', fetch: async () => new Response('<html>login</html>', { status: 200, headers: { 'content-type': 'text/html' } }), onAuthError });
    await expect(html.link()).rejects.toBeInstanceOf(AuthError);
    await expect(html.cmd('common/ping')).rejects.toBeInstanceOf(AuthError);
    expect(onAuthError).toHaveBeenCalledTimes(3);
  });

  it('parses the debug bundle filename from Content-Disposition', () => {
    expect(filenameFromDisposition('attachment; filename="beni-debug-1794871493.zip"', 'x.zip')).toBe('beni-debug-1794871493.zip');
    expect(filenameFromDisposition(null, 'fallback.zip')).toBe('fallback.zip');
  });
});
