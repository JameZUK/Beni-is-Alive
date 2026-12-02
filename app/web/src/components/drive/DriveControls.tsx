// The Drive screen's fixed controls: one big button that is Stand up (hold 2 s) → STOP → Resume in the same spot,
// Sit, the speed gear, the two sticks, the tricks pop-over and the quick buttons. Every action goes through the
// app-wide drive session (lib/driveSession.ts) exactly as the old drive panel did; only the layout changed.
import { useEffect, useRef, useState } from 'react';
import { api } from '../../api';
import { useRecording } from '../../hooks';
import { BeniAudio } from '../../lib/beniAudio';
import { build, CMD } from '../../lib/commands';
import { STREAM } from '../../lib/derive';
import { CLIENT_ID, driveSession, useDriveSession } from '../../lib/driveSession';
import { loadPref } from '../../lib/prefs';
import { STICK_EXPO_KEY } from '../../lib/stick';
import { toast, useApp, useStream } from '../../store';
import { useCommand } from '../Command';
import { HoldButton } from '../HoldButton';
import { Icon, type IconName } from '../Icon';
import { Joystick, type StickValue } from '../Joystick';

const STUNT_HOLD_MS = 1000;
export const GEARS = ['Low', 'Medium', 'High'] as const;

/** Everything the controls need to know about the drive, and the actions. */
export function useDriveCtl() {
  const ready = useApp((s) => s.link?.state === 'ready');
  const robot = (useStream(STREAM.robot)?.value ?? {}) as Record<string, number>;
  const { status, error } = useDriveSession();
  const state = status?.state ?? 'off';
  const armed = state === 'armed';
  const paused = state === 'paused';
  const standing = armed || paused;
  // what Beni itself says (status/robot/status.robotState: 1 standing up, 3 standing): it can be up with no drive
  // session standing it (an AI turn, a game or a reconnect left it up), and Sit must still work then
  const upright = robot.robotState === 1 || robot.robotState === 3;
  const mine = status?.owner === CLIENT_ID;
  const fol = status?.follow;
  const stuntWhy = !armed
    ? 'Stand Beni up to do tricks.'
    : !mine
      ? 'Take control first to do tricks.'
      : robot.robotState !== 3
        ? 'Beni is still getting up.'
        : status?.stunt
          ? 'A trick is already running.'
          : '';
  const act = (fn: () => Promise<import('../../api').DriveStatus>) => driveSession.act(fn);
  return {
    ready,
    status,
    error,
    robot,
    state,
    armed,
    paused,
    standing,
    upright,
    /** Beni is up but no drive session is standing it: Sit folds it; Stand up takes it over */
    loose: upright && !standing,
    mine,
    canDrive: armed && mine,
    following: fol?.kind === 'follow',
    watching: fol?.kind === 'watch',
    who: fol?.target != null ? `#${fol.target}` : '',
    gear: status?.gear ?? 0,
    stuntReady: stuntWhy === '',
    stuntWhy,
    stand: () => act(() => api.driveArm(1, CLIENT_ID)),
    resume: () => act(() => api.driveArm(1, CLIENT_ID)),
    stop: () => act(api.driveEstop),
    sit: () => act(api.driveDisarm),
    takeover: () => act(() => api.driveTakeover(CLIENT_ID)),
    setGear: (g: number) => {
      void act(() => api.driveGear(g));
      toast('info', `${GEARS[g]} gear`);
    },
    stunt: (a: string) => act(() => api.driveStunt(a, CLIENT_ID)),
  };
}
export type DriveCtl = ReturnType<typeof useDriveCtl>;

/** Stand up (hold 2 s) → STOP → Resume: one fixed spot whose label changes, never a button appearing elsewhere. */
export function PrimaryButton({ c, keys = false }: { c: DriveCtl; keys?: boolean }) {
  if (!c.standing) {
    return (
      <HoldButton className="d-primary go" disabled={!c.ready} onHeld={() => void c.stand()}>
        <span className="d-prim-l">{c.loose ? 'Take over' : 'Stand up'}</span>
        <span className="d-prim-s">hold 2 s{keys ? ' · Enter' : ''}</span>
      </HoldButton>
    );
  }
  if (c.paused) {
    return (
      <button type="button" className="d-primary go" onClick={() => void c.resume()}>
        <span className="d-prim-l">Resume</span>
        <span className="d-prim-s">drive again{keys ? ' · Enter' : ''}</span>
      </button>
    );
  }
  return (
    <button type="button" className="d-primary stop" onClick={() => void c.stop()}>
      <span className="d-prim-l">STOP</span>
      <span className="d-prim-s">brakes on{keys ? ' · Space' : ''}</span>
    </button>
  );
}

