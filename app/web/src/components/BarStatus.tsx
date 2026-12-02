// The status end of every page bar (the app's top bar and Talk's own): mock/sim badge, the "Update" pill, a STOP
// button while this device has Beni standing, the connection chip and the alerts chip. All of it sits IN the bar,
// so nothing appearing here ever pushes the page down or covers it (the old standing bar and floating connection
// banner did).
import { useEffect, useRef, useState } from 'react';
import { api, gateway, gatewayFetch } from '../api';
import { apiBase } from '../api/transport';
import { awayMode, onPhoneGateway, phoneReconnect, type ReconnectState } from '../lib/native';
import { driveSession, useDriveSession } from '../lib/driveSession';
import { STREAM } from '../lib/derive';
import { useApp, useStream } from '../store';
import { Icon, type IconName } from './Icon';
import { useCountdown } from './Overlays';
import { usePageBar } from './PageBar';
import { AlertsChip } from './StatusAlerts';
import { Badge } from './ui';

/** Beni is up. Under this device's control (you walked away from Drive): one tap STOPs it. Up for any other reason
 *  (the brain, a game, a reconnect left it standing): one tap sits it down, from any page. */
export function StandingStop() {
  const { status } = useDriveSession();
  const robot = useStream(STREAM.robot)?.value as Record<string, number> | undefined;
  const standing = status?.state === 'armed' || status?.state === 'paused';
  const upright = robot?.robotState === 1 || robot?.robotState === 3;
  if (!(standing && driveSession.mine)) {
    if (!standing && !upright) return null;
    return (
      <button type="button" className="bar-sit" title="Beni is standing: tap to sit it down" aria-label="Sit Beni down" onClick={() => void driveSession.act(api.driveDisarm)}>
        <Icon name="lock" size={15} /> Sit
      </button>
    );
  }
  return (
    <button
      type="button"
      className="bar-stop"
      title={status?.state === 'paused' ? 'Beni is standing, e-stopped. Sit it down from Drive.' : 'Beni is standing under your control: tap to stop it'}
      aria-label="STOP Beni (it is standing under your control)"
      onClick={() => void driveSession.act(api.driveEstop)}
    >
      <Icon name="octagon" size={16} /> STOP
    </button>
  );
}

/** Gateway / Beni connection, only when something is wrong: a chip in the bar, the details and the fix in its
 *  pop-over. */
