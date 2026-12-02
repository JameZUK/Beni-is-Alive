// Follow-me on the Drive screen, in one place: the people Beni's tracker sees are drawn on the video (tap one to
// pick them), and an always-visible Off / Watch / Follow / Side bar under the video sets the mode. Watch = Spotlight (the
// camera stays on them, Beni stays put); Follow / Side make Beni drive after them, so they need Beni standing:
// the panel offers a hold-to-stand right there. Status ("Following #3", "Lost #3") comes from Beni.
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import type { Box } from '../lib/derive';
import { CLIENT_ID, useDriveSession } from '../lib/driveSession';
import { follow, type FollowMode, type FollowOptions, type FollowStatus } from '../lib/follow';
import { loadPref, savePref } from '../lib/prefs';
import { HoldButton } from './HoldButton';
import { Icon, type IconName } from './Icon';

type TMode = 'off' | FollowMode;

const MODES: { id: TMode; label: string; icon: IconName; drives: boolean; hint: string }[] = [
  { id: 'off', label: 'Off', icon: 'x', drives: false, hint: 'Not tracking anyone' },
  { id: 'spotlight', label: 'Watch', icon: 'eye', drives: false, hint: 'The camera stays on them; Beni stays put' },
  { id: 'tail', label: 'Follow', icon: 'tracking', drives: true, hint: 'Beni drives after them' },
  { id: 'parallel', label: 'Side', icon: 'drive', drives: true, hint: 'Beni drives alongside them' },
];

function modeOf(st: FollowStatus | null): TMode {
  if (!st) return 'off';
  if (st.mode) return st.mode;
  if (st.scheduler?.sub_mode === 'spotlight') return 'spotlight';
  if (st.scheduler?.sub_mode === 'follow') return 'tail';
  return 'off';
}

