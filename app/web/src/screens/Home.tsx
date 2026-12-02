// Home: a one-screen dashboard (approved redesign, design/beni-mock HomePhone / HomeIpad). Beni's status card,
// a camera peek, the last thing Beni said, eight things to do, and "Behind the scenes" (every technical detail
// the old dashboard had) in a sheet: inline as a summary on wide screens. Two columns from 720 px.
import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router';
import { api, gatewayFetch } from '../api';
import { apiBase } from '../api/transport';
import { BeniFace } from '../components/BeniFace';
import { CommandButton, useCommand } from '../components/Command';
import { Icon, type IconName } from '../components/Icon';
import { Sheet } from '../components/Sheet';
import { Badge, BatteryGlyph, Meter, SignalBars, Stat, StatusDot } from '../components/ui';
import { useBattery, useLinkQuality, useNow, useRecording, useStorage, useTracking } from '../hooks';
import { useBrain } from '../lib/brain';
import { build, CMD } from '../lib/commands';
import { findNumber, STREAM } from '../lib/derive';
import { formatBytes, formatClock, formatTime, timeAgo } from '../lib/format';
import { useBeniMood } from '../lib/mood';
import { savePref } from '../lib/prefs';
import { toast, useApp, useStream } from '../store';

function StatusCard() {
  const mood = useBeniMood();
  const bat = useBattery();
  const rec = useRecording();
  const trk = useTracking();
  const ear = useBrain((s) => s.status?.ear);
  return (
    <section className="h-card h-status" aria-label="Beni">
      <div className="h-status-top">
        <BeniFace mood={mood.mood} size={84} recording={mood.recording} title={`Beni: ${mood.label}`} />
        <div className="h-status-text">
          <h2 className="h-mood">{mood.label}</h2>
          <p className="h-detail">{mood.detail ?? (ear?.listening ? 'say “Beni Beni” or tap Talk' : 'tap Talk to chat')}</p>
          <div className="h-chips">
            <span className="h-chip" title={bat.percent === undefined ? 'No battery data yet' : `Battery ${Math.round(bat.percent)}%${bat.charging ? ', charging' : ''}`}>
              <BatteryGlyph percent={bat.percent} charging={bat.charging} /> {bat.percent === undefined ? '—' : `${Math.round(bat.percent)}%`}
            </span>
            {rec.recording && (
              <span className="h-chip rec">
                <StatusDot kind="rec" /> {rec.elapsedS !== undefined ? formatClock(rec.elapsedS) : 'REC'}
              </span>
            )}
            {trk.enabled && (
              <span className="h-chip">
                <Icon name="tracking" size={15} /> Following
              </span>
            )}
            {ear?.listening && (
              <span className="h-chip ear" title="Beni listens on its own microphone for “Beni Beni”">
                <Icon name="ear" size={15} /> Listening
              </span>
            )}
          </div>
        </div>
      </div>
      <div className="h-actions">
        <Link to="/talk" className="btn primary">
          <Icon name="chat" size={20} /> Talk to Beni
        </Link>
        <Link to="/drive" className="btn">
          <Icon name="drive" size={20} /> Drive
        </Link>
      </div>
    </section>
  );
}

/** A still from Beni's camera every few seconds (lighter than streaming video on the home screen). */
function CameraPeek() {
  const ready = useApp((s) => s.link?.state === 'ready');
  const mock = useApp((s) => s.mock);
  const [tick, setTick] = useState(0);
  const [ok, setOk] = useState(false);
  useEffect(() => {
    if (!ready) return;
    const t = setInterval(() => document.visibilityState === 'visible' && setTick((x) => x + 1), 4000);
    return () => clearInterval(t);
  }, [ready]);
  return (
    <Link to="/drive" className="peek" aria-label="Open the live view">
      {ready && !mock && (
        <img src={`${apiBase()}/snapshot.jpg?w=640&t=${tick}`} alt="What Beni sees" onLoad={() => setOk(true)} onError={() => setOk(false)} style={{ opacity: ok ? 1 : 0 }} />
      )}
      {(!ok || !ready || mock) && (
        <div className="peek-empty">
          <Icon name="camera" size={28} />
          <span>{ready ? 'Waking the camera…' : 'Camera asleep'}</span>
        </div>
      )}
      <span className="peek-badge">
        <span className={`peek-dot ${ok ? 'on' : ''}`} /> {ok ? 'Live peek · tap to drive' : 'Camera · tap to drive'} <Icon name="chevronRight" size={14} />
      </span>
    </Link>
  );
}