export function ConnectionChip() {
  const ws = useApp((s) => s.ws);
  const link = useApp((s) => s.link);
  const authExpired = useApp((s) => s.authExpired);
  const secs = useCountdown(ws.phase === 'closed' ? ws.nextRetryAt : undefined);
  const [grace, setGrace] = useState(true); // don't flash "connecting" during a normal start
  const [open, setOpen] = useState(false);
  const [lease, setLease] = useState<ReconnectState | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const reconnect = phoneReconnect();
  const onPhone = onPhoneGateway();
  useEffect(() => {
    const t = setTimeout(() => setGrace(false), 1500);
    return () => clearTimeout(t);
  }, []);
  // is another phone already putting Beni back on the Wi-Fi? (only while the pop-over is open)
  const away = ws.phase === 'open' && !!link && link.state !== 'ready';
  useEffect(() => {
    if (!open || !away) return;
    let alive = true;
    const load = () =>
      gatewayFetch(`${apiBase()}/onboard/reconnect`)
        .then((r) => (r.ok ? (r.json() as Promise<ReconnectState>) : null))
        .then((j) => alive && setLease(j), () => undefined);
    void load();
    const t = setInterval(load, 3000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [open, away]);
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    window.addEventListener('pointerdown', away);
    return () => window.removeEventListener('pointerdown', away);
  }, [open]);
  type Action = { label: string; run: () => void; disabled?: boolean };
  let c: { tone: 'danger' | 'warn' | 'info'; icon: IconName | 'spin'; label: string; text: string; detail?: string; action?: Action; more?: Action[]; hint?: string } | null = null;
  if (authExpired) c = { tone: 'danger', icon: 'lock', label: 'Signed out', text: 'Your sign-in has expired.', action: { label: 'Sign in', run: () => location.reload() } };
  else if (ws.phase === 'connecting' && ws.attempt === 0) c = grace ? null : { tone: 'info', icon: 'spin', label: 'Connecting', text: 'Saying hello to Beni’s gateway…' };
  else if (ws.phase === 'closed' || (ws.phase === 'connecting' && ws.attempt > 0))
    c = {
      tone: 'danger',
      icon: 'cloudOff',
      label: 'Offline',
      text: `Lost touch with Beni’s gateway${ws.phase === 'closed' && secs !== undefined ? ` · trying again in ${secs} s` : ' · reconnecting…'}`,
      detail: `Gateway connection: ${ws.phase}, attempt ${ws.attempt}${ws.lastError ? `, ${ws.lastError}` : ''}`,
      action: { label: 'Retry', run: () => gateway.reconnectNow(), disabled: ws.phase !== 'closed' },
      ...awayOffer(onPhone),
    };
  else if (ws.phase === 'open' && link && link.state !== 'ready' && onPhone)
    c = {
      tone: link.state === 'error' ? 'danger' : 'warn',
      icon: 'spin',
      label: 'No Beni',
      text: 'Not through to Beni over its hotspot yet: it may be asleep, switched off or out of range.',
      detail: `Beni link: ${link.state}${link.error ? ` (${link.error})` : ''}`,
    };
  else if (ws.phase === 'open' && link && link.state !== 'ready')
    c = {
      tone: link.state === 'error' ? 'danger' : 'warn',
      icon: 'spin',
      label: 'Beni away',
      text: 'Beni isn’t answering yet: it may be asleep, switched off, or back on its own hotspot after a restart.',
      detail: `Beni link: ${link.state}${link.error ? ` (${link.error})` : ''}`,
      action: reconnect ? { label: 'Reconnect Beni with this phone', run: reconnect, disabled: !!lease?.busy } : undefined,
    };
  if (!c) return null;
  return (
    <div className="alerts-chip-wrap align-right in-bar conn-chip" ref={ref}>
      <button type="button" className={`alerts-chip chip-bar ${c.tone}`} aria-expanded={open} aria-label={`Connection: ${c.text}`} title={c.detail ?? c.text} onClick={() => setOpen(!open)}>
        {c.icon === 'spin' ? <span className="notice-spinner" aria-hidden /> : <Icon name={c.icon} size={16} />}
        <span className="alerts-chip-text">{c.label}</span>
      </button>
      {open && (
        <div className="alerts-pop" role="dialog" aria-label="Connection">
          <p className="conn-text">{c.text}</p>
          {c.detail && <p className="xs faint">{c.detail}</p>}
          {away && lease?.busy && (
            <p className="xs conn-lease">
              {lease.name} is reconnecting Beni{lease.left_s ? ` (up to ${lease.left_s} s)` : ''}…
            </p>
          )}
          {away && !reconnect && <p className="xs dim">To put Beni back on the Wi-Fi, tap Reconnect in the Beni app on an Android phone.</p>}
          {c.action && (
            <button type="button" className="btn small primary" disabled={c.action.disabled} onClick={c.action.run}>
              {c.action.label}
            </button>
          )}
          {c.hint && <p className="xs dim">{c.hint}</p>}
          {c.more && (
            <div className="conn-more">
              {c.more.map((a) => (
                <button key={a.label} type="button" className="btn small" disabled={a.disabled} onClick={a.run}>
                  {a.label}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** Can't reach the home gateway, inside the Android app: offer away mode (the gateway on this phone, straight to
 *  Beni over its hotspot) and its demo. */
function awayOffer(onPhone: boolean): { more?: { label: string; run: () => void }[]; hint?: string } {
  const a = awayMode();
  if (!a || onPhone) return {};
  if (!a.info.ready)
    return { hint: 'Away from home? Open this app once on your home Wi-Fi and it saves what away mode needs.', more: [{ label: 'Try the demo', run: a.demo }] };
  return {
    hint: 'Away from home? Away mode runs Beni’s gateway on this phone and connects straight to Beni over its hotspot.',
    more: [
      { label: 'Use away mode', run: a.start },
      { label: 'Try the demo', run: a.demo },
    ],
  };
}

/** The gateway is running on this phone (away mode, or its demo): say so, and the way back home. */
export function AwayChip() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const off = (e: PointerEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    window.addEventListener('pointerdown', off);
    return () => window.removeEventListener('pointerdown', off);
  }, [open]);
  if (!onPhoneGateway()) return null;
  const a = awayMode();
  const demo = a?.info.mode === 'sim';
  return (
    <div className="alerts-chip-wrap align-right in-bar away-chip" ref={ref}>
      <button type="button" className="alerts-chip chip-bar info" aria-expanded={open} aria-label={demo ? 'Demo mode' : 'Away mode'} onClick={() => setOpen(!open)}>
        <Icon name="phone" size={16} />
        <span className="alerts-chip-text">{demo ? 'Demo' : 'Away'}</span>
      </button>
      {open && (
        <div className="alerts-pop" role="dialog" aria-label={demo ? 'Demo mode' : 'Away mode'}>
          <p className="conn-text">{demo ? 'Demo mode: a simulated Beni, run by the gateway on this phone.' : 'Away mode: Beni’s gateway is running on this phone, connected straight to Beni over its hotspot.'}</p>
          {!demo && a && !a.info.claudeKey && <p className="xs dim">Talking to Beni needs a Claude API key: open this app once at home to sync it, or add one in the phone app’s settings.</p>}
          {a && (
            <button type="button" className="btn small primary" onClick={a.stop}>
              Back to the home gateway
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function BarStatus() {
  const mode = useApp((s) => (s.mock ? 'mock' : (s.ws.hello?.mode ?? s.health?.mode)));
  const swUpdate = useApp((s) => s.swUpdate);
  const own = usePageBar((s) => s.own); // Drive has its own Sit/STOP and messages
  return (
    <>
      {mode && mode !== 'live' && !onPhoneGateway() && (
        <Badge kind={mode === 'mock' ? 'accent' : 'info'} title={mode === 'mock' ? 'In-browser mock: no gateway involved' : 'Gateway simulator: no real Beni'}>
          {mode}
        </Badge>
      )}
      {swUpdate && (
        <button type="button" className="pill" onClick={swUpdate} title="A new version of the app is ready">
          <Icon name="update" size={16} /> Update
        </button>
      )}
      {!own.stop && <StandingStop />}
      <AwayChip />
      <ConnectionChip />
      {!own.alerts && <AlertsChip info bar align="right" />}
    </>
  );
}