export function useFollowCtl(boxes: Box[], fresh: boolean) {
  const { status: drive } = useDriveSession();
  const [st, setSt] = useState<FollowStatus | null>(null);
  const [busy, setBusy] = useState<TMode | 'pick' | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [standFor, setStandFor] = useState<FollowMode | null>(null);
  const [opts, setOpts] = useState<FollowOptions>(() => ({ dist_m: 0, orbit: 0, orbit_speed: null, ...loadPref<Partial<FollowOptions>>('beni.follow.opts', {}) }));
  const msgTimer = useRef<ReturnType<typeof setTimeout>>(undefined);

  const say = (m: string | null) => {
    setMsg(m);
    clearTimeout(msgTimer.current);
    if (m) msgTimer.current = setTimeout(() => setMsg(null), 6000);
  };
  const refresh = useCallback(async () => {
    try {
      setSt(await follow.status());
    } catch {
      /* gateway restarting: keep the last state */
    }
  }, []);
  useEffect(() => {
    void refresh();
    const t = setInterval(() => document.visibilityState === 'visible' && void refresh(), 1500);
    return () => clearInterval(t);
  }, [refresh]);

  const mode = modeOf(st);
  const trackedId = st?.tracking_id ?? null;
  const lost = st?.tracking === 'lost';
  const standing = drive?.state === 'armed' || drive?.robot_state === 3;

  const start = async (m: FollowMode, id?: number, o: FollowOptions = opts) => {
    setBusy(id !== undefined && m === mode ? 'pick' : m);
    say(null);
    try {
      setSt(await follow.start(m, id ?? trackedId ?? undefined, o));
    } catch (e) {
      say((e as Error).message);
    }
    setBusy(null);
  };
  const choose = async (m: TMode) => {
    setStandFor(null);
    if (m === 'off') {
      setBusy('off');
      try {
        setSt(await follow.stop());
      } catch (e) {
        say((e as Error).message);
      }
      setBusy(null);
      return;
    }
    if (!boxes.length && trackedId === null) {
      say('No one in view. Point Beni at someone first.');
      return;
    }
    if ((MODES.find((x) => x.id === m)?.drives || opts.orbit) && !standing) {
      setStandFor(m); // ask to stand first, right here
      return;
    }
    await start(m);
  };
  // Cancel (or leaving the screen) during the stand-up must stop it from then starting Follow
  const standRun = useRef(0);
  useEffect(() => () => void (standRun.current += 1), []);
  const standAndGo = async () => {
    const m = standFor;
    if (!m) return;
    const run = ++standRun.current;
    setBusy(m);
    try {
      await api.driveArm(1, CLIENT_ID);
      for (let i = 0; i < 40 && run === standRun.current; i += 1) {
        // up to ~10 s to stand (robotState 3), then a moment for the stand-up sway to settle
        await new Promise((r) => setTimeout(r, 250));
        if ((await api.drive().catch(() => null))?.robot_state === 3) break;
      }
      await new Promise((r) => setTimeout(r, 800));
      if (run !== standRun.current) return; // cancelled meanwhile
      setStandFor(null);
      await start(m);
    } catch (e) {
      say((e as Error).message);
    }
    setBusy(null);
  };
  const tapBox = (b: Box) => {
    const id = Number(b.id);
    void start(mode === 'off' ? 'spotlight' : (mode as FollowMode), id);
  };

  const status = (() => {
    if (busy && busy !== 'off') return busy === 'pick' ? 'Switching…' : 'Locking on…';
    const verb = mode === 'spotlight' ? 'Watching' : mode === 'parallel' ? 'Alongside' : 'Following';
    if (mode !== 'off' && trackedId !== null) return lost ? `Lost #${trackedId}, looking…` : `${verb} #${trackedId}`;
    if (mode !== 'off' && st?.target != null) return `${verb} #${st.target}: waiting for Beni to lock on…`;
    if (!fresh || !boxes.length) return 'No one in view';
    return boxes.length === 1 ? 'Tap the person to watch them' : `Tap someone to watch them (${boxes.length} in view)`;
  })();

  /** Change a follow option; while tracking, Beni gets it straight away (circling needs Beni standing). */
  const setOpt = async (patch: Partial<FollowOptions>) => {
    const o = { ...opts, ...patch };
    setOpts(o);
    savePref('beni.follow.opts', o);
    if (mode === 'off') return;
    if (o.orbit && !standing) {
      setStandFor(mode as FollowMode);
      return;
    }
    await start(mode as FollowMode, undefined, o);
  };

  /** Cancel the "stand up first" step, including a stand-up already under way (then it doesn't start Follow). */
  const cancelStand = () => {
    standRun.current += 1;
    setStandFor(null);
    setBusy(null);
  };
  return { mode, trackedId, lost, busy, msg, status, standFor, setStandFor, cancelStand, choose, standAndGo, tapBox, boxes, fresh, opts, setOpt };
}

export type FollowCtl = ReturnType<typeof useFollowCtl>;

/** The people Beni's tracker sees, drawn on the video. Tap one to watch them (or switch who is followed). */
export function TrackBoxes({ ctl }: { ctl: FollowCtl }) {
  const { boxes, fresh, trackedId, mode, lost, tapBox } = ctl;
  if (!fresh || !boxes.length) return null;
  const isOn = (b: Box) => trackedId !== null && Number(b.id) === trackedId && mode !== 'off';
  return (
    <>
      <svg className="liveview-targets track-boxes" viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
        {boxes.map((b) => (
          <rect
            key={b.id}
            className={`tbox ${isOn(b) ? 'on' : ''} ${isOn(b) && lost ? 'lost' : ''}`}
            x={b.x}
            y={b.y}
            width={b.w}
            height={b.h}
            rx="0.012"
            vectorEffect="non-scaling-stroke"
          />
        ))}
      </svg>
      {boxes.map((b) => (
        // the hit area is the whole box (a button over it), the label sits on its top edge
        <button
          key={`h${b.id}`}
          type="button"
          className={`tbox-hit ${isOn(b) ? 'on' : ''}`}
          style={{ left: `${b.x * 100}%`, top: `${b.y * 100}%`, width: `${b.w * 100}%`, height: `${b.h * 100}%` }}
          aria-label={isOn(b) ? `Tracking person #${b.id}` : `Track person #${b.id}`}
          onClick={() => tapBox(b)}
        >
          <span className="tbox-label">{isOn(b) ? (mode === 'spotlight' ? '◎ Watching' : mode === 'parallel' ? '⇉ Alongside' : '➜ Following') : b.label === 'dog' ? '+ Track dog' : '+ Track'}</span>
        </button>
      ))}
    </>
  );
}

