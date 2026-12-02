// Camera and shot tools for the Drive screen's tool panel (Camera and Shots tabs). Moved out of screens/Pilot.tsx
// unchanged: video mode, zoom / stabilisation / highlight / RAW, pre-record, the live exposure readout, the
// advanced unified camera command, one-tap shots and the experimental custom camera moves.
import { useEffect, useMemo, useRef, useState } from 'react';
import { api, gatewayFetch } from '../../api';
import type { CameraSummary, VideoMode } from '../../api/types';
import { apiBase } from '../../api/transport';
import { useRecording } from '../../hooks';
import { build, CMD } from '../../lib/commands';
import { findBool, findList, findNumber, STREAM } from '../../lib/derive';
import { hexToText } from '../../lib/hex';
import { useApp, useStream } from '../../store';
import { CommandButton, Outcome, useCommand } from '../Command';
import { Icon } from '../Icon';
import { QuickForm } from '../QuickForm';
import { ChipGroup, Slider, SwitchRow } from '../ui';

export function modeLabel(m: VideoMode): string {
  const r = /^\d+\s*[x×]\s*\d+$/i.test(m.resolution) ? m.resolution : m.resolution.toUpperCase().replace('P', 'p');
  return r;
}

export function orientationOf(m: VideoMode): 'landscape' | 'vertical' {
  const o = (m as VideoMode & { orientation?: string }).orientation;
  if (o) return /vert|portrait/i.test(o) ? 'vertical' : 'landscape';
  return m.aspect?.[0] === '9:16' ? 'vertical' : 'landscape';
}

const MOVES = [
  { kind: 'orbit_left', label: '↺ Orbit left' },
  { kind: 'orbit_right', label: '↻ Orbit right' },
  { kind: 'push_in', label: 'Push in' },
  { kind: 'pull_out', label: 'Pull out' },
  { kind: 'reveal', label: 'Reveal' },
];

/** Custom camera moves round the person Beni is watching (gateway beni/camerapath.py). Experimental. */
export function CameraMoves() {
  const [deg, setDeg] = useState(30);
  const [secs, setSecs] = useState(6);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const go = async (kind: string) => {
    setBusy(true);
    setMsg(null);
    try {
      const r = await gatewayFetch(`${apiBase()}/camera/path`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind, degrees: deg, ratio: 0.2, seconds: secs }),
      });
      const j = (await r.json().catch(() => ({}))) as { detail?: string };
      setMsg(r.ok ? 'Beni is flying the move…' : (j.detail ?? `HTTP ${r.status}`));
    } catch (e) {
      setMsg((e as Error).message);
    }
    setBusy(false);
  };
  return (
    <div className="stack-sm">
      <p className="xs dim">Watch someone first (tap them on the video), with Beni standing in open space. Beni drives the move round them and goes back to watching.</p>
      <div className="row wrap" style={{ gap: 6 }}>
        {MOVES.map((m) => (
          <button key={m.kind} type="button" className="btn small" disabled={busy} onClick={() => void go(m.kind)}>
            {m.label}
          </button>
        ))}
      </div>
      <Slider label="Orbit angle" value={deg} min={10} max={90} step={5} onChange={setDeg} format={(v) => `${v}°`} />
      <Slider label="Duration" value={secs} min={3} max={15} step={1} onChange={setSecs} format={(v) => `${v} s`} />
      {msg && <p className="xs dim">{msg}</p>}
    </div>
  );
}