const TONE: Record<string, string> = { accent: 'var(--accent)', mint: 'var(--mint)', sun: 'color-mix(in srgb, var(--sun) 78%, #a86a00)', berry: 'var(--berry)', sky: 'var(--sky)' };

/** A compact tile: a coloured icon over a short label (the longer hint is its tooltip). */
function Tile({ to, onClick, icon, title, sub, tone = 'accent', disabled, pressed }: { to?: string; onClick?: () => void; icon: IconName; title: string; sub?: string; tone?: string; disabled?: boolean; pressed?: boolean }) {
  const style = { ['--tone' as string]: TONE[tone] ?? TONE.accent };
  const body = (
    <>
      <span className="h-tile-ic">
        <Icon name={icon} size={20} />
      </span>
      <span className="h-tile-t">{title}</span>
      {sub && <span className="h-tile-s">{sub}</span>}
    </>
  );
  return to ? (
    <Link to={to} className="h-tile" style={style} title={sub}>
      {body}
    </Link>
  ) : (
    <button type="button" className="h-tile" style={style} title={sub} onClick={onClick} disabled={disabled} aria-pressed={pressed}>
      {body}
    </button>
  );
}

function ThingsToDo() {
  const rec = useRecording();
  const record = useCommand(CMD.record);
  const [dancing, setDancing] = useState(false);
  // Beni dances to its own beat (gateway: brain choreography). Runs as the brain, so it stands up by itself
  // and refuses while another device is driving.
  const dance = async () => {
    setDancing(true);
    try {
      const r = await gatewayFetch(`${apiBase()}/brain/dance`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ style: 'groove' }) });
      const j = (await r.json().catch(() => ({}))) as { detail?: string; result?: string };
      if (!r.ok) toast('error', j.detail ?? `HTTP ${r.status}`);
    } catch (e) {
      toast('error', String(e));
    }
    setDancing(false);
  };
  const [docking, setDocking] = useState(false);
  // Beni's own docking mission: retrace the way home, find the dock by its lights, reverse on, sit.
  const goCharge = async () => {
    setDocking(true);
    try {
      const r = await gatewayFetch(`${apiBase()}/dock`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'start' }) });
      const j = (await r.json().catch(() => ({}))) as { detail?: string; result?: string };
      toast(r.ok ? 'info' : 'error', r.ok ? (j.result ?? 'Going home') : (j.detail ?? `HTTP ${r.status}`));
    } catch (e) {
      toast('error', String(e));
    }
    setDocking(false);
  };
  const navigate = useNavigate();
  // open Drive straight on one of its tool tabs (it remembers the last tab in this pref)
  const driveTab = (tab: string) => () => {
    savePref('beni.drive.tool', tab);
    navigate('/drive');
  };
  return (
    <section className="h-todo" aria-label="Things to do">
      <h3 className="home-h">Things to do</h3>
      <div className="h-tiles">
        <Tile
          icon={rec.recording ? 'stop' : 'record'}
          tone="berry"
          title={rec.recording ? (rec.elapsedS !== undefined ? formatClock(rec.elapsedS) : 'Stop') : 'Record'}
          sub={rec.recording ? 'Stop recording' : 'Record a video, saved on Beni'}
          pressed={!!rec.recording}
          disabled={record.noSchema}
          onClick={() => record.run((f) => build.record(f, !rec.recording), { label: rec.recording ? 'Stop recording' : 'Start recording' })}
        />
        <Tile icon="tracking" tone="mint" title="Follow me" sub="Pick someone in the live view and Beni follows them" onClick={driveTab('follow')} />
        <Tile to="/drive" icon="star" tone="sun" title="Tricks" sub="Jumps and flips (Drive › Tricks)" />
        <Tile icon="music" tone="berry" title={dancing ? 'Dancing…' : 'Dance!'} sub="Beni’s own groove" disabled={dancing} onClick={() => void dance()} />
        <Tile icon="home" tone="sky" title={docking ? 'Going…' : 'Go charge'} sub="Back to the dock by itself" disabled={docking} onClick={() => void goCharge()} />
        <Tile to="/games" icon="games" tone="sky" title="Games" sub="Play with Beni" />
        <Tile to="/gallery" icon="gallery" tone="accent" title="Gallery" sub="Photos and videos" />
        <Tile icon="speaker" tone="mint" title="Sounds" sub="Sound effects, eyes and the intercom (Drive › Sound)" onClick={driveTab('sound')} />
      </div>
    </section>
  );
}

