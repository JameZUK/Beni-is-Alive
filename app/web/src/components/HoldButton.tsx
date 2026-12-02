// A button that acts only after it is held (Stand up is 2 s, as in the official app; tricks are 1 s). Pointer or
// keyboard (Enter / Space) can hold it; letting go, leaving the button or losing focus cancels. The fill shows
// progress (--hold-fill sets its colour).
import { useEffect, useRef, useState } from 'react';

const HOLD_MS = 2000;

export function HoldButton({ onHeld, disabled, children, ms = HOLD_MS, className = 'btn primary' }: { onHeld: () => void; disabled?: boolean; children: React.ReactNode; ms?: number; className?: string }) {
  const [progress, setProgress] = useState(0);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  const cancel = () => {
    if (timer.current) clearInterval(timer.current);
    timer.current = null;
    setProgress(0);
  };
  const start = () => {
    if (disabled) return;
    const t0 = performance.now();
    timer.current = setInterval(() => {
      const p = (performance.now() - t0) / ms;
      if (p >= 1) {
        cancel();
        onHeld();
      } else setProgress(p);
    }, 50);
  };
  useEffect(() => cancel, []);
  return (
    <button
      type="button"
      className={className}
      disabled={disabled}
      onPointerDown={start}
      onPointerUp={cancel}
      onPointerLeave={cancel}
      onPointerCancel={cancel}
      onKeyDown={(e) => {
        if ((e.key === 'Enter' || e.key === ' ') && !e.repeat) {
          e.preventDefault();
          start();
        }
      }}
      onKeyUp={(e) => (e.key === 'Enter' || e.key === ' ') && cancel()}
      onBlur={cancel}
      onContextMenu={(e) => e.preventDefault()}
      style={{
        backgroundImage: progress ? `linear-gradient(90deg, var(--hold-fill, rgba(255,255,255,.35)) ${progress * 100}%, transparent 0)` : undefined,
        userSelect: 'none',
        WebkitUserSelect: 'none',
        WebkitTouchCallout: 'none',
        touchAction: 'none',
      }}
    >
      {children}
    </button>
  );
}
