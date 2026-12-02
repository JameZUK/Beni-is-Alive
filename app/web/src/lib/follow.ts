// Follow-me via the gateway (beni/follow.py), done the app's way: tracking/ctrl selects the target (box
// centre + id), then mission/request puts Beni in Spotlight (head locks on) or Follow (drives after it).
import { apiBase } from '../api/transport';
import { gatewayFetch } from '../api';

export type FollowMode = 'spotlight' | 'tail' | 'parallel';

export interface FollowStatus {
  mode: FollowMode | null;
  target: number | null;
  tracking: string | number | null;
  tracking_id: number | null;
  scheduler: { mode: number | null; sub_mode: string | number | null; source: number | null };
  follow_state: { track_mode?: string; dist_m?: number; angle_deg?: number; orbit: number; view?: number } | null;
  options?: FollowOptions;
}

/** Carried into every (re)start: dist_m 0 = Beni's default (else 1..5 m); orbit 0 none / 1 cw / 2 ccw. */
export interface FollowOptions {
  dist_m: number;
  angle_deg?: number;
  orbit: number;
  view?: number;
  orbit_speed: number | null;
}

async function call(path: string, body?: unknown): Promise<FollowStatus> {
  const r = await gatewayFetch(`${apiBase()}${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store',
  });
  const j = (await r.json().catch(() => ({}))) as FollowStatus & { detail?: string };
  if (!r.ok) throw new Error(j.detail ?? `HTTP ${r.status}`);
  return j;
}

export const follow = {
  status: () => call('/follow'),
  start: (mode: FollowMode, targetId?: number, opts?: Partial<FollowOptions>) =>
    call('/follow/start', {
      mode,
      ...(targetId !== undefined ? { target_id: targetId } : {}),
      ...(opts
        ? {
            ...(opts.dist_m !== undefined ? { dist_m: opts.dist_m } : {}),
            ...(opts.orbit !== undefined ? { orbit: (['none', 'cw', 'ccw'] as const)[opts.orbit] ?? 'none' } : {}),
            ...(opts.orbit_speed ? { orbit_speed: opts.orbit_speed } : {}),
          }
        : {}),
    }),
  stop: () => call('/follow/stop', {}),
};
