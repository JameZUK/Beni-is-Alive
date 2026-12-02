// What Beni wants you to know right now: its health faults (gateway beni/faults.py: "Too dark", "Battery
// under 25 %", ...), its refusals, a low battery, whether its obstacle avoidance is working, and a bump it just had.
// One list (useAlerts), shown two ways: StatusAlerts = the full boxes (Home), AlertsChip = a compact chip in a fixed
// slot that opens a pop-over (Talk bar, Drive video), so alerts coming and going never move the controls.
// Info notes (the harmless start-up beeps, gateway beni/bootlog.py) are only on Home, and can be dismissed.
import { useEffect, useRef, useState } from 'react';
import { apiBase, transport } from '../api/transport';
import { useBattery } from '../hooks';
import { STREAM } from '../lib/derive';
import { useDriveSession } from '../lib/driveSession';
import { useStream } from '../store';
import { Icon, type IconName } from './Icon';
import { Callout } from './ui';

interface Fault {
  code: string;
  title: string;
  detail: string;
  severity: string | null;
}
/** Beni explaining a refusal (hms/action_request): shown for a while, the phone buzzes if Beni asks. */
interface Prompt extends Fault {
  action: string | number;
  ts: number;
  age_ms: number;
}

export interface AlertItem {
  key: string;
  kind: 'danger' | 'warn' | 'info';
  icon: IconName;
  title: string;
  detail: string;
  code?: string;
}