export function SitButton({ c }: { c: DriveCtl }) {
  return (
    <button type="button" className="d-sit" disabled={!c.standing && !c.upright} onClick={() => void c.sit()}>
      Sit
    </button>
  );
}

/** Low / Medium / High, always in the same place; usable while this device drives. Upright on the side rail
 *  (High at the top, like a gear lever). */
export function GearPicker({ c, vertical = false }: { c: DriveCtl; vertical?: boolean }) {
  const order = vertical ? [2, 1, 0] : [0, 1, 2];
  return (
    <div className={`d-gear ${vertical ? 'vertical' : ''}`} role="radiogroup" aria-label="Speed gear">
      <span className="d-gear-label" aria-hidden="true">
        Gear
      </span>
      {order.map((i) => (
        <button key={i} type="button" role="radio" aria-checked={c.gear === i} aria-label={`${GEARS[i]} gear`} className={`d-gear-btn ${c.gear === i ? 'on' : ''}`} disabled={!c.canDrive} onClick={() => c.setGear(i)}>
          {GEARS[i][0]}
        </button>
      ))}
    </div>
  );
}

/** The two on-screen sticks. Same shaping and lock rules as before (Settings › Drive feel sets the curve). */
export function DriveStick({ c, size }: { c: DriveCtl; size: number }) {
  const [expo] = useState(() => loadPref(STICK_EXPO_KEY, 1.8));
  const onDrive = (v: StickValue) => driveSession.setAxes({ forward: v.y, turn: v.x });
  return (
    <div className="d-stick d-stick-drive">
      <span className="d-stick-label" aria-hidden="true">
        Drive
      </span>
      <Joystick locked={!c.canDrive} cap={1} onChange={onDrive} size={size} label="Drive: forward / turn" expo={expo} />
    </div>
  );
}

export function CamStick({ c, size }: { c: DriveCtl; size: number }) {
  const [expo] = useState(() => loadPref(STICK_EXPO_KEY, 1.8));
  const onLook = (v: StickValue) => driveSession.setAxes({ pan: v.x, pitch: v.y });
  return (
    <div className="d-stick d-stick-cam">
      <span className="d-stick-label" aria-hidden="true">
        Camera
      </span>
      <Joystick locked={!c.canDrive} cap={1} onChange={onLook} size={size} label="Camera: pan / pitch" expo={Math.min(3.2, expo + 0.8)} deadzone={0.08} />
    </div>
  );
}

const TRICKS = [
  ['jump', 'Jump'],
  ['flip_forward', 'Flip ↑'],
  ['flip_backward', 'Flip ↓'],
  ['flip_left', 'Flip ←'],
  ['flip_right', 'Flip →'],
] as const;

/** Tricks as a pop-over over the video (hold 1 s each), so the button row never grows or shrinks. */
export function TricksPopover({ c, onClose }: { c: DriveCtl; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    // a tap anywhere else closes it (the Tricks button toggles it itself)
    const down = (e: PointerEvent) => {
      const t = e.target as Element | null;
      if (!ref.current?.contains(t) && !t?.closest?.('.d-tricks-toggle')) close.current();
    };
    window.addEventListener('pointerdown', down);
    return () => window.removeEventListener('pointerdown', down);
  }, []);
  return (
    <div ref={ref} className="d-pop d-tricks" role="dialog" aria-label="Tricks">
      <div className="d-pop-head">
        <span className="d-pop-title">Tricks · hold 1 s</span>
        <button type="button" className="d-icon-btn" aria-label="Close tricks" onClick={onClose}>
          <Icon name="x" size={18} />
        </button>
      </div>
      <div className="d-tricks-grid">
        {TRICKS.map(([a, label]) => (
          <HoldButton key={a} className="d-trick" ms={STUNT_HOLD_MS} disabled={!c.stuntReady} onHeld={() => void c.stunt(a)}>
            {label}
          </HoldButton>
        ))}
      </div>
      <p className="d-pop-note">{c.stuntReady ? 'Hold a trick for 1 s to do it. Give Beni a little room.' : c.stuntWhy}</p>
    </div>
  );
}

