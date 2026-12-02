// The Drive tab of the tool panel: how you drive (sticks / tilt / gamepad), height, Beni's own top speed, how the
// head behaves, Omni / Nudge / Mute and the telemetry. Split out of the old DrivePanel; the gear, tricks, Stand up,
// STOP and Sit now live with the fixed controls (DriveControls.tsx).
import { useCallback, useEffect, useState } from 'react';
import { api, type DriveStatus } from '../../api';
import { apiBase, transport } from '../../api/transport';
import { driveSession, type HeadMode } from '../../lib/driveSession';
import { paramCall } from '../../lib/params';
import { useNow } from '../../hooks';
import { toast } from '../../store';
import { GamepadDrive, InputModePicker, TiltDrive, useInputMode } from '../AltControls';
import { ChipGroup, Slider } from '../ui';
import type { DriveCtl } from './DriveControls';

const ROBOT_STATE: Record<number, string> = { 0: 'folded', 1: 'standing up…', 2: 'sitting down…', 3: 'standing' };

// Beni's own speed limit: parameter/update {modeType 1 (function layer), paramId 1 maxSpeed m/s}: what the official
// app's Speed limit page writes. 0 = Beni's default. Follow-me most likely obeys it too.
const TOP_SPEEDS = [
  { value: 0, label: 'Beni default' },
  { value: 0.5, label: 'Gentle 0.5 m/s' },
  { value: 1.0, label: 'Normal 1 m/s' },
  { value: 1.5, label: 'Fast 1.5 m/s' },
];

function TopSpeed({ ready }: { ready: boolean }) {
  const [value, setValue] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => {
    if (!ready) return;
    paramCall('query', { modeType: 1, paramId: 1 }).then(
      (r) => setValue(Math.round(Number(r.paramValue ?? 0) * 10) / 10),
      (e: Error) => setMsg(e.message),
    );
  }, [ready]);
  const set = async (v: number) => {
    setBusy(true);
    setMsg(null);
    try {
      const r = await paramCall('update', { modeType: 1, paramId: 1, paramValue: v });
      if (Number(r.retCode ?? 0) !== 0) throw new Error(`Beni refused (retCode ${String(r.retCode)})`);
      setValue(v);
    } catch (e) {
      setMsg((e as Error).message);
    }
    setBusy(false);
  };
  return (
    <div className="stack-sm">
      <ChipGroup label="Top speed" options={TOP_SPEEDS} value={value ?? undefined} disabled={!ready || busy || value === null} onChange={(v) => void set(v)} />
      <p className="xs faint">
        Beni’s own speed limit, kept on the robot. It also caps how fast Beni follows you.{msg ? ` (${msg})` : ''}
        {value !== null && !TOP_SPEEDS.some((t) => t.value === value) ? ` Currently ${value} m/s.` : ''}
      </p>
    </div>
  );
}

/** Stand height (crouch 8 cm .. stretch 15 cm): the heartbeat's height field, via the gateway. Only usable while
 *  Beni is standing and this device is driving (the height rides on our drive frames). */
function HeightControl({ status, enabled }: { status: DriveStatus | null; enabled: boolean }) {
  const cm = Math.round((status?.height_m ?? 0.111) * 1000) / 10;
  const [v, setV] = useState(cm);
  useEffect(() => setV(cm), [cm]);
  const send = async (x: number) => {
    setV(x);
    await transport
      .fetch(`${apiBase()}/drive/height`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ cm: x }) })
      .catch(() => undefined);
  };
  const presets = [
    { value: 8, label: 'Crouch' },
    { value: 11, label: 'Normal' },
    { value: 15, label: 'Tall' },
  ];
  return (
    <div className="stack-sm">
      <ChipGroup label="Height" options={presets} value={presets.find((p) => Math.abs(p.value - v) < 0.3)?.value} disabled={!enabled} onChange={(x) => void send(x)} />
      <Slider label="Height" value={v} min={8} max={15} step={0.5} disabled={!enabled} onChange={(x) => void send(x)} format={(x) => `${x.toFixed(1)} cm`} />
      {!enabled && <p className="xs faint">Stand Beni up (and drive it from here) to change its height.</p>}
    </div>
  );
}

