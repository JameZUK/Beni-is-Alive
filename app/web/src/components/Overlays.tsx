// App-wide overlays: typed-confirmation dialog, toasts, connection banner.
import { useEffect, useId, useRef, useState } from 'react';
import { dismissToast, useApp } from '../store';
import { Icon } from './Icon';

export function ConfirmDialog() {
  const req = useApp((s) => s.confirm);
  const ref = useRef<HTMLDialogElement>(null);
  const [typed, setTyped] = useState('');
  const inputId = useId();
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (req && !d.open) {
      setTyped('');
      d.showModal();
    } else if (!req && d.open) d.close();
  }, [req]);
  const ok = !!req && typed.trim() === req.path;
  return (
    <dialog
      ref={ref}
      className="sheet"
      aria-labelledby={`${inputId}-t`}
      onCancel={(e) => {
        e.preventDefault();
        req?.resolve(false);
      }}
    >
      {req && (
        <form
          className="sheet-body"
          method="dialog"
          onSubmit={(e) => {
            e.preventDefault();
            if (ok) req.resolve(true);
          }}
        >
          <div className="row">
            <span className="icon-wrap" style={{ color: 'var(--danger)' }}>
              <Icon name="alert" size={26} />
            </span>
            <h2 id={`${inputId}-t`}>{req.title}</h2>
          </div>
          <p className="dim small">
            This is a <strong style={{ color: 'var(--danger)' }}>destructive</strong> command. It can reset, unpair or reconfigure Beni and may not be reversible.
            {req.body ? ` ${req.body}` : ''}
          </p>
          <div className="field">
            <label htmlFor={inputId}>
              Type <code style={{ color: 'var(--text)' }}>{req.path}</code> to confirm
            </label>
            <input
              id={inputId}
              className="input mono"
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              aria-invalid={typed.length > 0 && !ok}
              autoFocus
            />
          </div>
          <div className="row" style={{ justifyContent: 'flex-end' }}>
            <button type="button" className="btn ghost" onClick={() => req.resolve(false)}>
              Cancel
            </button>
            <button type="submit" className="btn danger solid" disabled={!ok}>
              Run {req.path}
            </button>
          </div>
        </form>
      )}
    </dialog>
  );
}

export function Toasts() {
  const toasts = useApp((s) => s.toasts);
  return (
    <div className="toasts" role="status" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.kind}`}>
          <span className="dot" aria-hidden="true" />
          <div className="grow">
            <div>{t.text}</div>
            {t.detail && <div className="detail">{t.detail}</div>}
          </div>
          <button type="button" className="icon-btn" style={{ width: 32, height: 32 }} aria-label="Dismiss" onClick={() => dismissToast(t.id)}>
            <Icon name="x" size={16} />
          </button>
        </div>
      ))}
    </div>
  );
}

export function useCountdown(target?: number): number | undefined {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!target) return;
    const t = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(t);
  }, [target]);
  return target ? Math.max(0, Math.ceil((target - now) / 1000)) : undefined;
}