/** A quick button: icon over a short label, fixed size. */
export function QuickBtn({ icon, label, on, onClick, disabled, aria, className = '' }: { icon: IconName; label: string; on?: boolean; onClick: () => void; disabled?: boolean; aria?: string; className?: string }) {
  return (
    <button type="button" className={`d-quick-btn ${on ? 'on' : ''} ${className}`} aria-pressed={on} aria-label={aria} disabled={disabled} onClick={onClick}>
      <Icon name={icon} size={20} />
      <span>{label}</span>
    </button>
  );
}

/** Start / stop recording on Beni's SD card (the confirmation shows in the bar's message chip). Shared by the button
 *  and the R key. */
export function useRecordToggle() {
  const rec = useRecording();
  const c = useCommand(CMD.record);
  const disabled = c.busy || c.missing || c.noSchema;
  const recording = !!rec.recording;
  const toggle = () => {
    if (disabled) return;
    void c.run((f) => build.record(f, !recording), { label: recording ? 'Recording saved on Beni' : 'Recording started' });
  };
  return { recording, disabled, toggle };
}

export function RecordQuick() {
  const r = useRecordToggle();
  return (
    <button
      type="button"
      className={`d-quick-btn d-rec ${r.recording ? 'on' : ''}`}
      aria-pressed={r.recording}
      aria-label={r.recording ? 'Stop recording' : 'Start recording'}
      disabled={r.disabled}
      onClick={r.toggle}
    >
      <span className="d-rec-dot" aria-hidden="true" />
      <span className="d-rec-word">{r.recording ? 'Stop' : 'Record'}</span>
    </button>
  );
}

/** Hold to speak out of Beni's speaker (the intercom's push-to-talk, without opening the Sound tool). Called Speak,
 *  not Talk: Talk is the chat tab. */
export function TalkQuick() {
  const ready = useApp((s) => s.link?.state === 'ready');
  const audio = useRef<BeniAudio | null>(null);
  const [talking, setTalking] = useState(false);
  useEffect(
    () => () => {
      audio.current?.stop();
    },
    [],
  );
  const down = () => {
    if (!audio.current) audio.current = new BeniAudio();
    setTalking(true);
    void audio.current.talk(true);
  };
  const up = () => {
    if (!talking) return;
    setTalking(false);
    const a = audio.current;
    void a?.talk(false).then(() => setTimeout(() => a.stop(), 300));
  };
  return (
    <button
      type="button"
      className={`d-quick-btn d-speak ${talking ? 'on' : ''}`}
      aria-label="Hold to speak out of Beni's speaker"
      title="Hold to speak out of Beni's speaker"
      disabled={!ready}
      onPointerDown={down}
      onPointerUp={up}
      onPointerLeave={up}
      onPointerCancel={up}
      onContextMenu={(e) => e.preventDefault()}
      style={{ touchAction: 'none', userSelect: 'none', WebkitUserSelect: 'none' }}
    >
      <Icon name="mic" size={20} />
      <span>{talking ? 'Speaking' : 'Speak'}</span>
    </button>
  );
}

/** Mute Beni's speaker (also hushes its error beep). */
export function MuteQuick({ c }: { c: DriveCtl }) {
  const muted = !!c.status?.muted;
  return (
    <QuickBtn
      icon={muted ? 'mute' : 'speaker'}
      label={muted ? 'Muted' : 'Mute'}
      className="d-mute"
      on={muted}
      aria={muted ? 'Unmute Beni' : 'Mute Beni'}
      disabled={!c.status}
      onClick={() => void api.robotMute(!muted).then(() => toast('info', muted ? 'Beni’s speaker is on' : 'Beni’s speaker is muted'), (e: Error) => toast('error', 'Mute failed', e.message))}
    />
  );
}
