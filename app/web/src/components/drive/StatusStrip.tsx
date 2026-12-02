// What Drive tells you, in the app's one page bar (like every tab): Beni's drive state is the bar's status line
// (driveSub), and everything the drive wants to say (e-stop, who is driving, follow, map progress, Beni's alerts,
// confirmations) is ONE prioritised list behind the bar's message chip (DriveMsgChip), the same chip and pop-over
// the other tabs use for alerts. The connection is the bar's connection chip, as everywhere. The chip has a fixed
// slot in the bar, so nothing here ever moves a control.
import { useEffect, useRef, useState } from 'react';
import { api, type NavStatus } from '../../api';
import { useBattery } from '../../hooks';
import { brain } from '../../lib/brain';
import { dismissToast, useApp } from '../../store';
import { HoldButton } from '../HoldButton';
import { Icon, type IconName } from '../Icon';
import { useAlerts } from '../StatusAlerts';
import type { FollowCtl } from '../TrackHud';
import { GEARS, type DriveCtl } from './DriveControls';

type Tone = 'danger' | 'warn' | 'info' | 'ok' | 'dim';
export interface DriveMsg {
  key: string;
  tone: Tone;
  title: string;
  detail?: string;
  /** the chip's icon (Beni's alerts bring their own; the rest go by tone) */
  icon?: IconName;
  action?: { label: string; run: () => void; danger?: boolean };
  hold?: { label: string; run: () => void };
  idle?: boolean;
}

