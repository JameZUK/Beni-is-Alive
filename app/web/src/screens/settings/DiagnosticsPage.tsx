// Settings > Diagnostics: one read-only page with what used to need the Lab or a terminal: link health
// (data/vt/perf_data), safety (light level, obstacle avoidance), where the position comes from (Beni's own
// tracking), faults and refusals, what the fault monitor did since power-on (with the harmless start-up glitches
// labelled: gateway beni/bootlog.py), Beni's recording sessions (black-box) and its parameter centre.
import { useEffect, useState } from 'react';
import { apiBase } from '../../api/transport';
import { gatewayFetch } from '../../api';
import { Badge, Card, KV, PageHead } from '../../components/ui';

interface Diag {
  link: { state: string; error: string | null; established_at?: number | null } | null;
  perf: Record<string, number>;
  safety: { avoidance: { flags: number | null; on: boolean; requested: boolean; braking: boolean } | null; lux: number | null };
  pose: { source: string | null; age_s: number | null; corrected_m: number; disagreed: number; error: string | null } | null;
  faults: { active: { code: string; title: string; detail: string }[]; prompts: { code: string; title: string; age_ms: number }[] } | null;
  battery: number | null;
  sorties: { id: string; start: string; duration: string; size_mb: string; crash: boolean }[] | null;
  params: Record<string, string> | null;
  errors?: Record<string, string>;
}

interface BootFault {
  code: string;
  name: string;
  title: string;
  detail: string;
  asserts: number;
  sounds: string[];
  first_s: number | null;
  cleared_s: number | null;
  active: boolean;
  startup_glitch: boolean;
  label?: string;
  explanation?: string;
  later?: { at_s: number | null; lasted_s: number | null }[];
}
interface BootLog {
  available: boolean;
  reason?: string;
  booted?: string;
  uptime_s?: number | null;
  faults?: BootFault[];
}