function LastChat() {
  const log = useBrain((s) => s.status?.log);
  const last = [...(log ?? [])].reverse().find((e) => e.kind === 'beni' && e.text);
  const now = useNow(30000);
  return (
    <Link to="/talk" className="last-chat">
      <BeniFace mood={last ? 'speaking' : 'awake'} size={34} />
      <span className="lc-bubble">
        <span className="lc-text">{last ? last.text : 'No chat yet: say hello to Beni'}</span>
        <span className="lc-meta">{last ? `${timeAgo(last.ts, now)} · continue the chat` : 'open Talk'}</span>
      </span>
    </Link>
  );
}

/** Firmware, link, storage, gateway and the quick tools: the summary shown inline on wide screens. */
function BehindSummary() {
  const device = useApp((s) => s.device);
  const health = useApp((s) => s.health);
  const linkState = useApp((s) => s.link?.state);
  const sto = useStorage();
  const q = useLinkQuality();
  const perf = useStream(STREAM.perf);
  const rssi = findNumber(perf?.value, [/^rssi$/i]);
  const usedPct = sto.total ? ((sto.used ?? 0) / sto.total) * 100 : undefined;
  return (
    <div className="h-behind-sum">
      <div className="h-stats">
        <Stat label="Firmware" value={<span className="mono small">{device?.firmware ?? '—'}</span>} />
        <div className="stat">
          <span className="label">Link</span>
          <span className="value row" style={{ gap: 8 }}>
            <SignalBars level={q.level} label={`Link quality ${q.label}`} />
            {q.label}
          </span>
          <span className="xs dim">
            {[q.link?.ucp.rtt_ms !== undefined ? `${Math.round(q.link.ucp.rtt_ms)} ms RTT` : undefined, rssi !== undefined ? `${rssi} dBm` : undefined].filter(Boolean).join(' · ') || ' '}
          </span>
        </div>
        <div className="stat">
          <span className="label">Storage</span>
          <span className="value">
            {sto.free !== undefined ? formatBytes(sto.free, 0) : '—'}
            <small> free</small>
          </span>
          <Meter value={usedPct} label="Storage used" kind={usedPct !== undefined && usedPct > 90 ? 'danger' : undefined} />
        </div>
        <Stat label="Gateway" value={health?.mode ?? '—'} unit={health ? `up ${Math.round(health.uptime_s / 60)} min` : undefined} />
      </div>
      <div className="row wrap" style={{ gap: 8 }}>
        <CommandButton path={CMD.timeCorrection} data={(f) => build.timeSync(f)} label="Sync time" className="btn small" showDanger={false}>
          <Icon name="history" size={16} /> Sync time
        </CommandButton>
        <CommandButton path={CMD.ping} data={(f) => build.ping(f)} label="Ping Beni" className="btn small" showDanger={false}>
          <Icon name="activity" size={16} /> Ping
        </CommandButton>
        <button
          type="button"
          className="btn small"
          title={`Link: ${linkState ?? 'unknown'}`}
          onClick={async () => {
            try {
              await api.reconnect();
              toast('info', 'Reconnecting to Beni…');
            } catch (e) {
              toast('error', 'Reconnect failed', (e as Error).message);
            }
          }}
        >
          <Icon name="refresh" size={16} /> Reconnect
        </button>
      </div>
    </div>
  );
}