function useFaults(): { faults: Fault[]; prompts: Prompt[] } {
  const snap = useStream(STREAM.hmsActive);
  const [faults, setFaults] = useState<Fault[]>([]);
  const [prompts, setPrompts] = useState<Prompt[]>([]);
  useEffect(() => {
    let alive = true;
    const load = () =>
      transport
        .fetch(`${apiBase()}/faults`, { cache: 'no-store' })
        .then((r) => (r.ok ? r.json() : null))
        .then(
          (j: { active: Fault[]; prompts?: Prompt[] } | null) => {
            if (!alive || !j) return;
            setFaults(j.active);
            const fresh = (j.prompts ?? []).filter((p) => p.age_ms < 30000);
            setPrompts((old) => {
              if (fresh.some((p) => p.action === 'vibrate' && !old.some((o) => o.ts === p.ts))) navigator.vibrate?.(200);
              return fresh;
            });
          },
          () => undefined,
        );
    load();
    const id = setInterval(load, 4000); // fault events also trigger a reload (below)
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [snap?.ts]);
  return { faults, prompts };
}

interface BootGlitch {
  code: string;
  label: string;
  explanation: string;
  asserts: number;
  sounds: string[];
}
interface BootLog {
  available: boolean;
  sortie?: string;
  uptime_s?: number | null;
  glitches?: BootGlitch[];
}
const BOOT_NOTE_S = 15 * 60; // the start-up beeps note shows for the first 15 minutes after a boot

/** This boot's harmless start-up glitches (gateway /api/faults/boot), for the first minutes after power-on. */
function useBootLog(): BootLog | null {
  const [b, setB] = useState<BootLog | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () =>
      transport
        .fetch(`${apiBase()}/faults/boot`, { cache: 'no-store' })
        .then((r) => (r.ok ? r.json() : null))
        .then((j: BootLog | null) => alive && j && setB(j), () => undefined);
    load();
    const id = setInterval(load, 60000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);
  return b;
}

const dismissKey = (sortie?: string) => `beni.bootnote.${sortie ?? ''}`;
function dismissed(sortie?: string): boolean {
  try {
    return sessionStorage.getItem(dismissKey(sortie)) === '1';
  } catch {
    return false;
  }
}
export function dismissBootNote(sortie?: string) {
  try {
    sessionStorage.setItem(dismissKey(sortie), '1');
  } catch {
    /* private mode: it just comes back */
  }
}

/** Everything worth telling the person, most urgent first. */
export function useAlerts(drive = true, info = false): AlertItem[] {
  const { faults, prompts } = useFaults();
  const boot = useBootLog();
  const bat = useBattery();
  const { status } = useDriveSession();
  const out: AlertItem[] = [];
  const bump = status?.bump && status.bump.age_ms < 30000 ? status.bump : null;
  if (drive && bump)
    out.push({ key: 'bump', kind: 'danger', icon: 'alert', title: 'Bump!', detail: `Beni ran into something ${Math.max(1, Math.round(bump.age_ms / 1000))} s ago (${bump.source}). Check it and its surroundings.` });
  if (bat.percent !== undefined && bat.percent <= 15 && !bat.charging)
    out.push({ key: 'battery', kind: 'danger', icon: 'battery', title: `Battery low (${Math.round(bat.percent)}%)`, detail: 'Pop Beni on its charger.' });
  const av = status?.avoidance;
  if (drive && av?.known && av.requested && !av.on) {
    const dark = status?.lux != null && status.lux < 15;
    out.push({
      key: 'avoid',
      kind: 'warn',
      icon: 'eye',
      title: dark ? 'Too dark: obstacle avoidance off' : 'Obstacle avoidance off',
      detail: `Beni won’t brake for things in its way, so drive carefully; the brain drives slowly and stops if it bumps into something.${dark ? ` Light ${status?.lux} lux; it needs 15: turn a light on.` : ''}`,
    });
  }
  prompts.forEach((p) => out.push({ key: `p${p.ts}`, kind: 'warn', icon: 'info', title: `Beni says no: ${p.title}`, detail: p.detail, code: p.code }));
  const glitch = new Map((boot?.glitches ?? []).map((g) => [g.code, g]));
  const starting = boot?.uptime_s != null && boot.uptime_s < 60;
  faults.forEach((f) => {
    if (drive && f.code === '0xF0080002' && out.some((a) => a.key === 'avoid')) return; // "too dark" is said above
    if (starting && (f.code === '0xF0080003' || glitch.has(f.code))) {
      // Beni raises this every boot before its avoidance is ready: not an alarm (gateway beni/bootlog.py)
      out.push({ key: f.code, kind: 'info', icon: 'info', title: 'Start-up glitch (harmless)', detail: 'Beni checks its obstacle avoidance before that system is ready. It clears by itself in a few seconds.', code: f.code });
      return;
    }
    out.push({ key: f.code, kind: f.severity === 'fatal' || f.severity === 'error' ? 'danger' : 'warn', icon: 'alert', title: f.title, detail: f.detail, code: f.code });
  });
  if (info && boot?.glitches?.length && (boot.uptime_s ?? Infinity) < BOOT_NOTE_S && !dismissed(boot.sortie)) {
    const beeps = boot.glitches.filter((g) => g.sounds.length);
    const g = beeps[0] ?? boot.glitches[0];
    out.push({
      key: `boot-${boot.sortie}`,
      kind: 'info',
      icon: 'info',
      title: beeps.length ? `Those sad beeps at start-up: ${g.label.toLowerCase()}` : g.label,
      detail: g.explanation,
      code: g.code,
    });
  }
  return out;
}

/** The full alert boxes (Home), with the dismissible info notes. */
export function StatusAlerts({ drive = true }: { drive?: boolean }) {
  const items = useAlerts(drive, true);
  const [, setHidden] = useState(0);
  return (
    <>
      {items.map((a) => (
        <Callout key={a.key} kind={a.kind === 'info' ? '' : a.kind} icon={a.icon}>
          <strong>{a.title}.</strong> {a.detail}{' '}
          {a.code && (
            <span className="xs faint" title="Beni's fault code">
              {a.code}
            </span>
          )}
          {a.key.startsWith('boot-') && (
            <button
              type="button"
              className="btn small ghost"
              onClick={() => {
                dismissBootNote(a.key.slice(5));
                setHidden((n) => n + 1);
              }}
            >
              Got it
            </button>
          )}
        </Callout>
      ))}
    </>
  );
}

/** A compact chip in a fixed slot: the most urgent alert and a count; tap for the details in a pop-over. So
 * alerts coming and going never move the controls. `bar` makes it a normal flow item (the top bar / a toolbar)
 * rather than an absolutely-placed overlay chip; `info` includes the dismissible start-up notes. */
export function AlertsChip({ drive = true, info = false, align = 'left', bar = false }: { drive?: boolean; info?: boolean; align?: 'left' | 'right'; bar?: boolean }) {
  const items = useAlerts(drive, info);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: PointerEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    window.addEventListener('pointerdown', close);
    return () => window.removeEventListener('pointerdown', close);
  }, [open]);
  useEffect(() => {
    if (!items.length) setOpen(false);
  }, [items.length]);
  if (!items.length) return null;
  const top = items[0];
  const worst = items.some((a) => a.kind === 'danger') ? 'danger' : items.some((a) => a.kind === 'warn') ? 'warn' : 'info';
  return (
    <div className={`alerts-chip-wrap align-${align} ${bar ? 'in-bar' : ''}`} ref={ref}>
      <button type="button" className={`alerts-chip ${worst}${bar ? ' chip-bar' : ''}`} aria-expanded={open} aria-label={`Status: ${top.title}${items.length > 1 ? ` and ${items.length - 1} more` : ''}`} onClick={() => setOpen((o) => !o)} title={top.detail}>
        <Icon name={top.icon} size={15} />
        <span className="alerts-chip-text">{top.title}</span>
        {items.length > 1 && <span className="alerts-chip-more">+{items.length - 1}</span>}
      </button>
      {open && (
        <div className="alerts-pop" role="dialog" aria-label="What Beni wants you to know">
          {items.map((a) => (
            <Callout key={a.key} kind={a.kind === 'info' ? '' : a.kind} icon={a.icon}>
              <strong>{a.title}.</strong> {a.detail}
              {a.key.startsWith('boot-') && (
                <button type="button" className="btn small ghost" onClick={() => { dismissBootNote(a.key.slice(5)); setOpen(false); }}>
                  Got it
                </button>
              )}
            </Callout>
          ))}
        </div>
      )}
    </div>
  );
}
