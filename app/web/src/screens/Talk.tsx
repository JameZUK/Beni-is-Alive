// Talk to Beni: a conversation with Claude as Beni's brain (gateway beni/brain.py). Type, hold the mic
// (this device's microphone, transcribed by Whisper on the speech server), or let Beni listen on its own microphone
// for "Beni, ...". Turns are asynchronous: the live bubble shows each step (looking, driving, tricks) and the
// photos Beni takes as it goes, with a Stop; the reply arrives in the conversation.
//
// Layout (approved redesign, design/beni-mock TalkPhone / TalkIpad): ONE bar (Beni's state, alerts, listening,
// the camera window, More), the conversation anchored to the composer, quick asks always in the same row.
// The screen is exactly the window's height (nothing scrolls but the conversation), so no control moves.
// From 1024 px wide a side panel shows what Beni sees, its senses and the map.
import { hevcMseSupported, useMseVideo } from '../lib/mseVideo';
import { onPhoneGateway } from '../lib/native';
import { MjpegImg } from '../components/MjpegImg';
import { PageBar } from '../components/PageBar';
import { createPortal } from 'react-dom';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useFillHeight, useStickToBottom } from '../lib/stickyScroll';
import { Link, useSearchParams } from 'react-router';
import { api, type PlaceInfo } from '../api';
import { apiBase } from '../api/transport';
import { BeniFace } from '../components/BeniFace';
import { Icon } from '../components/Icon';
import { Sheet } from '../components/Sheet';
import { PlacesMap } from '../components/PlacesMap';
import { SensesCard } from '../components/SensesCard';
import { BrainSheet } from '../components/talk/BrainSheet';
import { Bubble, dividerLabel, GROUP_GAP_MS, LiveTurn } from '../components/talk/messages';
import { useNow, usePageVisible } from '../hooks';
import { brain, useBrain, type BrainLogEntry, type Personality } from '../lib/brain';
import { playEarcon } from '../lib/earcons';
import { loadPref, savePref } from '../lib/prefs';
import { useApp } from '../store';

function pickMime(): string | undefined {
  const c = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/mp4', 'audio/webm'];
  return c.find((m) => typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported?.(m));
}

function useWide(q = '(min-width: 1200px)'): boolean {
  const [wide, setWide] = useState(() => typeof matchMedia !== 'undefined' && matchMedia(q).matches);
  useEffect(() => {
    const m = matchMedia(q);
    const on = () => setWide(m.matches);
    m.addEventListener('change', on);
    return () => m.removeEventListener('change', on);
  }, [q]);
  return wide;
}

/** Live input level of a MediaStream (0..1), for the hold-to-talk meter. */
function useLevel(stream: MediaStream | null): number {
  const [level, setLevel] = useState(0);
  useEffect(() => {
    if (!stream) {
      setLevel(0);
      return;
    }
    const AC = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    const ctx = new AC();
    const an = ctx.createAnalyser();
    an.fftSize = 1024;
    ctx.createMediaStreamSource(stream).connect(an);
    const buf = new Float32Array(an.fftSize);
    let raf = 0;
    const tick = () => {
      an.getFloatTimeDomainData(buf);
      let sum = 0;
      for (const v of buf) sum += v * v;
      setLevel(Math.min(1, Math.sqrt(sum / buf.length) * 6));
      raf = requestAnimationFrame(tick);
    };
    tick();
    return () => {
      cancelAnimationFrame(raf);
      void ctx.close();
    };
  }, [stream]);
  return level;
}

const QUICK: { label: string; ask: string }[] = [
  { label: 'Look around', ask: 'Look around and tell me what you can see.' },
  { label: 'Map the room', ask: 'Scan the room and put what you can see on your map.' },
  { label: 'Come here', ask: 'Come over to me.' },
  { label: 'Where are you?', ask: 'Where are you in the room, and how far are your places?' },
  { label: 'Dance!', ask: 'Do a dance!' },
  { label: 'Sit down', ask: 'Sit down and rest.' },
];