/** The map's drive-to / explore / map-the-walls progress, polled cheaply (obstacles only when they change). */
export function useNavStatus(): NavStatus | null {
  const [nav, setNav] = useState<NavStatus | null>(null);
  const rev = useRef<number | undefined>(undefined);
  useEffect(() => {
    let alive = true;
    const tick = async () => {
      if (document.visibilityState !== 'visible') return;
      try {
        const r = await api.places(rev.current);
        if (!alive) return;
        rev.current = r.obstacles_rev;
        setNav(r.nav ?? null);
      } catch {
        /* gateway restarting: keep the last state */
      }
    };
    void tick();
    const id = setInterval(() => void tick(), 1500);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);
  return nav;
}

const NAV_RESULT_MS = 12000;

export function useDriveMessages(c: DriveCtl, f: FollowCtl, nav: NavStatus | null): DriveMsg[] {
  const toasts = useApp((s) => s.toasts);
  const alerts = useAlerts(true, false);
  const bat = useBattery().percent;
  const out: DriveMsg[] = [];
  const t = toasts[toasts.length - 1];
  if (t) {
    out.push({ key: `t${t.id}`, tone: t.kind === 'error' ? 'danger' : t.kind === 'warn' ? 'warn' : t.kind === 'ok' ? 'ok' : 'info', title: t.text, detail: t.detail, action: { label: 'OK', run: () => dismissToast(t.id) } });
  }
  // the connection is the bar's connection chip (as on every tab), so it isn't repeated here
  if (c.paused) out.push({ key: 'estop', tone: 'danger', title: 'Tap Resume to drive, or Sit', detail: 'E-STOP: Beni is holding still with its brakes on.' });
  if (c.error) out.push({ key: 'err', tone: 'warn', title: c.error });
  if (nav?.active) {
    const what = nav.kind === 'explore' ? 'Exploring' : nav.kind === 'walls' ? 'Mapping the walls' : nav.phase === 'looking' ? 'Looking for a way round' : `Going to ${nav.label ?? 'the spot'}`;
    out.push({
      key: 'nav',
      tone: 'info',
      title: `${what}${nav.text ? ` · ${nav.text}` : ''}`,
      detail: nav.blocks ? `${nav.blocks} obstacle${nav.blocks === 1 ? '' : 's'} so far. The route is on the map.` : 'The route is on the map.',
      action: { label: 'Stop', danger: true, run: () => void brain.stop().catch(() => undefined).then(() => api.driveEstop().catch(() => undefined)) },
    });
  } else if (nav?.result && nav.ended && Date.now() - nav.ended < NAV_RESULT_MS) {
    out.push({ key: 'navres', tone: 'ok', title: nav.result });
  }
  if (f.standFor) out.push({ key: 'stand', tone: 'warn', title: 'Beni must stand first', detail: 'Follow and Side make Beni drive after them.', hold: { label: 'Hold to stand', run: () => void f.standAndGo() }, action: { label: 'Cancel', run: f.cancelStand } });
  if (c.loose)
    out.push({ key: 'loose', tone: 'warn', title: 'Beni is standing on its own: Sit, or hold Take over', detail: 'Something left Beni up (a chat, a game, a reconnect). Sit folds it right here.', action: { label: 'Sit', run: () => void c.sit() } });
  if (c.standing && !c.mine && c.status?.owner) {
    const who = c.status.owner === 'brain' ? 'Beni’s brain is driving' : c.status.owner === 'ego' ? 'Beni is being itself' : 'Another device is driving';
    out.push({ key: 'owner', tone: 'info', title: who, detail: 'STOP and Sit still work here.', action: { label: 'Take control', run: () => void c.takeover() } });
  }
  const notice = c.status?.follow?.notice;
  if (notice && notice.age_ms < 6000) out.push({ key: 'fnotice', tone: 'info', title: notice.text });
  if (c.following) out.push({ key: 'fol', tone: 'info', title: `Following ${c.who} · move the drive stick to take over`, detail: 'Beni drives itself after them.', action: { label: 'Stop', run: () => void f.choose('off') } });
  alerts.forEach((a) => out.push({ key: `a-${a.key}`, tone: a.kind === 'danger' ? 'danger' : a.kind === 'warn' ? 'warn' : 'info', title: a.title, detail: a.detail, icon: a.icon }));
  if (c.watching) out.push({ key: 'watch', tone: 'info', title: `Watching ${c.who} · the camera stays on them`, detail: 'You keep driving.', action: { label: 'Stop', run: () => void f.choose('off') } });
  if (f.msg) out.push({ key: 'fmsg', tone: 'warn', title: f.msg });
  if (c.standing && bat !== undefined && bat < 40) out.push({ key: 'lowbat', tone: 'warn', title: `Battery ${Math.round(bat)}%: no jumps or flips`, detail: 'Beni refuses tricks when it is low.' });
  if (!out.length) {
    if (!c.ready) out.push({ key: 'idle', idle: true, tone: 'dim', title: 'Beni is not connected' });
    else if (c.armed && c.mine) out.push({ key: 'idle', idle: true, tone: 'ok', title: 'Driving · release the stick to stop', detail: `${GEARS[c.gear]} gear.` });
    else if (c.armed) out.push({ key: 'idle', idle: true, tone: 'ok', title: 'Beni is standing' });
    else out.push({ key: 'idle', idle: true, tone: 'dim', title: 'Folded · hold Stand up for 2 s to drive', detail: 'The sticks unlock once Beni is standing.' });
  }
  return out;
}

/** Beni's drive state, for the page bar's status line: short, so it fits under the title on a phone. */
export function useDriveSub(c: DriveCtl): string {
  const bat = useBattery().percent;
  const pct = bat !== undefined ? ` · ${Math.round(bat)}%` : '';
  if (!c.ready) return 'Offline · not connected';
  if (c.paused) return `E-STOP · holding still${pct}`;
  if (c.armed && c.following) return `Following ${c.who || 'someone'}${pct}`;
  if (c.armed && !c.mine) return `Standing · ${c.status?.owner === 'brain' ? 'the brain drives' : 'not yours'}${pct}`;
  if (c.armed) return `Driving · ${GEARS[c.gear]} gear${pct}`;
  if (c.loose) return `Standing on its own${pct}`;
  return `Folded${pct}`;
}

function MsgActions({ m }: { m: DriveMsg }) {
  return (
    <>
      {m.hold && (
        <HoldButton className="d-msg-act go" onHeld={m.hold.run}>
          {m.hold.label}
        </HoldButton>
      )}
      {m.action && (
        <button type="button" className={`d-msg-act ${m.action.danger ? 'danger' : ''}`} onClick={m.action.run}>
          {m.action.label}
        </button>
      )}
    </>
  );
}

/** The bar's message chip on Drive: the same chip and pop-over as the alerts chip on the other tabs, holding the
 *  drive's whole list (with each message's action). Idle hints aren't messages: the bar's status line and the
 *  Stand up button already say them. */
export function DriveMsgChip({ msgs }: { msgs: DriveMsg[] }) {
  const list = msgs.filter((m) => !m.idle);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: PointerEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    window.addEventListener('pointerdown', close);
    window.addEventListener('keydown', esc);
    return () => {
      window.removeEventListener('pointerdown', close);
      window.removeEventListener('keydown', esc);
    };
  }, [open]);
  const n = list.length;
  useEffect(() => {
    if (!n) setOpen(false);
  }, [n]);
  if (!n) return null;
  const top = list[0];
  const worst = list.some((m) => m.tone === 'danger') ? 'danger' : list.some((m) => m.tone === 'warn') ? 'warn' : 'info';
  return (
    <div className="alerts-chip-wrap align-right in-bar" ref={ref}>
      <button type="button" className={`alerts-chip ${worst} chip-bar`} aria-expanded={open} aria-label={`Beni says: ${top.title}${n > 1 ? `, and ${n - 1} more` : ''}. Tap for details.`} title={top.detail} onClick={() => setOpen(!open)}>
        <Icon name={top.icon ?? (top.tone === 'danger' || top.tone === 'warn' ? 'alert' : top.tone === 'ok' ? 'check' : 'info')} size={15} />
        <span className="alerts-chip-text" role="status">
          {top.title}
        </span>
        {n > 1 && <span className="alerts-chip-more">+{n - 1}</span>}
      </button>
      {open && (
        <div className="alerts-pop d-msgs" role="dialog" aria-label="What Beni is telling you">
          {list.map((m) => (
            <div key={m.key} className="d-msg">
              <span className={`d-dot ${m.tone}`} aria-hidden="true" />
              <div className="d-msg-text">
                <strong>{m.title}</strong>
                {m.detail && <span>{m.detail}</span>}
              </div>
              <MsgActions m={m} />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