function Telemetry({ c }: { c: DriveCtl }) {
  useNow(500);
  const ax = driveSession.axesNow;
  const status = c.status;
  const robot = c.robot;
  const body = ROBOT_STATE[robot.robotState] ?? (robot.robotState !== undefined ? `state ${robot.robotState}` : '—');
  return (
    <div className="stack-sm">
      <div className="mono xs dim" aria-live="off">
        fwd {ax.forward.toFixed(2)} · turn {ax.turn.toFixed(2)} · pan {ax.pan.toFixed(2)} · pitch {ax.pitch.toFixed(2)}
      </div>
      <div className="mono xs dim">
        body {body} · v {robot.velocity ?? '—'} cm/s
        {status?.heading != null && ` · heading ${Math.round(status.heading)}°`}
      </div>
      {status?.frame_hex && (
        <div className="mono xs faint">
          hb {status.frame_hex} · {status.reason}
        </div>
      )}
      {status?.input_stats && (
        <div className="mono xs faint">
          inputs {status.input_stats.inputs} · max gap {status.input_stats.max_gap_ms} ms · late {status.input_stats.gaps_over_deadman} · dead-man cuts {status.input_stats.deadman_ticks}
        </div>
      )}
      <p className="xs faint">Release = stop; lost connection = stop within {status?.deadman_ms ?? 300} ms. Beni stays standing while this device drives it, and STOPs if the app is hidden or closed.</p>
    </div>
  );
}

export function DriveOptions({ c }: { c: DriveCtl }) {
  const [inputMode, setInputMode] = useInputMode();
  const [headMode, setHeadMode] = useState<HeadMode>(driveSession.headMode);
  const pickHeadMode = (m: HeadMode) => {
    driveSession.setHeadMode(m);
    setHeadMode(m);
  };
  const onAlt = useCallback(() => undefined, []);
  const fail = (what: string) => (e: Error) => toast('error', `${what} failed`, e.message);
  const status = c.status;
  const omni = !!status?.follow?.omni;
  const nudge = status?.avoidance?.want === false;
  const muted = !!status?.muted;
  return (
    <div className="d-stack">
      <section className="d-sec" aria-label="Control">
        <h3 className="d-h">Control</h3>
        <InputModePicker mode={inputMode} onChange={setInputMode} />
        {inputMode === 'sticks' && <p className="xs dim">Left stick drives, right stick moves the head. W A S D and the arrow keys work too. The response curve is in Settings › Drive feel.</p>}
        {inputMode === 'tilt' && <TiltDrive active={c.canDrive} onShown={onAlt} />}
        {inputMode === 'pad' && <GamepadDrive active={c.canDrive} status={status ?? null} onShown={onAlt} />}
      </section>
      <section className="d-sec" aria-label="Height">
        <h3 className="d-h">Height</h3>
        <HeightControl status={status ?? null} enabled={c.standing && c.mine} />
      </section>
      <section className="d-sec" aria-label="Top speed">
        <h3 className="d-h">Top speed</h3>
        <TopSpeed ready={c.ready} />
      </section>
      <section className="d-sec" aria-label="Head">
        <h3 className="d-h">Head</h3>
        <ChipGroup
          label="Head"
          options={[
            { value: 'spring' as HeadMode, label: 'Springs back' },
            { value: 'hold' as HeadMode, label: 'Stays put' },
          ]}
          value={headMode}
          onChange={pickHeadMode}
        />
        {headMode === 'hold' && (
          <button type="button" className="btn small" disabled={!c.canDrive} onClick={() => driveSession.centreHead()}>
            Centre head
          </button>
        )}
      </section>
      <section className="d-sec" aria-label="More">
        <h3 className="d-h">More</h3>
        <div className="row wrap" style={{ gap: 8 }}>
          <button
            type="button"
            className={`chip ${omni ? 'on' : ''}`}
            aria-pressed={omni}
            disabled={!c.canDrive || !!status?.follow?.kind}
            title="Omni drive: the camera keeps pointing where it points and the body steers (or reverses) under it towards the stick"
            onClick={() => void api.driveOmni(!omni).catch(fail('Omni'))}
          >
            Omni {omni ? 'on' : 'off'}
          </button>
          <button
            type="button"
            className={`chip ${nudge ? 'on warn' : ''}`}
            aria-pressed={nudge}
            disabled={!c.canDrive}
            title="Nudge mode: turns Beni's obstacle avoidance off so it can gently push things, like a ball. Resets when Beni sits or stops."
            onClick={() => void api.driveAvoidance(nudge).catch(fail('Nudge mode'))}
          >
            Nudge mode {nudge ? 'on' : 'off'}
          </button>
          <button type="button" className={`chip ${muted ? 'on' : ''}`} aria-pressed={muted} disabled={!status} onClick={() => void api.robotMute(!muted).catch(fail('Mute'))}>
            {muted ? 'Muted' : 'Mute'}
          </button>
        </div>
        <p className="xs faint">Nudge mode turns obstacle avoidance off so Beni can push things: it won’t brake for obstacles. Omni keeps the camera pointing while the body steers under it.</p>
        <details className="details-plain">
          <summary>Telemetry</summary>
          <Telemetry c={c} />
        </details>
      </section>
    </div>
  );
}