/** Quick asks: always in the same row (disabled while Beni is busy), so the composer never jumps. */
function QuickActions({ disabled, onAsk, refresh }: { disabled: boolean; onAsk: (q: string) => void; refresh: number }) {
  const [places, setPlaces] = useState<PlaceInfo[]>([]);
  useEffect(() => {
    api.places().then(
      (o) => setPlaces(o.places),
      () => setPlaces([]),
    );
  }, [refresh]);
  const go = places.filter((p) => p.distance >= 0.3).slice(0, 4);
  return (
    <div className="quick-row" role="toolbar" aria-label="Quick things to ask">
      {go.map((p) => (
        <button key={`go-${p.name}`} type="button" className="chip quick-chip" disabled={disabled} onClick={() => onAsk(p.name === 'start' ? 'Go back to where you started.' : `Go to the ${p.name}.`)}>
          <Icon name="map" size={14} /> {p.name === 'start' ? 'Back to start' : `Go to ${p.name}`}
        </button>
      ))}
      {QUICK.map((q) => (
        <button key={q.label} type="button" className="chip quick-chip" disabled={disabled} onClick={() => onAsk(q.ask)}>
          {q.label}
        </button>
      ))}
    </div>
  );
}

/** Beni's live picture (MJPEG from the gateway; on the phone's own gateway its hardware decoder, MJPEG only as the
 *  fallback), or why there isn't one. */
function LiveCam({ ready, mock }: { ready: boolean; mock: boolean }) {
  const visible = usePageVisible(); // no video download from a background tab
  const on = ready && !mock && visible;
  const mseWanted = on && onPhoneGateway() && hevcMseSupported();
  const mse = useMseVideo(mseWanted, 'tk-cam-img');
  const mseLive = mse.state === 'playing';
  return on ? (
    <>
      {mseWanted && <div ref={mse.host} className="tk-cam-mse" style={mseLive ? undefined : { display: 'none' }} />}
      {!mseLive && (!mseWanted || mse.hadFailure) && <MjpegImg className="tk-cam-img" src={`${apiBase()}/video.mjpg`} alt="What Beni sees, live" />}
    </>
  ) : (
    <div className="tk-cam-off">
      <Icon name="camera" size={22} />
      <span>{ready ? 'Camera asleep' : 'Beni isn’t connected'}</span>
    </div>
  );
}

/** Senses and the map: the side panel on wide screens, a sheet from More on phones. */
function RightNow() {
  return (
    <>
      <SensesCard />
      <section className="card" aria-label="Where Beni is">
        <div className="card-head">
          <h3>
            <span className="row" style={{ gap: 6 }}>
              <Icon name="map" size={18} /> Where Beni is
            </span>
          </h3>
        </div>
        <PlacesMap />
      </section>
    </>
  );
}

function SidePanel({ ready, mock }: { ready: boolean; mock: boolean }) {
  return (
    <aside className="talk-side" aria-label="Beni right now">
      <section className="tk-side-cam" aria-label="What Beni sees">
        <LiveCam ready={ready} mock={mock} />
        <span className="tk-cam-tag">
          <span className={`tk-cam-dot ${ready && !mock ? 'on' : ''}`} /> What Beni sees
        </span>
        <Link to="/drive" className="tk-cam-go">
          Drive <Icon name="chevronRight" size={14} />
        </Link>
      </section>
      <RightNow />
    </aside>
  );
}

/** The More menu: personality, senses and map (phones), a new conversation, settings. */
function MoreMenu({ side, persona, onPersonality, onRightNow, onNew, confirmNew }: { side: boolean; persona?: string; onPersonality: () => void; onRightNow: () => void; onNew: () => void; confirmNew: boolean }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    window.addEventListener('pointerdown', away);
    window.addEventListener('keydown', esc);
    return () => {
      window.removeEventListener('pointerdown', away);
      window.removeEventListener('keydown', esc);
    };
  }, [open]);
  const pick = (fn: () => void) => () => {
    setOpen(false);
    fn();
  };
  return (
    <div className="tk-more" ref={ref}>
      <button type="button" className="icon-btn filled" aria-expanded={open} aria-haspopup="menu" aria-label="More" title="More" onClick={() => setOpen(!open)}>
        <Icon name="more" size={20} />
      </button>
      {open && (
        <div className="tk-menu" role="menu" aria-label="More">
          <button type="button" role="menuitem" className="tk-menu-item" onClick={pick(onPersonality)}>
            <Icon name="sliders" size={20} /> Personality &amp; voice
            {persona && <span className="tk-menu-note">{persona}</span>}
          </button>
          {!side && (
            <button type="button" role="menuitem" className="tk-menu-item" onClick={pick(onRightNow)}>
              <Icon name="map" size={20} /> Beni right now: senses &amp; map
            </button>
          )}
          <button
            type="button"
            role="menuitem"
            className={`tk-menu-item ${confirmNew ? 'warn' : ''}`}
            onClick={() => {
              if (confirmNew) setOpen(false); // the second tap starts over and closes the menu
              onNew();
            }}
          >
            <Icon name={confirmNew ? 'check' : 'refresh'} size={20} /> {confirmNew ? 'Tap again to start over' : 'New conversation'}
          </button>
          <Link to="/settings" role="menuitem" className="tk-menu-item">
            <Icon name="settings" size={20} /> Settings
          </Link>
        </div>
      )}
    </div>
  );
}