/** Zoom, stabilisation, highlight and RAW: gateway beni/camera.py (camera/unified, the official app's way). */
export function CameraControls() {
  const [cam, setCam] = useState<CameraSummary | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [zoom, setZoom] = useState<number | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => {
    let alive = true;
    const load = () => api.camera().then((c) => alive && setCam(c), () => undefined);
    load();
    const id = setInterval(load, 3000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);
  const set = async (body: Parameters<typeof api.cameraSet>[0], done?: string) => {
    setMsg(null);
    try {
      const r = await api.cameraSet(body);
      setCam(r.camera);
      if (done) setMsg(done);
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  if (!cam) return <p className="small dim">Camera settings load once Beni is connected.</p>;
  return (
    <div className="stack-sm">
      <Slider
        label="Zoom"
        value={zoom ?? cam.zoom}
        min={1}
        max={2}
        step={0.1}
        onChange={(z) => {
          setZoom(z);
          clearTimeout(timer.current);
          timer.current = setTimeout(() => void set({ zoom: z }).then(() => setZoom(null)), 300);
        }}
        format={(z) => `${z.toFixed(1)}×`}
      />
      <ChipGroup
        label="Stabilisation"
        value={cam.eis_level ?? undefined}
        onChange={(v) => void set({ eis_level: v })}
        options={[
          { value: 0, label: 'Light' },
          { value: 1, label: 'Normal' },
          { value: 2, label: 'Strong' },
        ]}
      />
      <div className="row wrap" style={{ gap: 8 }}>
        <button type="button" className="btn small" disabled={!cam.recording} title={cam.recording ? 'Mark this moment in the recording' : 'Only while recording'} onClick={() => void set({ highlight: true }, 'Highlight marked: it shows in the gallery.')}>
          <Icon name="sparkles" size={16} /> Mark highlight
        </button>
        <button type="button" className="btn small" onClick={() => void set({ raw: true }, 'RAW frame requested.')}>
          RAW frame
        </button>
      </div>
      {msg && <p className="xs dim">{msg}</p>}
    </div>
  );
}

export function ModePicker() {
  const device = useApp((s) => s.device);
  const rec = useRecording();
  const modes = useMemo(() => device?.capabilities?.video_modes ?? [], [device]);
  const current = modes.find((m) => m.id === rec.modeId);
  const [orientation, setOrientation] = useState<'landscape' | 'vertical'>('landscape');
  const [res, setRes] = useState<string>();
  const [fps, setFps] = useState<number>();
  const [aspect, setAspect] = useState<string>();
  // Follow the camera's current mode until the user picks something.
  const [touched, setTouched] = useState(false);
  useEffect(() => {
    if (touched || !current) return;
    setOrientation(orientationOf(current));
    setRes(current.resolution);
    setFps(current.fps);
    setAspect(current.aspect?.[0]);
  }, [current, touched]);

  const inOrientation = modes.filter((m) => orientationOf(m) === orientation);
  const resolutions = [...new Set(inOrientation.map((m) => m.resolution))];
  const selRes = res && resolutions.includes(res) ? res : resolutions[0];
  const fpsOptions = [...new Set(inOrientation.filter((m) => m.resolution === selRes).map((m) => m.fps))].sort((a, b) => b - a);
  const selFps = fps && fpsOptions.includes(fps) ? fps : fpsOptions[0];
  const selected = inOrientation.find((m) => m.resolution === selRes && m.fps === selFps);
  const aspects = selected?.aspect ?? [];
  const selAspect = aspect && aspects.includes(aspect) ? aspect : aspects[0];
  const hasVertical = modes.some((m) => orientationOf(m) === 'vertical');
  const [applying, setApplying] = useState(false);
  const [applied, setApplied] = useState<string | null>(null);

  if (modes.length === 0) {
    return <p className="small dim">No video modes reported yet (from capability/hardware_snapshot).</p>;
  }
  const pick = <T,>(fn: (v: T) => void) => (v: T) => {
    setTouched(true);
    fn(v);
  };
  return (
    <div className="stack-sm">
      {hasVertical && (
        <ChipGroup
          label="Orientation"
          value={orientation}
          onChange={pick(setOrientation)}
          options={[
            { value: 'landscape', label: 'Landscape' },
            { value: 'vertical', label: 'Vertical' },
          ]}
        />
      )}
      <ChipGroup label="Resolution" value={selRes} onChange={pick(setRes)} options={resolutions.map((r) => ({ value: r, label: modeLabel({ id: 0, resolution: r, fps: 0 }) }))} scroll />
      <ChipGroup label="Frame rate" value={selFps} onChange={pick(setFps)} options={fpsOptions.map((f) => ({ value: f, label: `${f} fps` }))} scroll />
      {aspects.length > 1 && <ChipGroup label="Aspect" value={selAspect} onChange={pick(setAspect)} options={aspects.map((a) => ({ value: a, label: a }))} />}
      <div className="row wrap">
        <button
          type="button"
          className="btn primary small"
          disabled={!selected || applying || selected.id === current?.id}
          onClick={async () => {
            if (!selected) return;
            setApplying(true);
            setApplied(null);
            try {
              const r = await api.cameraSet({ profile_id: selected.id });
              setApplied(r.ok ? `Now ${modeLabel(selected)} ${selected.fps} fps.` : 'Sent, but Beni hasn’t switched yet.');
            } catch (e) {
              setApplied((e as Error).message);
            }
            setApplying(false);
          }}
        >
          Apply mode
        </button>
        <span className="xs dim">
          {selected ? `mode id ${selected.id}` : ''}
          {current ? ` · current ${modeLabel(current)} ${current.fps} (id ${current.id})` : ''}
        </span>
      </div>
      {applied && <p className="xs dim">{applied}</p>}
      <p className="xs faint">Sent like the official app (camera/unified, record profile); not while recording.</p>
    </div>
  );
}

export function PreRecord() {
  const get = useCommand(CMD.preRecordGet);
  const setc = useCommand(CMD.preRecordSet);
  const [enabled, setEnabled] = useState(false);
  const [secs, setSecs] = useState(10);
  const [known, setKnown] = useState(false);
  const { run: runGet, info: getInfo } = get;
  const ready = useApp((st) => st.link?.state === 'ready');
  useEffect(() => {
    if (!getInfo || !ready) return;
    void runGet(undefined, { silent: true }).then((r) => {
      if (!r?.ok || !r.response) return;
      const e = findBool(r.response, [/^enabled?$/i]);
      const d = findNumber(r.response, [/^duration_?s?$/i]);
      if (e !== undefined) setEnabled(e);
      if (d !== undefined) setSecs(d);
      setKnown(e !== undefined);
    });
  }, [getInfo, runGet, ready]);
  const apply = (en: boolean, s: number) => setc.run((f) => build.preRecord(f, en, s), { label: en ? `Pre-record ${s}s on` : 'Pre-record off' });
  return (
    <div className="stack-sm">
      <SwitchRow
        title="Pre-record"
        sub={known ? 'Keeps the last seconds before you press record' : 'State unknown until Beni answers pre_record_get'}
        checked={enabled}
        disabled={setc.busy || setc.missing || setc.noSchema}
        onChange={(v) => {
          setEnabled(v);
          void apply(v, secs);
        }}
      />
      {enabled && (
        <ChipGroup
          label="Pre-record length"
          value={secs}
          onChange={(v) => {
            setSecs(v);
            void apply(true, v);
          }}
          options={[5, 10, 15, 30].map((s) => ({ value: s, label: `${s}s` }))}
        />
      )}
      <Outcome r={setc.last} />
    </div>
  );
}

export function CinematicShots() {
  const catalog = useStream(STREAM.trajectoryCatalog);
  const status = useStream(STREAM.trajectoryStatus);
  const q = useCommand(CMD.shotCatalog);
  const [fromQuery, setFromQuery] = useState<unknown[]>();
  const descriptors = (fromQuery ?? findList(catalog?.value, [/^descriptors$/i]) ?? []) as Record<string, unknown>[];
  const shots = descriptors.map((d, i) => {
    const idHex = typeof d.id === 'string' ? d.id : '';
    const name = typeof d.name === 'string' ? (hexToText(d.name) ?? d.name) : undefined;
    return { idHex, name: name || (idHex ? (hexToText(idHex) ?? idHex) : `Shot ${i + 1}`), samples: d.sampleCount ?? d.sample_count };
  });
  const phase = findNumber(status?.value, [/^phase$/i]);
  return (
    <div className="stack-sm">
      <div className="row between">
        <span className="small dim">
          {shots.length ? `${shots.length} shot(s) on Beni` : 'No shot catalogue yet'}
          {phase !== undefined ? ` · replay phase ${phase}` : ''}
        </span>
        <button
          type="button"
          className="btn small ghost"
          disabled={q.busy || q.missing}
          onClick={async () => {
            const r = await q.run((f) => build.shotCatalog(f), { silent: true, label: 'Shot catalogue' });
            const list = r?.ok ? findList(r.response, [/^descriptors$/i]) : undefined;
            if (list) setFromQuery(list);
          }}
        >
          <Icon name="refresh" size={16} /> Refresh
        </button>
      </div>
      {shots.length > 0 && (
        <div className="chips scroll">
          {shots.map((s, i) => (
            <CommandButton key={s.idHex || i} path={CMD.shotReplay} data={(f) => build.shot(f, s.idHex)} label={`Shot: ${s.name}`} className="chip" showDanger={false}>
              <Icon name="sparkles" size={16} /> {s.name}
            </CommandButton>
          ))}
        </div>
      )}
      <Outcome r={q.last} />
    </div>
  );
}

/** A live exposure readout: the shutter/ISO/WB/EV the camera is actually using (status/camera/capture_controls),
 *  with each channel's auto/manual mode and the ambient light. Manual exposure isn't accepted by this LZ110/A350
 *  firmware (capture_controls_set gets no reply, live 2026-11-22), so this reads rather than sets. */
export function ProControls() {
  const cc = useStream(STREAM.captureControls);
  const cam = useStream(STREAM.camera);
  const v = (cc?.value ?? {}) as Record<string, unknown>;
  const lux = findNumber((cam?.value ?? {}) as Record<string, unknown>, [/^cur_?lux$/i]);
  const shutterNs = findNumber(v, [/^shutter_?ns$/i]);
  const iso = findNumber(v, [/^iso$/i]);
  const wb = findNumber(v, [/^wb_?kelvin$/i]);
  const ev = findNumber(v, [/^ev_?compensation$/i]);
  const pro = findBool(v, [/^is_?pro_?mode$/i]);
  const modeOf = (p: RegExp) => {
    const m = findNumber(v, [p]);
    return m === 2 ? 'manual' : m === 1 ? 'auto' : undefined;
  };
  const shutter = shutterNs ? (shutterNs >= 1e9 ? `${(shutterNs / 1e9).toFixed(1)}` : `1/${Math.round(1e9 / shutterNs)}`) : '—';
  const has = cc?.value != null;
  return (
    <div className="stack-sm">
      {has ? (
        <div className="exposure-grid">
          <ExpCell label="Shutter" value={shutter} unit={shutterNs ? 's' : ''} mode={modeOf(/^shutter_?mode$/i)} />
          <ExpCell label="ISO" value={iso ? String(iso) : '—'} mode={modeOf(/^iso_?mode$/i)} />
          <ExpCell label="White bal." value={wb ? String(wb) : '—'} unit={wb ? 'K' : ''} mode={modeOf(/^wb_?mode$/i)} />
          <ExpCell label="Exposure" value={ev != null ? (ev > 0 ? `+${ev.toFixed(1)}` : ev.toFixed(1)) : '—'} unit="EV" />
          {lux != null && <ExpCell label="Light" value={String(Math.round(lux))} unit="lux" />}
          <ExpCell label="Mode" value={pro ? 'Pro' : 'Auto'} />
        </div>
      ) : (
        <p className="xs dim">Waiting for the camera…</p>
      )}
      <p className="xs faint">The exposure the camera is using right now, live. This camera’s firmware reports these but doesn’t let them be set manually.</p>
    </div>
  );
}

function ExpCell({ label, value, unit, mode }: { label: string; value: string; unit?: string; mode?: string }) {
  return (
    <div className="exp-cell">
      <span className="exp-label">{label}</span>
      <span className="exp-value">
        {value}
        {unit ? <span className="exp-unit"> {unit}</span> : null}
      </span>
      {mode ? <span className={`exp-mode ${mode}`}>{mode}</span> : null}
    </div>
  );
}

export function AdvancedCamera() {
  return (
    <details className="details-plain">
      <summary>Unified camera command (advanced)</summary>
      <p className="xs faint">camera/unified carries EIS, horizon lock, record profile, zoom and pro-mode indices. cmdType/triggerFlags meanings are not mapped yet.</p>
      <QuickForm path={CMD.unified} label="camera/unified" />
    </details>
  );
}
