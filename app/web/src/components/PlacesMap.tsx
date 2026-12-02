// Where Beni is: the gateway's position (dead reckoning corrected by Beni's own tracking, beni/odometry.py) as a
// map you can use. Tap a place, or something Beni saw while scanning, to go there; tap empty floor to drop a
// target and drive to it. Beni drives round the obstacles on the map (beni/nav.py): walls and furniture its
// depth camera saw (dark cells; "Map the walls" turns it round to see them all), and spots where it braked or
// bumped. "Scan the room" has the brain look round and put what it recognises on the map (beni/scan.py).
// Drag to pan, pinch / wheel / +- to zoom, and open it full screen. The brain uses the same places.
import { useEffect, useMemo, useRef, useState, type PointerEvent as RPointerEvent, type WheelEvent as RWheelEvent } from 'react';
import { createPortal } from 'react-dom';
import { api, type NavStatus, type OdometryStatus, type PlaceInfo } from '../api';
import { brain } from '../lib/brain';
import { Icon } from './Icon';
import { Callout } from './ui';

const PAD = 22;
const OBST_COLOR = { seen: 'var(--map-wall, #5b6170)', brake: 'var(--warn, #e0a030)', bump: 'var(--danger, #e05a4f)' } as const;

function way(bearing: number): string {
  const b = Math.round(bearing);
  if (Math.abs(b) < 15) return 'ahead';
  if (Math.abs(b) > 165) return 'behind';
  return `${Math.abs(b)}° ${b > 0 ? 'right' : 'left'}`;
}

type View = { zoom: number; pan: [number, number] };

/** The map's frame: metres <-> SVG units, fitted round everything worth showing, then zoomed and panned. */
function useFrame(odo: OdometryStatus, pin: [number, number] | null, W: number, H: number, view: View) {
  return useMemo(() => {
    const pts: [number, number][] = [...odo.trail, [odo.x, odo.y], ...odo.places.map((p) => [p.x, p.y] as [number, number]), ...(pin ? [pin] : [])];
    for (const o of odo.obstacles ?? []) pts.push([o[0], o[1]]);
    for (const r of odo.nav?.active ? odo.nav.route ?? [] : []) pts.push(r);
    const xs = pts.map((p) => p[0]);
    const ys = pts.map((p) => p[1]);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const fit = Math.max(2.5, x1 - x0, ((y1 - y0) * (W - 2 * PAD)) / (H - 2 * PAD)) * 1.12;
    const span = fit / view.zoom;
    const cx = (x0 + x1) / 2 + view.pan[0];
    const cy = (y0 + y1) / 2 + view.pan[1];
    const s = (W - 2 * PAD) / span; // SVG units per metre
    return {
      s,
      X: (x: number) => W / 2 + (x - cx) * s,
      Y: (y: number) => H / 2 - (y - cy) * s,
      toMap: (px: number, py: number): [number, number] => [cx + (px - W / 2) / s, cy - (py - H / 2) / s],
      bounds: [cx - W / 2 / s, cx + W / 2 / s, cy - H / 2 / s, cy + H / 2 / s] as const,
      step: span > 16 ? 4 : span > 8 ? 2 : span > 4 ? 1 : 0.5,
    };
  }, [odo, pin, W, H, view]);
}

interface MapProps {
  odo: OdometryStatus;
  pick: string | null;
  pin: [number, number] | null;
  onPlace: (p: PlaceInfo) => void;
  onPoint: (xy: [number, number]) => void;
  W: number;
  H: number;
  view: View;
  setView: (v: View) => void;
  full?: boolean;
}