function BootCard() {
  const [b, setB] = useState<BootLog | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () =>
      gatewayFetch(`${apiBase()}/faults/boot`, { cache: 'no-store' })
        .then((r) => (r.ok ? r.json() : null))
        .then((j: BootLog | null) => alive && j && setB(j))
        .catch(() => undefined);
    void load();
    const id = setInterval(load, 30000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);
  const up = b?.uptime_s;
  return (
    <Card title="Since Beni started" sub={b?.booted ? `Powered on ${b.booted.replace('T', ' ').slice(0, 19)} (Beni’s clock)${up != null ? ` · ${up < 3600 ? `${Math.round(up / 60)} min` : `${(up / 3600).toFixed(1)} h`} ago` : ''}` : 'Beni’s own fault log for this power-on'}>
      {!b ? (
        <p className="small dim">Loading…</p>
      ) : !b.available ? (
        <p className="small dim">{b.reason ?? 'Not available.'}</p>
      ) : !b.faults?.length ? (
        <p className="small dim">No faults since power-on.</p>
      ) : (
        <ul className="stack-sm" style={{ listStyle: 'none', padding: 0, margin: 0 }}>
          {b.faults.map((f) => (
            <li key={f.code} className="small">
              <div className="row wrap" style={{ gap: 6 }}>
                <strong>{f.startup_glitch ? f.label : f.title}</strong>
                {f.startup_glitch ? <Badge kind="ok">harmless</Badge> : f.active ? <Badge kind="warn">active</Badge> : <Badge>cleared</Badge>}
                <span className="xs faint">{f.code}</span>
              </div>
              <div className="xs dim">
                {f.startup_glitch ? f.explanation : f.detail} {f.asserts > 1 ? `Raised ${f.asserts}×` : 'Raised'} at {f.first_s ?? '?'} s
                {f.cleared_s != null && !f.active ? `, cleared at ${f.cleared_s} s` : ''}
                {f.sounds.length ? `; Beni played its ${f.sounds[0]}${f.sounds.length > 1 ? ` ${f.sounds.length}×` : ''}` : ''}.
                {f.later?.length ? ` Also raised later: ${f.later.map((l) => `at ${l.at_s ?? '?'} s${l.lasted_s != null ? ` for ${l.lasted_s} s` : ''}`).join(', ')}.` : ''}
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

const KEY_PARAMS: [string, string][] = [
  ['md_control.speed_unlock.total_mileage_m', 'Total distance driven (m)'],
  ['md_control.speed_unlock.unlocked_max_speed', 'Top speed unlocked (m/s)'],
  ['md_function.manual.max_speed', 'Top speed setting (m/s)'],
  ['md_function.camera.ego_enabled', 'Own personality'],
  ['function.nav_level', 'Navigation level'],
  ['camera.record_profile_id', 'Video mode (profile)'],
  ['camera.zoom_data', 'Zoom (x10)'],
  ['audio.robot_volume_millibel', 'Volume (mB)'],
];

export default function DiagnosticsPage() {
  const [d, setD] = useState<Diag | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  useEffect(() => {
    let alive = true;
    const load = () =>
      gatewayFetch(`${apiBase()}/diag`, { cache: 'no-store' })
        .then(async (r) => {
          const j = (await r.json()) as Diag & { detail?: string };
          if (!r.ok) throw new Error(j.detail ?? `HTTP ${r.status}`);
          if (alive) {
            setD(j);
            setErr(null);
          }
        })
        .catch((e: Error) => alive && setErr(e.message));
    void load();
    const id = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);
  const p = d?.perf ?? {};
  const av = d?.safety.avoidance;
  const findParam = (suffix: string) => Object.entries(d?.params ?? {}).find(([k]) => k === suffix || k.endsWith(suffix.split('.').slice(-1)[0]))?.[1];
  return (
    <div className="stack">
      <PageHead title="Diagnostics" sub="How Beni and its link are doing, read straight from the robot. Nothing here changes anything." />
      {d && err && (
        <p className="small warn" role="alert">
          Not up to date: the last refresh failed ({err}). What you see below is from before.
        </p>
      )}
      {!d ? (
        <p className="small dim">{err ? `Couldn’t load: ${err}` : 'Loading…'}</p>
      ) : (
        <div className="grid-2">
          <div className="stack">
            <Card title="Link">
              <KV
                items={[
                  ['State', d.link?.state ?? '—'],
                  ['Video', p.fps !== undefined ? `${p.fps} fps · mode ${p.videoTransMode ?? '?'}` : '—'],
                  ['To Beni / from Beni', p.txThroughput !== undefined ? `${p.txThroughput} / ${p.rxThroughput} kbit/s` : '—'],
                  ['Heartbeats', p.hbPs !== undefined ? `${p.hbPs} /s` : '—'],
                  ['Video delay', p.videoDelay ? `${p.videoDelay} ms` : '—'],
                  ['Battery', d.battery != null ? `${d.battery} %` : '—'],
                ]}
              />
            </Card>
            <Card title="Safety">
              <KV
                items={[
                  ['Obstacle avoidance', av ? (av.on ? (av.braking ? 'on, braking' : 'on') : av.requested ? 'requested but OFF' : 'off') : '—'],
                  ['Light', d.safety.lux != null ? `${d.safety.lux} lux${d.safety.lux < 15 ? ' (too dark: avoidance needs 15)' : ''}` : '—'],
                ]}
              />
            </Card>
            <Card title="Position">
              <KV
                items={[
                  ['Source', d.pose?.source === 'camera' ? 'Beni’s camera tracking' : d.pose?.source === 'wheels' ? 'Beni’s wheel odometry' : 'gateway dead reckoning'],
                  ['Corrections so far', d.pose ? `${d.pose.corrected_m} m` : '—'],
                  ['Sources disagreed', d.pose ? String(d.pose.disagreed) : '—'],
                  ...(d.pose?.error ? [['Reader', d.pose.error] as [string, string]] : []),
                ]}
              />
            </Card>
            <BootCard />
            <Card title="Faults">
              {d.faults?.active.length || d.faults?.prompts.length ? (
                <ul className="stack-sm" style={{ listStyle: "none", padding: 0, margin: 0 }}>
                  {d.faults.active.map((f) => (
                    <li key={f.code} className="small">
                      <strong>{f.title}</strong> <span className="xs faint">{f.code}</span>
                    </li>
                  ))}
                  {d.faults.prompts.map((f) => (
                    <li key={`${f.code}${f.age_ms}`} className="small dim">
                      Refused: {f.title} ({Math.round(f.age_ms / 1000)} s ago)
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="small dim">None right now.</p>
              )}
            </Card>
          </div>
          <div className="stack">
            <Card title="Beni’s settings" sub="From its parameter centre (cached 5 min)">
              {d.params ? (
                <>
                  <KV items={KEY_PARAMS.map(([k, label]) => [label, findParam(k) ?? '—'] as [string, string])} />
                  <button type="button" className="btn small ghost" onClick={() => setShowAll((v) => !v)}>
                    {showAll ? 'Hide' : 'Show'} all {Object.keys(d.params).length}
                  </button>
                  {showAll && (
                    <KV items={Object.entries(d.params).sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => [k, String(v)] as [string, string])} />
                  )}
                </>
              ) : (
                <p className="small dim">{d.errors?.params ?? 'Unavailable'}</p>
              )}
            </Card>
            <Card title="Sessions" sub="One per Beni power-on, from its black box">
              {d.sorties ? (
                <KV items={d.sorties.slice(0, 10).map((s) => [`${s.start?.replace('T', ' ').slice(0, 16)}${s.crash ? ' ⚠' : ''}`, `${s.duration} · ${s.size_mb} MB`] as [string, string])} />
              ) : (
                <p className="small dim">{d.errors?.sorties ?? 'Unavailable'}</p>
              )}
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
