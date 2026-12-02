// Beni's function-layer parameters (parameter/query · parameter/update, modeType 1) through the gateway's raw
// command route. Ids and rules: re_work/media/fw/BEHAVIOURS.md §7 (1 top speed m/s, 2 turn rate deg/s 30..250,
// 3 power response 1..3, 5 Ego 0/2, 17 stick low-pass alpha 0.01..1, 18 direct reverse 0/1). Kept on Beni.
import { apiBase } from '../api/transport';
import { gatewayFetch } from '../api';

export async function paramCall(name: 'query' | 'update', data: Record<string, unknown>): Promise<Record<string, unknown>> {
  const r = await gatewayFetch(`${apiBase()}/cmd/parameter/${name}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ data, timeout_ms: 3000 }),
  });
  const j = (await r.json().catch(() => ({}))) as { ok?: boolean; error?: string; detail?: string; response?: Record<string, unknown> };
  if (!r.ok || !j.ok) throw new Error(j.error ?? j.detail ?? `HTTP ${r.status}`);
  return j.response ?? {};
}

export async function getParam(id: number): Promise<number | null> {
  const r = await paramCall('query', { modeType: 1, paramId: id });
  return Number(r.retCode ?? 0) === 0 ? Number(r.paramValue ?? 0) : null;
}

/** Write a parameter and read it back; throws if Beni refuses (retCode 1 bad value, 2 not now, 3 not saved). */
export async function setParam(id: number, value: number): Promise<number | null> {
  const r = await paramCall('update', { modeType: 1, paramId: id, paramValue: value });
  const rc = Number(r.retCode ?? 0);
  if (rc !== 0) throw new Error(rc === 1 ? 'Beni says that value is out of range' : rc === 2 ? 'Beni can’t change that right now' : `Beni refused (retCode ${rc})`);
  return getParam(id);
}