function MapSvg({ odo, pick, pin, onPlace, onPoint, W, H, view, setView, full }: MapProps) {
  const f = useFrame(odo, pin, W, H, view);
  const { X, Y, step, s } = f;
  const [bx0, bx1, by0, by1] = f.bounds;
  const grid: JSX.Element[] = [];
  for (let gx = Math.ceil(bx0 / step) * step; gx <= bx1; gx += step) grid.push(<line key={`x${gx}`} x1={X(gx)} x2={X(gx)} y1={0} y2={H} />);
  for (let gy = Math.ceil(by0 / step) * step; gy <= by1; gy += step) grid.push(<line key={`y${gy}`} y1={Y(gy)} y2={Y(gy)} x1={0} x2={W} />);
  const trail = odo.trail.map((p) => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(' ');
  const nav = odo.nav;
  const route = nav?.active && nav.route?.length ? [[odo.x, odo.y], ...nav.route].map((p) => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(' ') : '';
  const cellPx = Math.max(2, 0.1 * s);
  const fs = full ? 13 : 11;

  // pointers: one finger drags (a small move is still a tap), two pinch; the wheel zooms
  const ptrs = useRef(new Map<number, { x: number; y: number }>());
  const drag = useRef<{ moved: boolean; x: number; y: number; pan: [number, number]; d0?: number; z0?: number } | null>(null);
  const svgPos = (e: { clientX: number; clientY: number }, el: Element) => {
    const r = el.getBoundingClientRect();
    return { px: ((e.clientX - r.left) / r.width) * W, py: ((e.clientY - r.top) / r.height) * H, k: W / r.width };
  };
  const tap = (px: number, py: number) => {
    // a tap near a marker picks it (fingers are wide); otherwise it's a point on the floor
    const near = odo.places
      .map((p) => ({ p, d: Math.hypot(X(p.x) - px, Y(p.y) - py) }))
      .filter((c) => c.d < (full ? 22 : 16))
      .sort((a, b) => a.d - b.d)[0];
    if (near) onPlace(near.p);
    else onPoint(f.toMap(px, py));
  };
  const down = (e: RPointerEvent<SVGSVGElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    ptrs.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const ps = [...ptrs.current.values()];
    if (ps.length === 1) drag.current = { moved: false, x: e.clientX, y: e.clientY, pan: view.pan };
    else if (ps.length === 2 && drag.current) {
      drag.current = { ...drag.current, moved: true, d0: Math.hypot(ps[0].x - ps[1].x, ps[0].y - ps[1].y), z0: view.zoom };
    }
  };
  const move = (e: RPointerEvent<SVGSVGElement>) => {
    if (!ptrs.current.has(e.pointerId) || !drag.current) return;
    ptrs.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const ps = [...ptrs.current.values()];
    const d = drag.current;
    if (ps.length >= 2 && d.d0) {
      const dist = Math.hypot(ps[0].x - ps[1].x, ps[0].y - ps[1].y);
      setView({ ...view, zoom: Math.min(12, Math.max(0.4, (d.z0 ?? 1) * (dist / d.d0))) });
      return;
    }
    const dx = e.clientX - d.x;
    const dy = e.clientY - d.y;
    if (!d.moved && Math.hypot(dx, dy) < 7) return;
    d.moved = true;
    const k = svgPos(e, e.currentTarget).k;
    setView({ ...view, pan: [d.pan[0] - (dx * k) / s, d.pan[1] + (dy * k) / s] });
  };
  const up = (e: RPointerEvent<SVGSVGElement>) => {
    const d = drag.current;
    const was = ptrs.current.size;
    ptrs.current.delete(e.pointerId);
    if (d && !d.moved && was === 1) {
      const { px, py } = svgPos(e, e.currentTarget);
      tap(px, py);
    }
    if (ptrs.current.size === 0) drag.current = null;
    else if (d) {
      const [p] = [...ptrs.current.values()];
      drag.current = { moved: true, x: p.x, y: p.y, pan: view.pan };
    }
  };
  const wheel = (e: RWheelEvent<SVGSVGElement>) => {
    if (!full && !e.ctrlKey) return; // inline: let the page scroll unless it's a pinch-zoom gesture
    setView({ ...view, zoom: Math.min(12, Math.max(0.4, view.zoom * Math.exp(-e.deltaY * 0.0015))) });
  };

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className={`places-map tappable ${full ? 'full' : ''}`}
      role="img"
      aria-label={`Map: Beni has driven ${odo.distance.toFixed(1)} m; ${odo.places.length} places; ${odo.obstacles?.length ?? 0} obstacle cells. Tap a place or the floor to go there; drag to move the map.`}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={up}
      onWheel={wheel}
    >
      <g style={{ stroke: 'var(--border-strong)', strokeWidth: 1 }}>{grid}</g>
      <g>
        {(odo.obstacles ?? []).map(([x, y, src], i) => (
          <rect key={i} x={X(x) - cellPx / 2} y={Y(y) - cellPx / 2} width={cellPx} height={cellPx} rx={cellPx > 6 ? 1.5 : 0} style={{ fill: OBST_COLOR[src] ?? OBST_COLOR.seen, opacity: src === 'seen' ? 0.85 : 0.95 }} />
        ))}
      </g>
      {trail && <polyline points={trail} style={{ fill: 'none', stroke: 'var(--accent)', strokeWidth: 2, opacity: 0.55, strokeLinejoin: 'round' }} />}
      {route && <polyline points={route} style={{ fill: 'none', stroke: 'var(--sky)', strokeWidth: 2.5, strokeDasharray: '6 5', strokeLinejoin: 'round', strokeLinecap: 'round' }} />}
      {nav?.active && nav.goal && (
        <g transform={`translate(${X(nav.goal[0])},${Y(nav.goal[1])})`} style={{ stroke: 'var(--sky)', strokeWidth: 2, fill: 'none' }}>
          <circle r={9} />
          <circle r={3} style={{ fill: 'var(--sky)' }} />
        </g>
      )}
      {odo.places.map((p) => {
        const on = pick === p.name;
        const seen = p.kind === 'seen';
        const x = X(p.x);
        const y = Y(p.y);
        return (
          <g key={`${p.kind ?? 'place'}:${p.name}`} className={`map-mark ${on ? 'on' : ''}`}>
            {seen ? (
              <rect x={x - 5} y={y - 5} width={10} height={10} transform={`rotate(45 ${x} ${y})`} style={{ fill: on ? 'var(--accent)' : 'var(--leaf, #6bb36b)', stroke: 'var(--bg)', strokeWidth: 1.2 }} />
            ) : (
              <circle cx={x} cy={y} r={on ? 7 : 5} style={{ fill: on ? 'var(--accent)' : p.name === 'start' ? 'var(--text-faint)' : 'var(--sky)', stroke: 'var(--bg)', strokeWidth: 1.2 }} />
            )}
            <text x={x + 9} y={y + 4} style={{ fill: on ? 'var(--text)' : 'var(--text-dim)', fontSize: fs, fontWeight: on ? 700 : 400, paintOrder: 'stroke', stroke: 'var(--surface-2)', strokeWidth: 3 }}>
              {p.name}
            </text>
          </g>
        );
      })}
      {pin && (
        <g transform={`translate(${X(pin[0])},${Y(pin[1])})`} style={{ stroke: 'var(--accent)', strokeWidth: 2 }}>
          <circle r={8} style={{ fill: 'none' }} />
          <line x1={-12} x2={12} y1={0} y2={0} />
          <line y1={-12} y2={12} x1={0} x2={0} />
        </g>
      )}
      <g transform={`translate(${X(odo.x)},${Y(odo.y)}) rotate(${odo.heading ?? 0})`}>
        {nav?.ahead_m != null && <line x1={0} y1={-8} x2={0} y2={-8 - nav.ahead_m * s} style={{ stroke: 'var(--accent)', strokeWidth: 1.5, strokeDasharray: '2 3', opacity: 0.7 }} />}
        {odo.robot && odo.robot.half_width * s > 4 && (
          // Beni's real footprint to scale (Open-Beni model): body outline + the two wheels, so you can see the gaps it fits
          <g style={{ pointerEvents: 'none' }}>
            <rect
              x={-odo.robot.half_width * s}
              y={-odo.robot.front * s}
              width={odo.robot.half_width * 2 * s}
              height={(odo.robot.front + odo.robot.back) * s}
              rx={Math.min(odo.robot.half_width * s * 0.6, 7)}
              style={{ fill: 'var(--accent)', fillOpacity: 0.13, stroke: 'var(--accent)', strokeWidth: 1, strokeOpacity: 0.5 }}
            />
            {[-1, 1].map((sgn) => (
              <rect
                key={sgn}
                x={sgn * (odo.robot!.wheel_track / 2) * s - odo.robot!.wheel_radius * s * 0.28}
                y={-odo.robot!.wheel_radius * s}
                width={odo.robot!.wheel_radius * s * 0.56}
                height={odo.robot!.wheel_radius * 2 * s}
                rx={1.5}
                style={{ fill: 'var(--text-faint)', fillOpacity: 0.75 }}
              />
            ))}
          </g>
        )}
        <path d={full ? 'M0,-13 L9,9 L0,4 L-9,9 Z' : 'M0,-10 L7,7 L0,3 L-7,7 Z'} style={{ fill: 'var(--accent)', stroke: 'var(--bg)', strokeWidth: 1.5 }} />
      </g>
      <text x={W - 6} y={H - 6} textAnchor="end" style={{ fill: 'var(--text-faint)', fontSize: fs - 1 }}>
        grid {step} m
      </text>
    </svg>
  );
}

function Legend() {
  return (
    <div className="map-legend xs dim" aria-hidden="true">
      <span>
        <i style={{ background: OBST_COLOR.seen }} /> walls &amp; things
      </span>
      <span>
        <i style={{ background: OBST_COLOR.brake }} /> braked
      </span>
      <span>
        <i style={{ background: OBST_COLOR.bump }} /> bumped
      </span>
      <span>
        <i className="dash" /> route
      </span>
    </div>
  );
}

function NavBar({ nav, onStop }: { nav: NavStatus; onStop: () => void }) {
  return (
    <div className="map-nav" role="status" aria-live="polite">
      <span className="map-nav-dot" aria-hidden="true" />
      <span className="grow">
        <strong>{nav.phase === 'looking' ? 'Looking for a way round' : nav.phase === 'mapping' ? 'Mapping the walls' : `Going to ${nav.label ?? 'the spot'}`}</strong>
        <span className="xs dim"> · {nav.text}</span>
        {nav.blocks ? <span className="xs dim"> · {nav.blocks} obstacle{nav.blocks === 1 ? '' : 's'} so far</span> : null}
      </span>
      <button type="button" className="btn small danger" onClick={onStop}>
        <Icon name="stop" size={14} /> Stop
      </button>
    </div>
  );
}

function useSize(ref: React.RefObject<HTMLElement>, on: boolean): [number, number] {
  const [wh, setWh] = useState<[number, number]>([960, 640]);
  useEffect(() => {
    const el = ref.current;
    if (!on || !el) return;
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect();
      if (r.width > 50 && r.height > 50) setWh([Math.round(r.width), Math.round(r.height)]);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref, on]);
  return wh;
}

export function PlacesMap() {
  // Its own 1 s poll: the drive session only refreshes while a drive control is on screen.
  const [odo, setOdo] = useState<OdometryStatus | null>(null);
  const last = useRef<OdometryStatus | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        // the obstacle cells (up to 4000) only come back when they changed
        const o = await api.places(last.current?.obstacles ? last.current.obstacles_rev : undefined);
        if (o.obstacles_unchanged && last.current) o.obstacles = last.current.obstacles;
        last.current = o;
        if (alive) setOdo(o);
      } catch {
        /* gateway restarting: keep the last map */
      }
    };
    void tick();
    const id = setInterval(() => void tick(), 1000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [retry, setRetry] = useState<null | { label: string; fn: () => Promise<unknown> }>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const [pick, setPick] = useState<string | null>(null);
  const [pin, setPin] = useState<[number, number] | null>(null);
  const [view, setView] = useState<View>({ zoom: 1, pan: [0, 0] });
  const [full, setFull] = useState(false);
  const [seenResult, setSeenResult] = useState<number>(0);
  const fullRef = useRef<HTMLDivElement>(null);
  const [fw, fh] = useSize(fullRef, full);

  useEffect(() => {
    if (!full) return;
    const k = (e: KeyboardEvent) => e.key === 'Escape' && setFull(false);
    window.addEventListener('keydown', k);
    return () => window.removeEventListener('keydown', k);
  }, [full]);

  const run = async (label: string, fn: () => Promise<unknown>, done?: (r: unknown) => string | null, anyway?: () => Promise<unknown>) => {
    setBusy(label);
    setErr(null);
    setMsg(null);
    setRetry(null);
    try {
      const r = await fn();
      const fresh = (r as { places?: OdometryStatus }).places;
      const next = fresh && !Array.isArray(fresh) ? fresh : Array.isArray((r as OdometryStatus).places) ? (r as OdometryStatus) : null;
      if (next) setOdo(next);
      setMsg(done ? done(r) : null);
    } catch (e) {
      const m = (e as Error).message;
      setErr(m);
      if (anyway && /too dark|isn.t working/i.test(m)) setRetry({ label, fn: anyway });
    } finally {
      setBusy(null);
    }
  };

  if (!odo || odo.heading == null) {
    return <p className="sm dim">Beni’s position shows up here once it’s connected and reporting its heading.</p>;
  }
  const nav = odo.nav ?? null;
  const driving = !!nav?.active;
  const picked = pick ? odo.places.find((p) => p.name === pick) : undefined;
  const pinInfo = pin
    ? (() => {
        const dx = pin[0] - odo.x;
        const dy = pin[1] - odo.y;
        const b = (((Math.atan2(dx, dy) * 180) / Math.PI - (odo.heading ?? 0) + 540) % 360) - 180;
        return { dist: Math.hypot(dx, dy), bearing: b };
      })()
    : null;
  const seen = odo.places.filter((p) => p.kind === 'seen');
  const named = odo.places.filter((p) => p.kind !== 'seen');
  const nObst = odo.obstacles?.length ?? 0;
  const stopGoing = async () => {
    await brain.stop().catch(() => undefined); // ends the brain's drive there (it holds the drive)
    await api.driveEstop().catch(() => undefined);
  };
  const started = () => 'On its way: watch the map.';
  const goPlace = (p: PlaceInfo) =>
    run(`go:${p.name}`, () => api.placesGo(p.name), started, () => api.placesGo(p.name, true));
  const goPin = (xy: [number, number]) =>
    run('go:pin', () => api.placesGoPoint(xy[0], xy[1]), started, () => api.placesGoPoint(xy[0], xy[1], true)).then(() => setPin(null));
  const lock = !!busy || driving;
  const result = !driving && nav?.result && nav.ended && nav.ended > seenResult && Date.now() - nav.ended < 5 * 60_000 ? nav.result : null;

  const row = (p: PlaceInfo) => (
    <li key={`${p.kind ?? 'place'}:${p.name}`} className={`row between ${pick === p.name ? 'picked' : ''}`}>
      <button type="button" className="place-name" onClick={() => (setPick(p.name), setPin(null))}>
        {p.kind === 'seen' ? <span className="seen-dot" aria-hidden /> : <Icon name="map" size={16} />} <strong>{p.name}</strong>{' '}
        <span className="xs dim">{p.distance < 0.15 ? 'here' : `${p.distance.toFixed(1)} m · ${way(p.bearing)}`}</span>
      </button>
      <span className="row" style={{ gap: 6 }}>
        <button type="button" className="btn small primary" disabled={lock || p.distance < 0.15} onClick={() => void goPlace(p)}>
          {busy === `go:${p.name}` ? 'Starting…' : 'Go'}
        </button>
        {p.kind !== 'seen' && (
          <button type="button" className="btn small" disabled={lock} onClick={() => void run(`here:${p.name}`, () => api.placesEdit('here_is', p.name), () => `Position set to “${p.name}”.`)}>
            I’m here
          </button>
        )}
        {p.name !== 'start' && (
          <button type="button" className="btn small ghost" aria-label={`Forget ${p.name}`} disabled={lock} onClick={() => void run(`forget:${p.name}`, () => api.placesEdit('forget', p.name))}>
            <Icon name="x" size={14} />
          </button>
        )}
      </span>
    </li>
  );

  const mapProps = {
    odo,
    pick,
    pin,
    view,
    setView,
    onPlace: (p: PlaceInfo) => {
      setPin(null);
      setPick(p.name === pick ? null : p.name);
    },
    onPoint: (xy: [number, number]) => {
      setPick(null);
      setPin(xy);
    },
  };

  const actionBar = (
    <div className="map-action" aria-live="polite">
      {picked ? (
        <>
          <span className="grow">
            <strong>{picked.name}</strong> <span className="xs dim">{picked.distance.toFixed(1)} m · {way(picked.bearing)}{picked.kind === 'seen' ? ' · Beni saw it' : ''}</span>
          </span>
          <button type="button" className="btn small primary" disabled={lock || picked.distance < 0.15} onClick={() => void goPlace(picked)}>
            {busy === `go:${picked.name}` ? 'Starting…' : picked.kind === 'seen' ? 'Go to it' : 'Go here'}
          </button>
          <button type="button" className="btn small ghost" onClick={() => setPick(null)}>
            Cancel
          </button>
        </>
      ) : pin && pinInfo ? (
        <>
          <span className="grow">
            Target · <span className="xs dim">{pinInfo.dist.toFixed(1)} m · {way(pinInfo.bearing)}</span>
          </span>
          <button type="button" className="btn small primary" disabled={lock || pinInfo.dist < 0.2} onClick={() => void goPin(pin)}>
            {busy === 'go:pin' ? 'Starting…' : 'Drive here'}
          </button>
          <button type="button" className="btn small ghost" onClick={() => setPin(null)}>
            Cancel
          </button>
        </>
      ) : (
        <span className="xs dim">Tap a place or the floor to go there. Beni drives round what’s on the map. Drag to move, pinch to zoom.</span>
      )}
    </div>
  );

  const zoomBtns = (
    <div className="map-zoom" role="group" aria-label="Zoom">
      <button type="button" className="btn small ghost" aria-label="Zoom in" onClick={() => setView({ ...view, zoom: Math.min(12, view.zoom * 1.4) })}>
        <Icon name="plus" size={16} />
      </button>
      <button type="button" className="btn small ghost" aria-label="Zoom out" onClick={() => setView({ ...view, zoom: Math.max(0.4, view.zoom / 1.4) })}>
        <Icon name="minus" size={16} />
      </button>
      <button type="button" className="btn small ghost" onClick={() => setView({ zoom: 1, pan: [0, 0] })} disabled={view.zoom === 1 && !view.pan[0] && !view.pan[1]}>
        Fit
      </button>
    </div>
  );

  const status = (
    <>
      {driving && nav && <NavBar nav={nav} onStop={() => void stopGoing()} />}
      {busy === 'scan' && (
        <button type="button" className="btn danger places-stop" onClick={() => void stopGoing()}>
          <Icon name="stop" size={16} /> Stop Beni
        </button>
      )}
      {nav?.dark && !driving && (
        <Callout kind="warn" icon="moon">
          {nav.dark[0].toUpperCase() + nav.dark.slice(1)}, so map drives wait for some light (Beni can still turn and map the walls).
        </Callout>
      )}
      {result && (
        <Callout icon="info">
          <span className="grow">{result}</span>{' '}
          <button type="button" className="btn small ghost" onClick={() => setSeenResult(nav?.ended ?? Date.now())}>
            OK
          </button>
        </Callout>
      )}
      {msg && !driving && !result && (
        <p className="xs dim" role="status">
          {msg}
        </p>
      )}
      {err && (
        <Callout kind="warn" icon="alert">
          {err}
          {retry && (
            <div className="row" style={{ gap: 8, marginTop: 6 }}>
              <button type="button" className="btn small" onClick={() => void run(retry.label, retry.fn, started)}>
                Drive anyway (slow, may bump)
              </button>
            </div>
          )}
        </Callout>
      )}
    </>
  );

  const tools = (
    <div className="row wrap" style={{ gap: 8 }}>
      <button type="button" className="btn small primary" disabled={lock} onClick={() => void run('walls', () => api.placesWalls(), () => 'Turning round to map the walls…')}>
        <Icon name="map" size={16} /> {nav?.kind === 'walls' && driving ? 'Mapping…' : 'Map the walls'}
      </button>
      <button type="button" className="btn small" disabled={lock} title="Beni drives around on its own to map the whole area" onClick={() => void run('explore', () => api.placesExplore(), () => 'Exploring: Beni is mapping the area…', () => api.placesExplore(true))}>
        <Icon name="map" size={16} /> {nav?.kind === 'explore' && driving ? 'Exploring…' : 'Explore & map'}
      </button>
      <button type="button" className="btn small" disabled={lock} onClick={() => void run('scan', () => api.placesScan(true), (r) => (r as { result: string }).result)}>
        <Icon name="eye" size={16} /> {busy === 'scan' ? 'Looking round…' : 'Scan for things'}
      </button>
      {nObst > 0 && (
        <button type="button" className="btn small ghost" disabled={lock} onClick={() => void run('clearobst', () => api.placesEdit('clear_obstacles'), () => 'Forgot the obstacles.')}>
          Clear obstacles
        </button>
      )}
      {seen.length > 0 && (
        <button type="button" className="btn small ghost" disabled={lock} onClick={() => void run('clear', () => api.placesEdit('clear_seen'), () => 'Cleared what Beni saw.')}>
          Clear seen things
        </button>
      )}
    </div>
  );

  return (
    <div className="stack">
      <div className="map-wrap">
        <MapSvg {...mapProps} W={360} H={270} />
        <div className="map-overlay-btns">
          <button type="button" className="btn small ghost map-expand" aria-label="Open the map full screen" onClick={() => setFull(true)}>
            <Icon name="expand" size={16} />
          </button>
        </div>
      </div>
      <Legend />
      {actionBar}
      {status}
      {tools}
      {odo.notice && <Callout icon="info">{odo.notice}</Callout>}
      <ul className="places-list">{named.map(row)}</ul>
      {seen.length > 0 && (
        <>
          <div className="xs dim" style={{ fontWeight: 700 }}>
            Things Beni saw
          </div>
          <ul className="places-list">{seen.map(row)}</ul>
        </>
      )}
      <form
        className="row"
        style={{ gap: 8 }}
        onSubmit={(e) => {
          e.preventDefault();
          const n = name.trim();
          if (n) void run('remember', () => api.placesEdit('remember', n), () => `Remembered “${n.toLowerCase()}”.`).then(() => setName(''));
        }}
      >
        <input className="input grow" placeholder="Name this spot (e.g. sofa)" value={name} maxLength={40} onChange={(e) => setName(e.target.value)} aria-label="Place name" />
        <button type="submit" className="btn small" disabled={!name.trim() || !!busy}>
          Remember
        </button>
      </form>
      <div className="row between">
        <p className="xs faint grow">
          {odo.tracking?.source
            ? `Using Beni’s own ${odo.tracking.source === 'camera' ? 'camera tracking' : 'wheel odometry'} (about a second behind): ${odo.distance.toFixed(1)} m driven on this map.`
            : `Dead reckoning from Beni’s wheels and heading: ${odo.distance.toFixed(1)} m driven on this map.`}{' '}
          Walls come from Beni’s depth camera (about 2 m range) while it stands. Positions of seen things are rough guesses.
        </p>
        <button
          type="button"
          className="btn small ghost"
          disabled={lock}
          onClick={() => {
            if (!confirmReset) {
              setConfirmReset(true);
              setTimeout(() => setConfirmReset(false), 4000);
              return;
            }
            setConfirmReset(false);
            void run('reset', () => api.placesEdit('reset'), () => 'New map: this spot is “start”.');
          }}
        >
          {confirmReset ? 'Tap again: forget all places' : 'New map'}
        </button>
      </div>
      {full &&
        createPortal(
          <div className="map-full-screen" role="dialog" aria-modal="true" aria-label="Map">
            <div className="map-full-head">
              <h3 className="row grow" style={{ gap: 6, whiteSpace: 'nowrap' }}>
                <Icon name="map" size={18} /> Map
              </h3>
              {zoomBtns}
              <button type="button" className="btn small" aria-label="Close the map" onClick={() => setFull(false)}>
                <Icon name="x" size={16} /> Close
              </button>
            </div>
            <div className="map-full-body" ref={fullRef}>
              <MapSvg {...mapProps} W={fw} H={fh} full />
            </div>
            <div className="map-full-foot stack">
              <Legend />
              {actionBar}
              {status}
              {tools}
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
