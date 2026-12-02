import { useId, type KeyboardEvent, type ReactNode } from 'react';
import { NavLink } from 'react-router';
import type { Danger } from '../api/types';
import { Icon, type IconName } from './Icon';

export function Card({ title, sub, actions, children, className = '', id }: { title?: ReactNode; sub?: ReactNode; actions?: ReactNode; children?: ReactNode; className?: string; id?: string }) {
  return (
    <section className={`card ${className}`} id={id} aria-label={typeof title === 'string' ? title : undefined}>
      {(title || actions) && (
        <div className="card-head">
          <div className="grow">
            {title && <h3>{title}</h3>}
            {sub && <div className="sub">{sub}</div>}
          </div>
          {actions && <div className="row">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

/** One status line that keeps its place: empty until there is something to say, so nothing below it ever moves. */
export function StatusLine({ children, tone = 'dim', className = '' }: { children?: ReactNode; tone?: 'dim' | 'err' | 'ok' | 'warn'; className?: string }) {
  return (
    <p className={`status-line ${tone} ${className}`} role={tone === 'err' ? 'alert' : 'status'}>
      {children}
    </p>
  );
}

export function PageHead({ title, sub, actions }: { title: string; sub?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h2>{title}</h2>
        {sub && <p>{sub}</p>}
      </div>
      {actions && <div className="row">{actions}</div>}
    </div>
  );
}

export function SectionTitle({ children, actions }: { children: ReactNode; actions?: ReactNode }) {
  return (
    <h3 className="section-title">
      <span>{children}</span>
      {actions}
    </h3>
  );
}

export function Stat({ label, value, unit, title }: { label: string; value: ReactNode; unit?: string; title?: string }) {
  return (
    <div className="stat" title={title}>
      <span className="label">{label}</span>
      <span className="value">
        {value}
        {unit && <small> {unit}</small>}
      </span>
    </div>
  );
}

export function Switch({ checked, onChange, label, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button
      type="button"
      role="switch"
      className="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
    />
  );
}

export function SwitchRow({ title, sub, checked, onChange, disabled }: { title: string; sub?: ReactNode; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <div className="switch-row">
      <div className="grow">
        <div>{title}</div>
        {sub && <div className="small dim">{sub}</div>}
      </div>
      <Switch checked={checked} onChange={onChange} label={title} disabled={disabled} />
    </div>
  );
}

export interface ChipOption<T> {
  value: T;
  label: ReactNode;
  disabled?: boolean;
  title?: string;
}

/** Single-choice chip group (radiogroup semantics, arrow keys move between chips). */
export function ChipGroup<T extends string | number>({ label, options, value, onChange, scroll, disabled }: { label: string; options: ChipOption<T>[]; value: T | undefined; onChange: (v: T) => void; scroll?: boolean; disabled?: boolean }) {
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp'].includes(e.key)) return;
    const enabled = options.filter((o) => !o.disabled);
    const idx = enabled.findIndex((o) => o.value === value);
    const delta = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : -1;
    const next = enabled[(idx + delta + enabled.length) % enabled.length];
    if (next) {
      e.preventDefault();
      onChange(next.value);
      const btn = (e.currentTarget.querySelector(`[data-v="${String(next.value)}"]`) as HTMLButtonElement | null);
      btn?.focus();
    }
  };
  return (
    <div className={`chips ${scroll ? 'scroll' : ''}`} role="radiogroup" aria-label={label} onKeyDown={onKey}>
      {options.map((o) => {
        const on = o.value === value;
        return (
          <button
            key={String(o.value)}
            type="button"
            role="radio"
            className="chip"
            aria-checked={on}
            tabIndex={on || (!options.some((x) => x.value === value) && o === options.find((x) => !x.disabled)) ? 0 : -1}
            disabled={disabled || o.disabled}
            title={o.title}
            data-v={String(o.value)}
            onClick={() => onChange(o.value)}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

export function Badge({ kind = '', children, title }: { kind?: string; children: ReactNode; title?: string }) {
  return (
    <span className={`badge ${kind}`} title={title}>
      {children}
    </span>
  );
}

export function DangerBadge({ danger }: { danger?: Danger }) {
  if (!danger) return null;
  const title = danger === 'read' ? 'No side effects' : danger === 'control' ? 'Changes behaviour (reversible)' : 'Destructive: needs typed confirmation';
  return (
    <Badge kind={danger} title={title}>
      {danger}
    </Badge>
  );
}

export function Meter({ value, max = 100, kind, label }: { value: number | undefined; max?: number; kind?: 'ok' | 'warn' | 'danger'; label: string }) {
  const pct = value === undefined ? 0 : Math.max(0, Math.min(100, (value / max) * 100));
  return (
    <div className={`meter ${kind ?? ''}`} role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={max} aria-valuenow={value ?? 0}>
      <span style={{ width: `${pct}%` }} />
    </div>
  );
}

export function Empty({ icon = 'info', title, children }: { icon?: IconName; title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <div className="icon-wrap">
        <Icon name={icon} size={26} />
      </div>
      <h3>{title}</h3>
      {children && <div className="small">{children}</div>}
    </div>
  );
}

export function Callout({ kind = '', icon = 'info', children }: { kind?: '' | 'warn' | 'danger'; icon?: IconName; children: ReactNode }) {
  return (
    <div className={`callout ${kind}`} role={kind ? 'note' : undefined}>
      <Icon name={icon} size={18} />
      <div className="grow">{children}</div>
    </div>
  );
}

export function KV({ items }: { items: [ReactNode, ReactNode][] }) {
  return (
    <dl className="kv">
      {items.map(([k, v], i) => (
        <div key={i} style={{ display: 'contents' }}>
          <dt>{k}</dt>
          <dd>{v ?? '—'}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Segmented({ items, label }: { items: { to: string; label: string; icon?: IconName; end?: boolean }[]; label: string }) {
  return (
    <nav className="segmented" aria-label={label}>
      {items.map((it) => (
        <NavLink key={it.to} to={it.to} end={it.end} className={({ isActive }) => (isActive ? 'active' : '')}>
          {it.icon && <Icon name={it.icon} size={18} />}
          {it.label}
        </NavLink>
      ))}
    </nav>
  );
}

export function Field({ label, hint, children, htmlFor }: { label: ReactNode; hint?: ReactNode; children: ReactNode; htmlFor?: string }) {
  return (
    <div className="field">
      <label htmlFor={htmlFor}>{label}</label>
      {children}
      {hint && <div className="hint">{hint}</div>}
    </div>
  );
}

export function Slider({ label, value, min, max, step = 1, onChange, format, disabled }: { label: string; value: number; min: number; max: number; step?: number; onChange: (v: number) => void; format?: (v: number) => string; disabled?: boolean }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>
        <span className="grow">{label}</span>
        <span className="mono" style={{ color: 'var(--text)' }}>
          {format ? format(value) : value}
        </span>
      </label>
      <input
        id={id}
        className="range"
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(Number(e.target.value))}
      />
    </div>
  );
}

export function StatusDot({ kind }: { kind: 'ok' | 'warn' | 'error' | 'rec' | '' }) {
  return <span className={`status-dot ${kind}`} aria-hidden="true" />;
}

export function SignalBars({ level, label }: { level: number; label: string }) {
  return (
    <svg width="22" height="16" viewBox="0 0 22 16" role="img" aria-label={label}>
      {[0, 1, 2, 3].map((i) => (
        <rect
          key={i}
          x={i * 6}
          y={12 - i * 4}
          width="4"
          height={4 + i * 4}
          rx="1"
          fill={i < level ? 'var(--ok)' : 'var(--surface-3)'}
        />
      ))}
    </svg>
  );
}

export function BatteryGlyph({ percent, charging }: { percent?: number; charging?: boolean }) {
  const p = percent ?? 0;
  const color = percent === undefined ? 'var(--text-faint)' : p <= 15 ? 'var(--danger)' : p <= 30 ? 'var(--warn)' : 'var(--ok)';
  return (
    <svg width="30" height="16" viewBox="0 0 30 16" aria-hidden="true">
      <rect x="1" y="1" width="25" height="14" rx="4" fill="none" stroke="currentColor" strokeOpacity="0.5" strokeWidth="1.5" />
      <rect x="27.5" y="5" width="2" height="6" rx="1" fill="currentColor" fillOpacity="0.5" />
      <rect x="3" y="3" width={Math.max(0, (21 * p) / 100)} height="10" rx="2" fill={color} />
      {charging && <path d="M14.5 2.5 10 9h3.5l-1 4.5L17 7h-3.5z" fill="var(--text)" stroke="var(--surface)" strokeWidth="0.8" />}
    </svg>
  );
}

export function Spinner({ size = 18 }: { size?: number }) {
  return (
    <svg className="spin" width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" />
      <path d="M21 12a9 9 0 0 0-9-9" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}
