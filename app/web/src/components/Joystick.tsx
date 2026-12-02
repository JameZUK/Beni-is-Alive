// On-screen joystick. Display only for now: the RC/motion packet is not decoded yet (plan §8,
// phase 7), so nothing is transmitted. Locked by default; springs back to centre on release
// (dead-man behaviour), output scaled by the speed cap.
import { useCallback, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { shapeVec } from '../lib/stick';

export interface StickValue {
  x: number; // -1..1, right positive
  y: number; // -1..1, forward positive
}

export function Joystick({ locked, cap, onChange, size = 200, label = 'Drive joystick', expo = 1.8, deadzone = 0.06 }: { locked: boolean; cap: number; onChange?: (v: StickValue) => void; size?: number; label?: string; expo?: number; deadzone?: number }) {
  const [v, setV] = useState<StickValue>({ x: 0, y: 0 });
  const ref = useRef<HTMLDivElement>(null);
  const active = useRef<number | null>(null);

  // Shape the OUTPUT (the knob still follows the finger): a small centre deadzone, then an expo curve on the
  // magnitude — tiny moves stay gentle for fine control and you only reach full speed near the rim. This is
  // what makes the sticks feel controllable instead of twitchy; `cap` still sets the ceiling.
  const shape = useCallback(
    (nv: StickValue): StickValue => {
      const [x, y] = shapeVec(nv.x, nv.y, expo, deadzone);
      return { x: x * cap, y: y * cap };
    },
    [cap, expo, deadzone],
  );

  const update = useCallback(
    (nv: StickValue) => {
      setV(nv);
      onChange?.(shape(nv));
    },
    [onChange, shape],
  );

  const fromPointer = (e: PointerEvent<HTMLDivElement>) => {
    const r = ref.current!.getBoundingClientRect();
    const cx = r.left + r.width / 2;
    const cy = r.top + r.height / 2;
    let x = (e.clientX - cx) / (r.width / 2);
    let y = -(e.clientY - cy) / (r.height / 2);
    const m = Math.hypot(x, y);
    if (m > 1) {
      x /= m;
      y /= m;
    }
    update({ x, y });
  };

  const release = () => {
    active.current = null;
    update({ x: 0, y: 0 });
  };

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (locked) return;
    const step = 0.25;
    const map: Record<string, [number, number]> = { ArrowUp: [0, step], ArrowDown: [0, -step], ArrowLeft: [-step, 0], ArrowRight: [step, 0] };
    if (e.key === ' ' || e.key === 'Escape') {
      e.preventDefault();
      release();
      return;
    }
    const d = map[e.key];
    if (!d) return;
    e.preventDefault();
    update({ x: Math.max(-1, Math.min(1, v.x + d[0])), y: Math.max(-1, Math.min(1, v.y + d[1])) });
  };

  const knob = size * 0.34;
  const travel = (size - knob) / 2;
  const out = shape(v);
  return (
    <div
      ref={ref}
      className={`joystick ${locked ? 'locked' : ''}`}
      style={{ width: size, height: size }}
      role="slider"
      aria-label={`${label}${locked ? ' (locked)' : ''}`}
      aria-disabled={locked}
      aria-valuetext={`x ${out.x.toFixed(2)}, y ${out.y.toFixed(2)}`}
      tabIndex={locked ? -1 : 0}
      onKeyDown={onKey}
      onKeyUp={(e) => {
        if (e.key.startsWith('Arrow')) release();
      }}
      onBlur={release}
      onPointerDown={(e) => {
        if (locked) return;
        active.current = e.pointerId;
        e.currentTarget.setPointerCapture(e.pointerId);
        fromPointer(e);
      }}
      onPointerMove={(e) => {
        if (locked || active.current !== e.pointerId) return;
        fromPointer(e);
      }}
      onPointerUp={release}
      onPointerCancel={release}
      onLostPointerCapture={release}
    >
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
        <circle cx={size / 2} cy={size / 2} r={size / 2 - 2} fill="var(--surface-2)" stroke="var(--border-strong)" strokeWidth="2" />
        <circle cx={size / 2} cy={size / 2} r={(size / 2) * cap} fill="var(--accent-soft)" stroke="var(--accent-line)" strokeDasharray="4 5" />
        <line x1={size / 2} y1={12} x2={size / 2} y2={size - 12} stroke="var(--border)" />
        <line x1={12} y1={size / 2} x2={size - 12} y2={size / 2} stroke="var(--border)" />
      </svg>
      <div
        className="knob"
        style={{
          width: knob,
          height: knob,
          transform: `translate(${v.x * travel}px, ${-v.y * travel}px)`,
        }}
      />
    </div>
  );
}
