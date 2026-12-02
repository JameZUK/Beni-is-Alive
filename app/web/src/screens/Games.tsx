// Games: pick one from the tiles; the running game docks at the bottom with its controls (Pause, Resume, Exit, the
// phone tilt control), so nothing on the page moves while you play. Status and tuning are in a sheet.
import { useEffect, useRef, useState } from 'react';
import { api, gateway, gatewayFetch } from '../api';
import { apiBase } from '../api/transport';
import { HoldButton } from '../components/HoldButton';
import { CLIENT_ID, useDriveSession } from '../lib/driveSession';
import { Outcome, useCommand } from '../components/Command';
import { Icon } from '../components/Icon';
import { JsonView } from '../components/JsonView';
import { QuickForm } from '../components/QuickForm';
import { Sheet } from '../components/Sheet';
import { Card, KV, Meter, PageHead, StatusLine } from '../components/ui';
import { useNow } from '../hooks';
import { CMD, GAMES } from '../lib/commands';
import { requestMotionPermission, watchMotion } from '../lib/motion';
import { findNumber, STREAM } from '../lib/derive';
import { formatClock, timeAgo } from '../lib/format';
import { toast, useApp, useStream } from '../store';

function GameStatus() {
  const s = useStream(STREAM.game);
  const now = useNow(1000);
  const v = s?.value;
  const progress = findNumber(v, [/^progress$/i]);
  const elapsed = findNumber(v, [/^elapsed_?ms$/i]);
  const remaining = findNumber(v, [/^remaining_?ms$/i]);
  const gameType = findNumber(v, [/^game_?type$/i]);
  const game = GAMES.find((g) => g.id === gameType);
  return (
    <Card title="Now playing" sub={s ? `game/status · ${timeAgo(s.ts, now)}` : 'No game status yet'}>
      <div className="row" style={{ marginBottom: 12 }}>
        <span className="icon-wrap game-icon">
          <Icon name={game?.icon ?? 'games'} size={26} />
        </span>
        <div className="grow">
          <div style={{ fontWeight: 650, fontSize: 'var(--fs-lg)' }}>{game?.label ?? (gameType !== undefined ? `Game ${gameType}` : 'No game')}</div>
          <div className="small dim">
            state {findNumber(v, [/^state$/i]) ?? '—'} · sub {findNumber(v, [/^sub_?state$/i]) ?? '—'} · players {findNumber(v, [/^player_?count$/i]) ?? '—'}
          </div>
        </div>
      </div>
      <Meter value={progress !== undefined ? (progress <= 1 ? progress * 100 : progress) : undefined} label="Game progress" />
      <div className="row between small dim" style={{ marginTop: 6 }}>
        <span>{elapsed !== undefined ? formatClock(elapsed / 1000) : '—'} elapsed</span>
        <span>{remaining !== undefined ? formatClock(remaining / 1000) : '—'} left</span>
      </div>
      <details className="details-plain">
        <summary>Raw game/status</summary>
        <JsonView value={v} />
      </details>
    </Card>
  );
}

function TugStatus() {
  const s = useStream(STREAM.tug);
  if (!s?.value) return null;
  const v = s.value;
  const p1 = findNumber(v, [/^p1_?force$/i]) ?? 0;
  const p2 = findNumber(v, [/^p2_?force$/i]) ?? 0;
  const rope = findNumber(v, [/^rope_?position$/i]) ?? 0;
  const pos = Math.max(-1, Math.min(1, rope));
  return (
    <Card title="Tug of war" sub="game/tug_status">
      <div className="tug" aria-label={`Rope position ${pos.toFixed(2)}`}>
        <div className="tug-track" />
        <div className="tug-knot" style={{ left: `${50 + pos * 45}%` }} />
      </div>
      <div className="row between small" style={{ marginTop: 8 }}>
        <span>P1 force {p1.toFixed(1)}</span>
        <span>P2 force {p2.toFixed(1)}</span>
      </div>
    </Card>
  );
}

