// Other ways to drive than the on-screen sticks: tilt the phone (like the official app's "IMU tilt control"), or
// a game controller (lib/gamepad.ts mapping). Both feed the same drive session as the joystick, so the gateway's
// dead-man, speed cap and obstacle rules apply unchanged.
import { useEffect, useRef, useState } from 'react';
import { api, type DriveStatus } from '../api';
import { CLIENT_ID, driveSession } from '../lib/driveSession';
import { PadMapper, readPad, type PadAction } from '../lib/gamepad';
import { motionSupported, requestMotionPermission, tiltToAxes, watchOrientation, type Orientation } from '../lib/motion';
import { shapeDriveAxes, stickExpo } from '../lib/stick';
import { loadPref, savePref } from '../lib/prefs';
import { ChipGroup } from './ui';

export type InputMode = 'sticks' | 'tilt' | 'pad';

export function useInputMode(): [InputMode, (m: InputMode) => void] {
  const [m, setM] = useState<InputMode>(() => loadPref<InputMode>('beni.drive.input', 'sticks'));
  return [
    m,
    (v) => {
      setM(v);
      savePref('beni.drive.input', v);
    },
  ];
}

export function InputModePicker({ mode, onChange }: { mode: InputMode; onChange: (m: InputMode) => void }) {
  return (
    <ChipGroup
      label="Control"
      value={mode}
      onChange={onChange}
      options={[
        { value: 'sticks' as InputMode, label: 'Sticks' },
        ...(motionSupported() ? [{ value: 'tilt' as InputMode, label: 'Tilt phone' }] : []),
        { value: 'pad' as InputMode, label: 'Gamepad' },
      ]}
    />
  );
}

/** Tilt-to-drive: tip the phone away to drive, sideways to turn; "Set level" makes the current hold the zero. */
export function TiltDrive({ active, onShown }: { active: boolean; onShown: (a: { forward: number; turn: number }) => void }) {
  const [on, setOn] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const last = useRef<Orientation | null>(null);
  const zero = useRef(loadPref('beni.tilt.zero', { pitch: 0, roll: 0 }));
  const sent = useRef(0);
  useEffect(() => {
    if (!on) return;
    const expo = stickExpo();
    const stop = watchOrientation((o) => {
      last.current = o;
      const now = performance.now();
      if (now - sent.current < 40) return; // 25 Hz is plenty, like the joystick
      sent.current = now;
      const a = active ? shapeDriveAxes(tiltToAxes(o, zero.current), expo) : { forward: 0, turn: 0 };
      driveSession.setAxes(a);
      onShown(a);
    });
    return () => {
      stop();
      driveSession.setAxes({ forward: 0, turn: 0 });
      onShown({ forward: 0, turn: 0 });
    };
  }, [on, active, onShown]);
  return (
    <div className="row wrap" style={{ gap: 8, alignItems: 'center' }}>
      <button
        type="button"
        className={`btn small ${on ? '' : 'primary'}`}
        onClick={async () => {
          if (on) return setOn(false);
          setErr(null);
          if (!(await requestMotionPermission())) return setErr('This browser didn’t allow motion sensors.');
          setOn(true);
        }}
      >
        {on ? 'Stop tilt' : 'Start tilt'}
      </button>
      <button
        type="button"
        className="btn small"
        disabled={!on}
        onClick={() => {
          if (!last.current) return;
          zero.current = { pitch: last.current.pitch, roll: last.current.roll };
          savePref('beni.tilt.zero', zero.current);
        }}
      >
        Set level
      </button>
      <span className="xs dim grow">Hold the phone how you like it, tap Set level, then tip it away to drive and sideways to turn. Level = stop.</span>
      {err && <span className="xs" style={{ color: 'var(--danger)' }}>{err}</span>}
    </div>
  );
}

/** A game controller (standard layout): sticks drive and move the head; B is STOP; holds for tricks. */
export function GamepadDrive({ active, status, onShown }: { active: boolean; status: DriveStatus | null; onShown: (a: { forward: number; turn: number }) => void }) {
  const [pad, setPad] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const st = useRef(status);
  st.current = status;
  useEffect(() => {
    const mapper = new PadMapper();
    const expo = stickExpo();
    let raf = 0;
    let lastSend = 0;
    let lastId: string | null = null;
    const act = (a: PadAction) => {
      const s = st.current;
      const run = (p: Promise<unknown>, what: string) => p.then(() => setNote(what), (e: Error) => setNote(e.message));
      if (a === 'estop') return run(api.driveEstop(), 'STOP');
      if (a === 'jump' || a === 'flip_forward' || a === 'flip_backward') return run(api.driveStunt(a, CLIENT_ID), a.replace('_', ' '));
      if (a === 'stand_toggle') return run(s?.state === 'armed' ? api.driveDisarm() : api.driveArm(1, CLIENT_ID), s?.state === 'armed' ? 'Sitting down' : 'Standing up');
      const cm = Math.max(8, Math.min(15, Math.round(((s?.height_m ?? 0.111) * 100 + (a === 'taller' ? 1 : -1)) * 2) / 2));
      return run(api.driveHeight(cm), `Height ${cm} cm`);
    };
    const tick = (t: number) => {
      raf = requestAnimationFrame(tick);
      const p = readPad();
      const id = p?.id ?? null;
      if (id !== lastId) {
        lastId = id;
        setPad(id);
        // the pad went away (asleep, battery, unplugged) or changed: centre at once, or the 30 Hz drive loop
        // keeps sending its last stick position
        driveSession.setAxes({ forward: 0, turn: 0, pan: 0, pitch: 0, roll: 0 });
        onShown({ forward: 0, turn: 0 });
      }
      if (!p) return;
      const { axes, actions } = mapper.update(p, t);
      actions.forEach((a) => void act(a));
      if (t - lastSend >= 40) {
        lastSend = t;
        const out = active
          ? shapeDriveAxes({ forward: axes.forward, turn: axes.turn, pan: axes.pan, pitch: axes.pitch, roll: axes.roll }, expo)
          : { forward: 0, turn: 0, pan: 0, pitch: 0, roll: 0 };
        driveSession.setAxes(out);
        onShown({ forward: out.forward, turn: out.turn });
      }
    };
    raf = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(raf);
      driveSession.setAxes({ forward: 0, turn: 0, pan: 0, pitch: 0, roll: 0 });
    };
  }, [active, onShown]);
  return (
    <div className="stack-sm">
      <p className="small">{pad ? `🎮 ${pad.replace(/\(.*?\)/g, '').trim()}` : 'Connect a controller (Bluetooth or USB) and press any button.'}</p>
      <p className="xs dim">
        Left stick drives · right stick moves the head · B = STOP · LB / RB lean · D-pad up/down = height · hold A to jump, Y to flip forward, X to flip back (1 s) · hold Start 2 s to stand up or sit.
      </p>
      {note && <p className="xs dim">Last: {note}</p>}
    </div>
  );
}