const DISTANCES = [
  { value: '0', label: 'Auto' },
  { value: '1.5', label: '1.5 m' },
  { value: '2.5', label: '2.5 m' },
  { value: '4', label: '4 m' },
];
const ORBIT = [
  { value: '0', label: 'No circling' },
  { value: '1', label: '↻ Circle' },
  { value: '2', label: '↺ Circle' },
];
const SPEEDS = [
  { value: '0', label: 'Normal' },
  { value: '0.3', label: 'Slow' },
  { value: '0.8', label: 'Fast' },
];

/** How Beni follows: distance (Follow / Side), circling round the person (any mode; Beni drives) and how fast. */
export function TrackOptions({ ctl }: { ctl: FollowCtl }) {
  const { mode, opts, setOpt, busy } = ctl;
  const chips = (label: string, options: { value: string; label: string }[], value: string, on: (v: string) => void) => (
    <div className="track-opt" role="radiogroup" aria-label={label}>
      <span className="xs dim">{label}</span>
      {options.map((o) => (
        <button key={o.value} type="button" role="radio" aria-checked={value === o.value} className={`chip ${value === o.value ? 'on' : ''}`} disabled={!!busy} onClick={() => on(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  );
  return (
    <div className="track-opts">
      {(mode === 'tail' || mode === 'parallel') && chips('Distance', DISTANCES, String(opts.dist_m), (v) => void setOpt({ dist_m: Number(v) }))}
      {chips('Circle', ORBIT, String(opts.orbit), (v) => void setOpt({ orbit: Number(v) }))}
      {opts.orbit !== 0 && chips('Speed', SPEEDS, String(opts.orbit_speed ?? 0), (v) => void setOpt({ orbit_speed: Number(v) || null }))}
    </div>
  );
}

/** Off / Watch / Follow / Side and what Beni is doing, in one slim bar under the video. */
export function TrackBar({ ctl }: { ctl: FollowCtl }) {
  const { mode, busy, msg, status, standFor, cancelStand, choose, standAndGo, lost } = ctl;
  return (
    <div className="track-bar" role="group" aria-label="Follow me">
      <div className="track-modes" role="radiogroup" aria-label="Follow mode">
        {MODES.map((m) => (
          <button
            key={m.id}
            type="button"
            role="radio"
            aria-checked={mode === m.id}
            className={`track-mode ${mode === m.id ? 'on' : ''} ${busy === m.id ? 'busy' : ''}`}
            title={m.hint}
            disabled={!!busy}
            onClick={() => void choose(m.id)}
          >
            <Icon name={m.icon} size={16} />
            <span>{m.label}</span>
          </button>
        ))}
      </div>
      <div className={`track-status ${lost ? 'lost' : ''} ${msg ? 'err' : ''}`} aria-live="polite">
        {standFor ? (
          <span className="track-stand">
            <span>Beni must stand first</span>
            <HoldButton className="btn small primary" onHeld={() => void standAndGo()} disabled={!!busy}>
              Hold to stand
            </HoldButton>
            <button
              type="button"
              className="btn small ghost"
              onClick={cancelStand}
            >
              Cancel
            </button>
          </span>
        ) : (
          (msg ?? status)
        )}
      </div>
    </div>
  );
}