// Games run the app's way (gateway beni/games.py, re_work/media/GAMES.md): Beni stands, goes into the game
// mission, waits for the board's "Preview", then the round starts. Exit = pause + back to the camera mission.
const PHASE: Record<number, string> = {
  0: 'Idle',
  1: 'Get ready (press the game key on the Motion Tracker)',
  2: 'Finding its spot',
  3: 'Players ready?',
  4: 'Referee check',
  5: 'Countdown',
  6: 'Playing!',
  7: 'Scores',
  8: 'Tutorial',
  9: 'Game menu',
  10: 'Preparing',
  11: 'Warm-up',
  12: 'Play again?',
  13: 'Lobby',
  14: 'Waiting for player 2',
  15: 'Players locked in',
};

interface GamesStatus {
  active: number | null;
  tilt_game?: boolean;
  inputs?: number;
  board: { gameType?: number; state?: number; sessionId?: number; players?: number } | null;
}

async function gamesCall(path: string, body?: object): Promise<GamesStatus> {
  const r = await gatewayFetch(`${apiBase()}/games${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store',
  });
  const j = (await r.json().catch(() => ({}))) as GamesStatus & { detail?: string };
  if (!r.ok) throw new Error(j.detail ?? `HTTP ${r.status}`);
  return j;
}

function useGames() {
  const [st, setSt] = useState<GamesStatus | null>(null);
  useEffect(() => {
    let alive = true;
    const tick = () => document.visibilityState === 'visible' && gamesCall('').then((x) => alive && setSt(x), () => undefined);
    tick();
    const t = setInterval(tick, 1500);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, []);
  return [st, setSt] as const;
}

const TILT_GAMES = [17, 21];

/** Motion Sense and Hold Ground are played by tilting a phone: stream this one's motion (~50 Hz) to Beni. */
function PhoneMotion() {
  const [on, setOn] = useState(false);
  const [att, setAtt] = useState<number[] | null>(null);
  useEffect(() => {
    if (!on) return;
    let last = 0;
    let shown = 0;
    const stop = watchMotion((m) => {
      const now = performance.now();
      if (now - last < 18) return; // ~50 Hz
      const period = last ? Math.round((now - last) * 1000) : 20000;
      last = now;
      gateway.gameInput({ acc: m.acc, gyro: m.gyro, att: m.att, period_us: period });
      if (now - shown > 250) {
        shown = now;
        setAtt(m.att);
      }
    });
    return stop;
  }, [on]);
  return (
    <button
      type="button"
      className={`btn small ${on ? 'on' : 'primary'}`}
      title="Hold the phone level, then tilt it: Beni follows (forward/back to drive, sideways to turn). Keep this screen open while you play. Beni’s obstacle avoidance is off during games."
      onClick={async () => {
        if (on) return setOn(false);
        if (!(await requestMotionPermission())) return toast('error', 'This browser didn’t allow motion sensors');
        setOn(true);
      }}
    >
      <Icon name="vertical" size={16} /> {on ? (att ? `Tilt ${Math.round(att[1])}° / ${Math.round(att[0])}°` : 'Using this phone') : 'Play with this phone'}
    </button>
  );
}

/** A game: a tile of fixed size. Play turns into "Playing"; the controls are in the Now playing dock. */
function GameTile({ g, st, setSt }: { g: (typeof GAMES)[number]; st: GamesStatus | null; setSt: (s: GamesStatus) => void }) {
  const ready = useApp((s) => s.link?.state === 'ready');
  const { status: drive } = useDriveSession();
  const standing = drive?.state === 'armed' || drive?.robot_state === 3;
  const [busy, setBusy] = useState<string | null>(null);
  const [askStand, setAskStand] = useState(false);
  const playing = st?.active === g.id;
  const otherPlaying = st?.active != null && !playing;

  const start = async () => {
    setBusy('Starting…');
    try {
      setSt(await gamesCall('/start', { game: g.id }));
    } catch (e) {
      toast('error', `Couldn’t start ${g.label}`, (e as Error).message);
    }
    setBusy(null);
  };
  // leaving the page while Beni stands up must not start the game afterwards (avoidance is off in games)
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true; // set again on (re)mount: React may mount, unmount and mount again
    return () => {
      alive.current = false;
    };
  }, []);
  const standThenStart = async () => {
    setAskStand(false);
    setBusy('Standing up…');
    try {
      await api.driveArm(1, CLIENT_ID);
      for (let i = 0; i < 40 && alive.current; i += 1) {
        await new Promise((r) => setTimeout(r, 250));
        if ((await api.drive().catch(() => null))?.robot_state === 3) break;
      }
      await new Promise((r) => setTimeout(r, 800));
    } catch (e) {
      toast('error', 'Beni didn’t stand up', (e as Error).message);
      setBusy(null);
      return;
    }
    if (!alive.current) return setBusy(null);
    await start();
  };

  return (
    <section className={`g-tile ${playing ? 'playing' : ''}`} aria-label={g.label}>
      <span className="g-tile-ic">
        <Icon name={g.icon} size={26} />
      </span>
      <h3 className="g-tile-name">{g.label}</h3>
      <p className="g-tile-desc">{g.desc}</p>
      <button
        type="button"
        className={`btn small g-tile-play ${playing ? '' : 'primary'}`}
        disabled={!ready || !!busy || otherPlaying || playing}
        title={otherPlaying ? 'Another game is running: exit it first' : !ready ? 'Beni isn’t connected' : undefined}
        onClick={() => (standing ? void start() : setAskStand(true))}
      >
        {playing ? (
          <>
            <span className="g-live" aria-hidden /> Playing
          </>
        ) : (
          <>
            <Icon name="play" size={16} /> {busy ?? 'Play'}
          </>
        )}
      </button>
      {askStand && (
        <div className="g-tile-ask" role="dialog" aria-label="Beni must stand to play">
          <p>Beni must stand to play.</p>
          <HoldButton className="btn small primary" onHeld={() => void standThenStart()} disabled={!!busy}>
            Hold to stand &amp; play
          </HoldButton>
          <button type="button" className="btn small ghost" onClick={() => setAskStand(false)}>
            Cancel
          </button>
        </div>
      )}
    </section>
  );
}

/** The running game, docked at the bottom: what's happening and its controls, always in the same place. */
function NowPlaying({ st, setSt }: { st: GamesStatus | null; setSt: (s: GamesStatus) => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  if (st?.active == null) return null;
  const g = GAMES.find((x) => x.id === st.active);
  const phase = st.board?.gameType === st.active ? st.board.state : undefined;
  const run = async (label: string, fn: () => Promise<GamesStatus>) => {
    setBusy(label);
    try {
      setSt(await fn());
    } catch (e) {
      toast('error', `${label.replace('…', '')} failed`, (e as Error).message);
    }
    setBusy(null);
  };
  return (
    <div className="np-dock" role="region" aria-label="Now playing">
      <span className="g-tile-ic sm">
        <Icon name={g?.icon ?? 'games'} size={20} />
      </span>
      <div className="np-text">
        <strong>{g?.label ?? `Game ${st.active}`}</strong>
        <span aria-live="polite">
          {busy ?? (phase !== undefined ? (PHASE[phase] ?? `Phase ${phase}`) : 'Starting…')}
          {st.board?.players ? ` · ${st.board.players} player${st.board.players > 1 ? 's' : ''}` : ''}
        </span>
      </div>
      <div className="np-actions">
        {TILT_GAMES.includes(st.active) && <PhoneMotion />}
        <button type="button" className="btn small" disabled={!!busy} onClick={() => void run('Pausing…', () => gamesCall('/action', { action: 'pause' }))}>
          <Icon name="pause" size={16} /> Pause
        </button>
        <button type="button" className="btn small" disabled={!!busy} onClick={() => void run('Resuming…', () => gamesCall('/action', { action: 'resume' }))}>
          <Icon name="play" size={16} /> Resume
        </button>
        <button type="button" className="btn small danger" disabled={!!busy} onClick={() => void run('Leaving…', () => gamesCall('/exit', {}))}>
          <Icon name="stop" size={16} /> Exit
        </button>
      </div>
    </div>
  );
}

function Menu() {
  const get = useCommand(CMD.gameMenuGet);
  const [text, setText] = useState('');
  const [err, setErr] = useState<string>();
  const set = useCommand(CMD.gameMenuSet);
  const load = async () => {
    const r = await get.run({}, { silent: true, label: 'Game menu' });
    if (r?.ok && r.response) {
      const conf = (r.response as Record<string, unknown>).configuration ?? r.response;
      setText(JSON.stringify(conf, null, 2));
    }
  };
  return (
    <Card title="Game menu" sub="game/menu_get · game/menu_set (the remote's game slots)">
      <div className="row wrap">
        <button type="button" className="btn small" onClick={load} disabled={get.busy || get.missing}>
          <Icon name="refresh" size={16} /> Load menu
        </button>
        <button
          type="button"
          className="btn small primary"
          disabled={set.busy || set.missing || !text}
          onClick={() => {
            try {
              const configuration = JSON.parse(text);
              setErr(undefined);
              void set.run({ configuration }, { label: 'Save game menu' });
            } catch (e) {
              setErr((e as Error).message);
            }
          }}
        >
          Save menu
        </button>
      </div>
      {get.last?.response && (
        <details className="details-plain">
          <summary>Full menu_get response</summary>
          <JsonView value={get.last.response} />
        </details>
      )}
      <div className="field" style={{ marginTop: 8 }}>
        <label htmlFor="game-menu">configuration (JSON)</label>
        <textarea id="game-menu" className="textarea" value={text} onChange={(e) => setText(e.target.value)} aria-invalid={!!err} placeholder="Load the menu first" spellCheck={false} />
        <StatusLine tone="err">{err}</StatusLine>
      </div>
      <Outcome r={set.last ?? get.last} />
    </Card>
  );
}

function ModesStatus() {
  const sched = useStream(STREAM.scheduler);
  const rl = useStream(STREAM.realRl);
  const analytics = useStream(STREAM.gameAnalytics);
  return (
    <Card title="Modes & scheduler" sub="status/scheduler/status · real_rl/status · game/analytics_context">
      <KV
        items={[
          ['Current mode', findNumber(sched?.value, [/^current_?mode$/i]) ?? '—'],
          ['Sub-mode', findNumber(sched?.value, [/^sub_?mode$/i]) ?? '—'],
          ['Locked', findNumber(sched?.value, [/^is_?locked$/i]) ? 'Yes' : sched?.value ? 'No' : '—'],
          ['Paused', findNumber(sched?.value, [/^is_?paused$/i]) ? 'Yes' : sched?.value ? 'No' : '—'],
          ['Interaction (real_rl)', rl?.value ? 'Reporting' : '—'],
          ['Game session', findNumber(analytics?.value, [/^game_?session_?id$/i]) ?? '—'],
        ]}
      />
    </Card>
  );
}

export default function Games() {
  const [st, setSt] = useGames();
  const [tuning, setTuning] = useState(false);
  return (
    <div className={`games ${st?.active != null ? 'has-np' : ''}`}>
      <PageHead
        title="Games"
        sub="Pick a game to play with Beni. Most are played with the Motion Tracker’s game key."
        actions={
          <button type="button" className="btn small" onClick={() => setTuning(true)}>
            <Icon name="sliders" size={16} /> Status &amp; tuning
          </button>
        }
      />
      <div className="g-tiles">
        {GAMES.map((g) => (
          <GameTile key={g.id} g={g} st={st} setSt={setSt} />
        ))}
      </div>
      <p className="xs faint g-note">Started the way the official app does it: Beni stands, switches into the game, then the round starts. Not yet tried on the real Beni.</p>
      <NowPlaying st={st} setSt={setSt} />
      {tuning && (
        <Sheet title="Game status & tuning" onClose={() => setTuning(false)}>
          <div className="stack">
            <GameStatus />
            <TugStatus />
            <ModesStatus />
            <Menu />
            <Card title="Chase game parameters" sub="data/robot/chase_game_params">
              <QuickForm path={CMD.chaseParams} label="Chase parameters" submitLabel="Send parameters" />
            </Card>
            <Card title="Snapback capture" sub="snapback/capture_control">
              <QuickForm path={CMD.snapback} label="Snapback" />
            </Card>
            <Card title="Mission request" sub="mission/request (interaction / dance modes)">
              <QuickForm path={CMD.mission} label="Mission request" hide={['modeParams']} />
            </Card>
          </div>
        </Sheet>
      )}
    </div>
  );
}
