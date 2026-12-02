import { AuthError, createApiClient } from './client';
import { transport } from './transport';
import { GatewaySocket } from './ws';

/** Fired when the front proxy wants a fresh login. */
export const authEvents = new EventTarget();

export const api = createApiClient({
  onAuthError: () => authEvents.dispatchEvent(new Event('expired')),
});

/** transport.fetch with the API client's login checks, for the modules that call the gateway directly
 *  (brain, follow, parameters, soundboard, gallery...). Authelia's portal is on the same origin, so an expired
 *  session used to come back as a 200 login page, read as an empty success: "stop following" did nothing and
 *  said it had. Now it raises AuthError and the app asks for a fresh login. */
export async function gatewayFetch(url: string, init: RequestInit = {}): Promise<Response> {
  const r = await transport.fetch(url, { credentials: 'same-origin', redirect: 'manual', ...init });
  const ctype = r.headers?.get?.('content-type') ?? '';
  if (r.type === 'opaqueredirect' || r.status === 401 || (r.status >= 300 && r.status < 400) || r.redirected || (r.ok && ctype.includes('text/html'))) {
    authEvents.dispatchEvent(new Event('expired'));
    throw new AuthError(r.status);
  }
  return r;
}

/** The single shared WebSocket. */
export const gateway = new GatewaySocket();

export * from './types';
export { ApiError, AuthError, NetworkError, type CommandOutcome } from './client';