/** Everything else: serial, robot state, links to the gateway and developer pages, recent events. */
function BehindDetails() {
  const device = useApp((s) => s.device);
  const health = useApp((s) => s.health);
  const events = useApp((s) => s.events);
  const robot = useStream(STREAM.robot);
  const sto = useStorage();
  const now = useNow(5000);
  const recent = events.filter((e) => e.level !== 'debug').slice(-6).reverse();
  return (
    <div className="stack">
      <div className="grid-3">
        <Stat label="Serial" value={<span className="mono small">{device?.sn ?? '—'}</span>} />
        <Stat label="Robot state" value={String(findNumber(robot?.value, [/^robot_?state$/i]) ?? '—')} title={robot ? `updated ${timeAgo(robot.ts, now)}` : undefined} />
        <Stat label="Card" value={sto.total !== undefined ? formatBytes(sto.total, 0) : '—'} unit={sto.sd ? 'SD' : undefined} />
        <Stat label="Gateway version" value={health ? `v${health.version}` : '—'} />
      </div>
      <div className="row wrap" style={{ gap: 8 }}>
        <Link to="/settings/app" className="btn small ghost">
          <Icon name="settings" size={16} /> Gateway details
        </Link>
        <Link to="/lab" className="btn small ghost">
          <Icon name="lab" size={16} /> Developer tools
        </Link>
      </div>
      <div>
        <div className="row between">
          <strong className="small">Recent events</strong>
          <Link to="/lab/events" className="small">
            All events
          </Link>
        </div>
        {recent.length === 0 ? (
          <p className="small dim">No events yet.</p>
        ) : (
          <ul className="list events-mini">
            {recent.map((e, i) => (
              <li key={`${e.ts}-${i}`} className="row" style={{ padding: '8px 0', alignItems: 'flex-start' }}>
                <Badge kind={e.level === 'error' ? 'error' : e.level === 'warn' ? 'warn' : 'info'}>{e.level}</Badge>
                <div className="grow">
                  <div className="small break">{e.message}</div>
                  <div className="xs faint">
                    {e.source} · <time dateTime={new Date(e.ts).toISOString()} title={formatTime(e.ts)}>{timeAgo(e.ts, now)}</time>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

/** A one-line button on phones (opens the sheet); a summary card on wide screens (More opens the rest). */
function BehindTheScenes() {
  const device = useApp((s) => s.device);
  const health = useApp((s) => s.health);
  const q = useLinkQuality();
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="h-behind-btn" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <Icon name="sliders" size={18} />
        <span className="h-behind-title">Behind the scenes</span>
        <span className="h-behind-sub">{[device?.firmware ? `FW ${device.firmware}` : undefined, `link ${q.label}`, health?.mode].filter(Boolean).join(' · ')}</span>
        <Icon name="chevronRight" size={18} />
      </button>
      <section className="h-card h-behind" aria-label="Behind the scenes">
        <div className="row between">
          <h3 className="home-h">Behind the scenes</h3>
          <button type="button" className="btn small ghost" onClick={() => setOpen(true)}>
            More <Icon name="chevronRight" size={16} />
          </button>
        </div>
        <BehindSummary />
      </section>
      {open && (
        <Sheet title="Behind the scenes" onClose={() => setOpen(false)}>
          <div className="stack">
            <BehindSummary />
            <BehindDetails />
          </div>
        </Sheet>
      )}
    </>
  );
}

export default function Home() {
  return (
    <div className="home2">
      <div className="h-col">
        <StatusCard />
        <CameraPeek />
        <LastChat />
      </div>
      <div className="h-col">
        <ThingsToDo />
        <BehindTheScenes />
      </div>
    </div>
  );
}
