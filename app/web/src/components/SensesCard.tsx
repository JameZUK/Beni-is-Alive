// What Beni feels and sees by itself (gateway beni/senses.py): the hand it sees right now, the latest gestures
// and touches with what happened, and "Pretend" buttons that send a test one through its action (so Claude's
// reaction can be tried without Beni). The full set-up (actions, the gesture lab) is Settings > Senses.
import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { api, type SenseEvent } from '../api';
import { useNow } from '../hooks';
import { useDriveSession } from '../lib/driveSession';
import { emojiOf, refreshSenses, senseVerb, useSenses, useSensesLive } from '../lib/senses';
import { useApp } from '../store';
import { Icon } from './Icon';

const PRETEND = ['g102', 'g101', 'g107', 't201', 't204'];

function ago(ts: number, now: number): string {
  const s = Math.max(0, Math.round((now - ts) / 1000));
  return s < 5 ? 'just now' : s < 60 ? `${s} s ago` : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`;
}

export function SenseRow({ ev, now }: { ev: SenseEvent; now: number }) {
  return (
    <li className={`sense-row k-${ev.kind} ${ev.sim ? 'sim' : ''}`}>
      <span className="sense-emoji" aria-hidden>
        {emojiOf(ev.icon)}
      </span>
      <span className="grow sense-what">
        <span className="sense-name">{ev.name}</span>
        <span className="sense-sub">
          {senseVerb(ev.kind)} {ago(ev.ts, now)}
          {ev.far && ' · from afar'}
          {ev.did ? ` · ${ev.did}` : ev.action === 'brain' && ev.kind !== 'motion' ? ' · Claude' : ''}
        </span>
      </span>
      {ev.sim && <span className="msg-sense-tag">test</span>}
    </li>
  );
}

export function SensesCard({ pretend = true }: { pretend?: boolean }) {
  useSensesLive(1500);
  const status = useSenses((s) => s.status);
  const feed = useSenses((s) => s.feed);
  const error = useSenses((s) => s.error);
  const now = useNow(1000);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const ready = useApp((s) => s.link?.state === 'ready');
  const drive = useDriveSession().status;
  // Beni's touch and gesture senses only run while it stands (live 2026-11-19: nothing at all while folded)
  const folded = ready && drive?.robot_state !== 3 && drive?.robot_state !== 1;
  const standUp = async () => {
    setBusy('stand');
    setMsg(null);
    try {
      await api.egoStand(15);
    } catch (e) {
      setMsg((e as Error).message);
    }
    setBusy(null);
  };
  const recent = feed.filter((e) => e.kind !== 'motion').slice(-5).reverse();
  const live = status?.live;
  const items = status ? [...status.gestures, ...status.touches] : [];
  const test = async (key: string) => {
    setBusy(key);
    setMsg(null);
    try {
      await api.sensesTest(key);
      await refreshSenses();
    } catch (e) {
      setMsg((e as Error).message);
    }
    setBusy(null);
  };
  return (
    <section className="card senses-card" aria-label="What Beni feels and sees">
      <div className="card-head">
        <h3 className="grow">
          <span className="row" style={{ gap: 6 }}>
            <Icon name="hand" size={18} /> Feels &amp; sees
          </span>
        </h3>
        <Link className="btn small ghost" to="/settings/senses">
          Set up
        </Link>
      </div>
      {folded && (
        <div className="sense-folded">
          <span className="sm">Beni only feels touches and sees gestures while it is standing.</span>
          <button type="button" className="btn small" disabled={!!busy} onClick={() => void standUp()}>
            {busy === 'stand' ? 'Standing up…' : 'Stand for 15 min'}
          </button>
        </div>
      )}
      <div className={`sense-live ${live && live.raw ? 'on' : ''}`} aria-live="polite">
        {!status ? (
          <span className="dim sm">{error ? 'Senses aren’t available right now.' : 'Loading…'}</span>
        ) : live && live.raw ? (
          <>
            <span className="sense-emoji big" aria-hidden>
              {live.event ? emojiOf(items.find((i) => i.key === live.event)?.icon ?? 'hand') : '🖐️'}
            </span>
            <span className="grow">
              <span className="sense-name">Sees {live.name}</span>
              <span className="sense-meter" aria-label={`${Math.round(live.conf * 100)} percent sure`}>
                <span style={{ width: `${Math.round(live.conf * 100)}%` }} />
              </span>
            </span>
          </>
        ) : (
          <span className="dim sm">{status.reading ? 'No hand in view right now.' : 'Not reading Beni’s senses (Beni isn’t connected).'}</span>
        )}
      </div>
      {recent.length ? (
        <ul className="sense-feed">
          {recent.map((e) => (
            <SenseRow key={e.id} ev={e} now={now} />
          ))}
        </ul>
      ) : (
        <p className="sm dim">Nothing yet. Stroke Beni’s head or show it a thumbs-up.</p>
      )}
      {pretend && (
        <details className="sense-pretend">
          <summary>Pretend (test Claude’s reactions)</summary>
          <div className="chip-row">
            {PRETEND.map((k) => {
              const it = items.find((i) => i.key === k);
              return (
                <button key={k} type="button" className="chip" disabled={!!busy || !it} onClick={() => void test(k)}>
                  {emojiOf(it?.icon)} {it?.name ?? k}
                </button>
              );
            })}
          </div>
          {msg && <p className="sm err">{msg}</p>}
        </details>
      )}
    </section>
  );
}

/** A short-lived bubble by Beni's face when it sees a gesture or feels a touch. */
export function SensePop() {
  const last = useSenses((s) => s.last);
  const [show, setShow] = useState(false);
  useEffect(() => {
    if (!last || Date.now() - last.at > 4000) return;
    setShow(true);
    const t = setTimeout(() => setShow(false), 3200);
    return () => clearTimeout(t);
  }, [last]);
  if (!last || !show) return null;
  return (
    <span className={`sense-pop k-${last.ev.kind}`} role="status" aria-label={`Beni ${senseVerb(last.ev.kind)} ${last.ev.name}`}>
      <span aria-hidden>{emojiOf(last.ev.icon)}</span> {last.ev.name}
    </span>
  );
}