export default function Talk() {
  const ready = useApp((s) => s.link?.state === 'ready');
  const mock = useApp((s) => !!s.mock);
  const status = useBrain((s) => s.status);
  const offline = useBrain((s) => s.offline);
  const sending = useBrain((s) => s.sending);
  const now = useNow(1000);
  const wide = useWide('(min-width: 1024px)');
  const [text, setText] = useState('');
  const [err, setErr] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [micStream, setMicStream] = useState<MediaStream | null>(null);
  const level = useLevel(micStream);
  const [params, setParams] = useSearchParams();
  const [sheet, setSheetState] = useState(() => params.get('sheet') === '1');
  const setSheet = (on: boolean) => {
    setSheetState(on);
    if (!on && params.get('sheet')) setParams({}, { replace: true });
  };
  const [camera, setCamera] = useState(() => loadPref('beni.talk.pip', false));
  useEffect(() => savePref('beni.talk.pip', camera), [camera]);
  const [rightNow, setRightNow] = useState(false);
  const [photo, setPhoto] = useState<string | null>(null);
  const [stopping, setStopping] = useState(false);
  const [confirmNew, setConfirmNew] = useState(false);
  const [personas, setPersonas] = useState<Personality[]>([]);
  const rec = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);
  // the finger is (still) on the mic button: a release while the permission prompt or getUserMedia is
  // pending must not leave a recording running with nobody holding the button
  const wantRec = useRef(false);
  useEffect(
    () => () => {
      wantRec.current = false;
      const r = rec.current; // leaving the screen mid-recording: stop it and close the mic
      rec.current = null;
      if (r && r.state !== 'inactive') {
        r.onstop = null;
        r.stop();
        r.stream.getTracks().forEach((t) => t.stop());
      }
    },
    [],
  );
  const rootRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLElement>(null);
  const innerRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const lastReply = useRef<number | undefined>(undefined);

  const log = useMemo(() => status?.log ?? [], [status?.log]);
  const turn = status?.turn ?? null;
  const busy = !!turn || !!status?.busy || !!sending || uploading;
  const enabled = !!status?.enabled;
  const followLeft = status?.ear?.followup_until ? Math.max(0, Math.ceil((status.ear.followup_until - now) / 1000)) : 0;
  const persona = personas.find((p) => p.id === (status?.settings?.personality ?? 'cheeky'));

  useEffect(() => {
    if (sheet) return;
    brain.settings().then(
      (o) => setPersonas(o.personalities ?? []),
      () => undefined,
    );
  }, [sheet]);

  // reply cue + keep the newest message in view
  useEffect(() => {
    const lastBeni = [...log].reverse().find((e) => e.kind === 'beni');
    if (lastBeni && lastReply.current !== undefined && lastBeni.ts > lastReply.current) playEarcon('reply', 0.12);
    lastReply.current = lastBeni?.ts ?? 0;
  }, [log]);
  // the conversation scrolls on its own, stuck to the newest message (unless you scroll up to read)
  useFillHeight(rootRef, 0);
  const scroll = useStickToBottom(scrollRef, innerRef);
  const { toBottom } = scroll;
  useEffect(() => {
    if (sending) toBottom(true); // you just said something: follow the reply
  }, [sending, toBottom]);
  useEffect(() => {
    if (!photo) return;
    const onKey = (ev: KeyboardEvent) => ev.key === 'Escape' && setPhoto(null);
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [photo]);

  const stop = async () => {
    setStopping(true);
    setErr(null);
    try {
      await brain.stop();
      playEarcon('listenStop', 0.12);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setStopping(false);
    }
  };

  const ask = async (q: string) => {
    if (!q.trim() || busy) return;
    setErr(null);
    playEarcon('send', 0.12);
    setText('');
    try {
      await brain.ask(q);
    } catch (e) {
      setErr((e as Error).message);
      setText(q);
      playEarcon('error');
    }
  };

  const startRec = async () => {
    if (recording || busy) return;
    setErr(null);
    wantRec.current = true;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      if (!wantRec.current) {
        stream.getTracks().forEach((t) => t.stop()); // let go before the mic opened: nothing to record
        return;
      }
      const mime = pickMime();
      const r = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      chunks.current = [];
      r.ondataavailable = (e) => e.data.size && chunks.current.push(e.data);
      r.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setMicStream(null);
        const blob = new Blob(chunks.current, { type: r.mimeType || 'audio/webm' });
        if (blob.size < 2000) return; // a tap, not speech
        setUploading(true);
        try {
          const heard = await brain.askAudio(blob);
          if (!heard) setErr('I didn’t catch that. Try again a little closer?');
        } catch (e) {
          setErr((e as Error).message);
          playEarcon('error');
        }
        setUploading(false);
      };
      rec.current = r;
      r.start();
      setMicStream(stream);
      setRecording(true);
      playEarcon('listenStart');
    } catch (e) {
      setErr(`Microphone: ${(e as Error).message}`);
    }
  };
  const stopRec = () => {
    wantRec.current = false;
    if (rec.current && rec.current.state !== 'inactive') {
      rec.current.stop();
      playEarcon('listenStop');
    }
    rec.current = null;
    setRecording(false);
  };

  const toggleListen = async (on: boolean) => {
    setErr(null);
    try {
      await brain.listen(on);
      if (on) playEarcon('listenStart', 0.1);
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  const newConversation = () => {
    if (!confirmNew) {
      setConfirmNew(true);
      setTimeout(() => setConfirmNew(false), 3500);
      return;
    }
    setConfirmNew(false);
    void brain.reset();
  };

  const ear = status?.ear;
  const earState = !ear?.listening ? 'off' : ear.hearing ? 'hearing' : followLeft > 0 ? 'follow' : 'on';
  const stateLine = turn
    ? turn.phase === 'acting'
      ? 'Busy doing it…'
      : turn.phase === 'speaking'
        ? 'Talking…'
        : 'Thinking…'
    : earState === 'hearing'
      ? 'Hearing you…'
      : earState === 'follow'
        ? `Your turn: just talk (${followLeft} s)`
        : earState === 'on'
          ? 'Listening for “Beni Beni”'
          : 'Not listening: type or hold the mic';

  // the last thing you said can be fixed and sent again (a mishearing, a typo)
  const lastMine = [...log].reverse().find((e) => e.kind === 'user' || e.kind === 'heard');
  const items: { divider?: string; e?: BrainLogEntry; key: string }[] = [];
  log.forEach((e, i) => {
    if (i === 0 || e.ts - log[i - 1].ts > GROUP_GAP_MS) items.push({ divider: dividerLabel(e.ts, now), key: `d-${e.ts}` });
    items.push({ e, key: `${e.ts}-${i}` });
  });
  const error = err ?? status?.last_error ?? null;

  return (
    <div className={`talk ${wide ? 'with-side' : ''}`} ref={rootRef}>
      <PageBar sub={stateLine}>
        <button
          type="button"
          className={`icon-btn filled ear-btn ear-${earState}`}
          onClick={() => void toggleListen(!ear?.listening)}
          disabled={!enabled || !ready}
          aria-pressed={!!ear?.listening}
          aria-label={ear?.listening ? 'Listening on Beni: tap to stop' : 'Not listening: tap to listen on Beni'}
          title={ear?.listening ? 'Listening on Beni' : 'Not listening'}
        >
          <Icon name="ear" size={20} />
        </button>
        {!wide && (
          <button type="button" className={`icon-btn filled ${camera ? 'active' : ''}`} onClick={() => setCamera(!camera)} aria-pressed={camera} aria-label="Show what Beni sees" title="Show what Beni sees">
            <Icon name="camera" size={20} />
          </button>
        )}
        <MoreMenu side={wide} persona={persona ? `${persona.emoji ? `${persona.emoji} ` : ''}${persona.label}` : undefined} confirmNew={confirmNew} onPersonality={() => setSheet(true)} onRightNow={() => setRightNow(true)} onNew={newConversation} />
      </PageBar>

      <div className="talk-main">
        {(status && !enabled) || (offline && !status) ? (
          <div className="talk-banner" role="status">
            {status && !enabled ? (
              <>
                <Icon name="alert" size={18} /> No Anthropic API key on the gateway, so Beni can’t think yet.
              </>
            ) : (
              <>
                <span className="notice-spinner" aria-hidden /> {offline === 'Beni’s gateway is restarting' ? 'Beni’s gateway is restarting…' : 'The brain isn’t available right now.'}
              </>
            )}
          </div>
        ) : null}

        {camera && !wide && (
          <div className="tk-pip" aria-label="What Beni sees">
            <LiveCam ready={ready} mock={mock} />
            <Link to="/drive" className="tk-cam-go">
              Drive <Icon name="chevronRight" size={14} />
            </Link>
          </div>
        )}

        <section className="convo" aria-label="Conversation" ref={scrollRef}>
          <div className="convo-inner" ref={innerRef}>
            {log.length === 0 && !turn && !sending && (
              <div className="convo-empty">
                <BeniFace mood="awake" size={84} />
                <p>Ask me anything!</p>
                <p className="sm dim">Type, hold the mic, or say “Beni Beni” near me when I’m listening.</p>
              </div>
            )}
            {items.map((it) =>
              it.divider ? (
                <div key={it.key} className="convo-divider" role="separator">
                  <span>{it.divider}</span>
                </div>
              ) : (
                <Bubble key={it.key} e={it.e!} onOpen={setPhoto} onEdit={it.e === lastMine && !busy ? (t) => (setText(t), inputRef.current?.focus()) : undefined} />
              ),
            )}
            {sending && !turn && !log.some((e) => e.text === sending) && <Bubble e={{ ts: now, kind: 'user', text: sending }} onOpen={setPhoto} />}
            {(turn || sending) && <LiveTurn steps={turn?.steps ?? []} phase={turn?.phase ?? 'thinking'} onOpen={setPhoto} onStop={() => void stop()} />}
          </div>
        </section>
        {scroll.away && (
          <button type="button" className={`convo-jump ${scroll.unseen ? 'new' : ''}`} onClick={() => toBottom(true)} aria-label="Go to the newest message">
            <Icon name="chevronDown" size={18} /> {scroll.unseen ? 'New' : 'Latest'}
          </button>
        )}

        <div className="tk-composer">
          {enabled && <QuickActions disabled={!ready || busy} onAsk={(q) => void ask(q)} refresh={log.length} />}
          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault();
              void ask(text);
            }}
          >
            <input
              ref={inputRef}
              className="composer-input"
              placeholder={busy ? 'Beni is busy…' : 'Message Beni…'}
              value={text}
              onChange={(e) => setText(e.target.value)}
              aria-label="Message Beni"
              disabled={!enabled}
              enterKeyHint="send"
            />
            {busy && !recording && !uploading ? (
              <button type="button" className="composer-stop" onClick={() => void stop()} disabled={stopping} aria-label="Stop Beni" title="Stop what Beni is doing">
                <Icon name="stop" size={22} />
              </button>
            ) : text.trim() ? (
              <button type="submit" className="composer-send" disabled={!enabled || busy} aria-label="Send">
                <Icon name="send" size={20} />
              </button>
            ) : (
              <button
                type="button"
                className={`mic-btn ${recording ? 'rec' : ''} ${uploading ? 'up' : ''}`}
                disabled={!enabled || !ready || (busy && !recording)}
                onPointerDown={(e) => {
                  e.preventDefault();
                  void startRec();
                }}
                onPointerUp={stopRec}
                onPointerLeave={() => recording && stopRec()}
                onPointerCancel={stopRec}
                onContextMenu={(e) => e.preventDefault()}
                aria-label={recording ? 'Release to send' : 'Hold to talk'}
                title="Hold to talk"
              >
                <Icon name="mic" size={24} />
              </button>
            )}
          </form>
          {/* one line under the composer: the voice meter, an error, or a hint (never an extra row) */}
          {recording ? (
            <div className="mic-meter" aria-label="Your voice level">
              <span style={{ transform: `scaleX(${Math.max(0.04, level)})` }} />
              <em>Listening… let go to send</em>
            </div>
          ) : error ? (
            <p className="tk-hint err" role="alert" title={error}>
              <Icon name="alert" size={14} /> {error}
            </p>
          ) : (
            <p className="tk-hint">{busy && !uploading ? 'Beni is busy · tap Stop to stop it' : uploading ? 'Catching that…' : 'Hold the mic to talk · Enter to send'}</p>
          )}
        </div>
      </div>
      {wide && <SidePanel ready={ready} mock={mock} />}

      {sheet && <BrainSheet onClose={() => setSheet(false)} />}
      {rightNow && !wide && (
        <Sheet title="Beni right now" onClose={() => setRightNow(false)}>
          <div className="stack">
            <RightNow />
          </div>
        </Sheet>
      )}
      {photo &&
        createPortal(
          <div className="photo-view" role="dialog" aria-label="What Beni saw" onClick={() => setPhoto(null)}>
            <img src={photo} alt="What Beni saw" />
            <button type="button" className="icon-btn filled photo-close" aria-label="Close" onClick={() => setPhoto(null)}>
              <Icon name="x" />
            </button>
          </div>,
          document.body,
        )}
    </div>
  );
}
