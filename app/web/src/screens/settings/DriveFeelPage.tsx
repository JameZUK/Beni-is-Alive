// Settings > Drive feel: how Beni responds to the stick, kept on the robot (parameter/update modeType 1, the
// official app's control settings; re_work/media/fw/BEHAVIOURS.md §7). Top speed lives on the Drive screen.
import { useEffect, useRef, useState } from 'react';
import { Card, ChipGroup, PageHead, Slider, SwitchRow } from '../../components/ui';
import { getParam, setParam } from '../../lib/params';
import { loadPref, savePref } from '../../lib/prefs';
import { STICK_EXPO_KEY } from '../../lib/stick';
import { useApp } from '../../store';

const TURN = 2;
const RESPONSE = 3;
const SMOOTH = 17;
const REVERSE = 18;
const DEFAULTS: Record<number, number> = { [TURN]: 90, [SMOOTH]: 0.025, [REVERSE]: 0 };

// stick smoothing is a low-pass alpha 0.01 (smooth) .. 1 (direct): shown on a log scale, 0..100
const toSlider = (a: number) => Math.round(((Math.log10(Math.max(0.01, Math.min(1, a))) + 2) / 2) * 100);
const fromSlider = (u: number) => Math.round(10 ** (-2 + (2 * u) / 100) * 1000) / 1000;

// On-screen stick response UI mapping: expo 1 (direct/linear) .. 3 (gentle). Key + curve live in lib/stick.
const expoToU = (e: number) => Math.round(((3 - Math.max(1, Math.min(3, e))) / 2) * 100);
const uToExpo = (u: number) => Math.round((3 - (u / 100) * 2) * 10) / 10;

export default function DriveFeelPage() {
  const ready = useApp((s) => s.link?.state === 'ready');
  const [vals, setVals] = useState<Record<number, number | null>>({});
  const [draft, setDraft] = useState<Record<number, number>>({});
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [stickExpo, setStickExpo] = useState(() => loadPref(STICK_EXPO_KEY, 1.8));
  const timers = useRef<Record<number, ReturnType<typeof setTimeout>>>({});
  useEffect(() => {
    if (!ready) return;
    (async () => {
      const out: Record<number, number | null> = {};
      for (const id of [TURN, RESPONSE, SMOOTH, REVERSE]) out[id] = await getParam(id).catch(() => null);
      setVals(out);
    })().catch((e: Error) => setErr(e.message));
  }, [ready]);
  const write = async (id: number, v: number) => {
    setBusy(true);
    setErr(null);
    try {
      const back = await setParam(id, v);
      setVals((o) => ({ ...o, [id]: back }));
      setDraft((d) => {
        const n = { ...d };
        delete n[id];
        return n;
      });
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  };
  const later = (id: number, v: number) => {
    setDraft((d) => ({ ...d, [id]: v }));
    clearTimeout(timers.current[id]);
    timers.current[id] = setTimeout(() => void write(id, v), 500);
  };
  const v = (id: number) => draft[id] ?? vals[id] ?? null;
  const loaded = Object.keys(vals).length > 0;
  return (
    <div className="stack">
      <PageHead title="Drive feel" sub="How Beni answers the stick, for you and for the brain. Saved on Beni itself, like the official app’s control settings." />
      <Card title="On-screen sticks (this device)">
        <div className="stack">
          <Slider
            label="Stick response"
            value={expoToU(stickExpo)}
            min={0}
            max={100}
            step={5}
            onChange={(u) => {
              const e = uToExpo(u);
              setStickExpo(e);
              savePref(STICK_EXPO_KEY, e);
            }}
            format={(u) => (u < 35 ? 'gentle' : u > 70 ? 'direct' : 'balanced')}
          />
          <p className="xs faint">Gentler = more fine control near centre; direct = closer to 1:1. Saved on this device — re-open the Drive screen to apply.</p>
        </div>
      </Card>
      {!ready ? (
        <p className="small dim">Beni isn’t connected.</p>
      ) : !loaded ? (
        <p className="small dim">{err ? `Couldn’t read Beni’s settings: ${err}` : 'Reading Beni’s settings…'}</p>
      ) : (
        <>
          <Card title="Turning">
            <div className="stack">
              {v(TURN) !== null && (
                <Slider label="Top turn rate" value={Math.round(v(TURN) ?? 90)} min={30} max={250} step={10} disabled={busy} onChange={(x) => later(TURN, x)} format={(x) => `${x}°/s${x === 90 ? ' (default)' : ''}`} />
              )}
              <SwitchRow
                title="Pull back to reverse"
                sub="Pulling the stick back drives Beni backwards instead of turning it round (the official app’s “direct reverse”)."
                checked={(v(REVERSE) ?? 0) >= 0.5}
                disabled={busy || v(REVERSE) === null}
                onChange={(on) => void write(REVERSE, on ? 1 : 0)}
              />
            </div>
          </Card>
          <Card title="Response">
            <div className="stack">
              <ChipGroup
                label="How hard Beni accelerates"
                options={[
                  { value: 1, label: 'Gentle' },
                  { value: 2, label: 'Normal' },
                  { value: 3, label: 'Punchy' },
                ]}
                value={v(RESPONSE) || undefined}
                disabled={busy || v(RESPONSE) === null}
                onChange={(x) => void write(RESPONSE, x)}
              />
              {!v(RESPONSE) && <p className="xs faint">Beni hasn’t had this set yet (it uses its own default).</p>}
              {v(SMOOTH) !== null && (
                <Slider
                  label="Stick smoothing"
                  value={toSlider(v(SMOOTH) ?? 0.025)}
                  min={0}
                  max={100}
                  step={5}
                  disabled={busy}
                  onChange={(u) => later(SMOOTH, fromSlider(u))}
                  format={(u) => `${u < 30 ? 'smooth' : u > 70 ? 'direct' : 'balanced'} (α ${fromSlider(u)})`}
                />
              )}
            </div>
          </Card>
          <div className="row" style={{ gap: 8 }}>
            <button
              type="button"
              className="btn small"
              disabled={busy}
              onClick={async () => {
                for (const [id, x] of Object.entries(DEFAULTS)) await write(Number(id), x);
              }}
            >
              Back to Beni’s defaults
            </button>
          </div>
          {err && (
            <p className="xs" style={{ color: 'var(--danger)' }}>
              {err}
            </p>
          )}
        </>
      )}
    </div>
  );
}
