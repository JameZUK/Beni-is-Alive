// Intercom + sound board. Listen = Beni's microphone here; hold-to-talk = this device's microphone out of
// Beni's speaker; sounds = Beni's two built-in effects (speaker/play 0/1) plus synthesized "personality"
// sounds and any uploaded clip, played through the talk-back path (gateway beni/audio.py).
import { useEffect, useRef, useState } from 'react';
import { apiBase } from '../api/transport';
import { gatewayFetch } from '../api';
import { BeniAudio } from '../lib/beniAudio';
import { loadPref, savePref } from '../lib/prefs';
import { useApp } from '../store';
import { Icon } from './Icon';
import { Callout, Switch } from './ui';

const BUILTIN = [
  { effect: 0, label: 'Horn' },
  { effect: 1, label: 'Effect 2' },
];

async function post(path: string, body: BodyInit, type = 'application/json'): Promise<string | null> {
  try {
    const r = await gatewayFetch(`${apiBase()}${path}`, { method: 'POST', body, headers: { 'Content-Type': type } });
    if (r.ok) return null;
    const j = (await r.json().catch(() => ({}))) as { detail?: string };
    return j.detail ?? `HTTP ${r.status}`;
  } catch (e) {
    return String(e);
  }
}

function Meter({ value }: { value: number }) {
  const pct = Math.min(100, Math.round(Math.sqrt(value) * 140));
  return (
    <div style={{ height: 6, borderRadius: 3, background: 'var(--surface-2)', overflow: 'hidden', flex: 1 }} aria-hidden="true">
      <div style={{ width: `${pct}%`, height: '100%', background: 'var(--accent)', transition: 'width 80ms linear' }} />
    </div>
  );
}

export function IntercomPanel() {
  const ready = useApp((s) => s.link?.state === 'ready');
  const audio = useRef<BeniAudio | null>(null);
  const [, force] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [text, setText] = useState('');
  const [voice, setVoice] = useState(() => loadPref('beni.voice', 'af_heart'));
  const [voices, setVoices] = useState<string[]>([]);
  useEffect(() => savePref('beni.voice', voice), [voice]);
  useEffect(() => {
    gatewayFetch(`${apiBase()}/voice/voices`)
      .then((r) => (r.ok ? r.json() : null))
      .then((j: { voices?: string[] } | null) => j?.voices && setVoices(j.voices.filter((v) => /^[ab][fm]_/.test(v))))
      .catch(() => undefined);
  }, []);
  const speak = async () => {
    if (!text.trim()) return;
    setBusy('speech');
    setMsg(null);
    const err = await post('/voice/say', JSON.stringify({ text, voice }));
    setBusy(null);
    setMsg(err ?? `Beni said: “${text}”`);
  };

  if (!audio.current) audio.current = new BeniAudio();
  const a = audio.current;
  useEffect(() => {
    a.onChange = () => force((n) => n + 1);
    const t = setInterval(() => a.state !== 'off' && force((n) => n + 1), 100); // meters
    const onVis = () => document.visibilityState !== 'visible' && a.stop();
    document.addEventListener('visibilitychange', onVis);
    return () => {
      clearInterval(t);
      document.removeEventListener('visibilitychange', onVis);
      a.stop();
    };
  }, [a]);

  const listening = a.state === 'listening' || a.state === 'talking';
  const play = async (label: string, body: object) => {
    setBusy(label);
    setMsg(null);
    const err = await post('/audio/sound', JSON.stringify(body));
    setBusy(null);
    if (err) setMsg(err);
  };
  const upload = async (f: File) => {
    setBusy(f.name);
    setMsg(null);
    const err = await post('/audio/play', f, f.type || 'application/octet-stream');
    setBusy(null);
    setMsg(err ?? `Played ${f.name} on Beni`);
  };

  return (
    <div className="stack-sm">
      <div className="row between">
        <div>
          <div style={{ fontWeight: 600 }} className="row">
            <Icon name="mic" size={18} /> Intercom &amp; sounds
          </div>
          <div className="xs dim">{a.state === 'talking' ? 'Talking — Beni plays your voice' : listening ? "Listening to Beni's microphone" : 'Off'}</div>
        </div>
        <Switch checked={listening} disabled={!ready} onChange={(on) => (on ? void a.start() : a.stop())} label="Listen to Beni" />
      </div>
      {listening && (
        <div className="row" style={{ gap: 8 }}>
          <span className="xs dim">Beni</span>
          <Meter value={a.level} />
          <span className="xs dim">You</span>
          <Meter value={a.micLevel} />
        </div>
      )}
      <button
        type="button"
        className={`btn block ${a.state === 'talking' ? 'danger solid' : 'primary'}`}
        disabled={!ready}
        onPointerDown={() => void a.talk(true)}
        onPointerUp={() => void a.talk(false)}
        onPointerLeave={() => a.state === 'talking' && void a.talk(false)}
        onPointerCancel={() => void a.talk(false)}
        onContextMenu={(e) => e.preventDefault()}
        style={{ touchAction: 'none', userSelect: 'none', WebkitUserSelect: 'none', WebkitTouchCallout: 'none' }}
      >
        {a.state === 'talking' ? 'Talking… release to stop' : 'Hold to talk through Beni'}
      </button>
      {a.error && (
        <Callout kind="warn" icon="alert">
          {a.error}
        </Callout>
      )}
      <form
        className="row"
        style={{ gap: 8 }}
        onSubmit={(e) => {
          e.preventDefault();
          void speak();
        }}
      >
        <input className="input grow" placeholder="Make Beni say…" value={text} maxLength={600} onChange={(e) => setText(e.target.value)} aria-label="Text for Beni to say" />
        {voices.length > 0 && (
          <select className="input" value={voice} onChange={(e) => setVoice(e.target.value)} aria-label="Voice" style={{ maxWidth: 140 }}>
            {voices.map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </select>
        )}
        <button type="submit" className="btn small primary" disabled={!ready || !!busy || !text.trim()}>
          Say
        </button>
      </form>
      <div className="row" style={{ flexWrap: 'wrap', gap: 8 }} aria-label="Beni's built-in sounds">
        {BUILTIN.map((b) => (
          <button key={b.effect} type="button" className="btn small" disabled={!ready || !!busy} onClick={() => play(b.label, { effect: b.effect })}>
            {b.label}
          </button>
        ))}
        <button type="button" className="btn small ghost" disabled={!ready || !!busy} onClick={() => fileRef.current?.click()}>
          Upload sound…
        </button>
        <input
          ref={fileRef}
          type="file"
          accept="audio/*"
          hidden
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = '';
            if (f) void upload(f);
          }}
        />
      </div>
      {busy && <div className="xs dim">Playing {busy}…</div>}
      {msg && <div className="xs dim">{msg}</div>}
      <details>
        <summary className="xs dim">Playback format check (if sounds are silent)</summary>
        <p className="xs faint">Tap each letter; each plays the same short chirp in a different packet format. Tell Claude which letters you hear.</p>
        <div className="row" style={{ flexWrap: 'wrap', gap: 6 }}>
          {'ABCDEFGHI'.split('').map((l, i) => (
            <button
              key={l}
              type="button"
              className="btn small ghost"
              disabled={!ready || !!busy}
              onClick={async () => {
                setBusy(`format ${l}`);
                setMsg(null);
                const err = await post('/audio/format_test', JSON.stringify({ variant: i }));
                setBusy(null);
                setMsg(err ?? `Played format ${l}`);
              }}
            >
              {l}
            </button>
          ))}
        </div>
      </details>
      <p className="xs faint">
        Horn and Effect 2 are Beni&apos;s only built-in sounds. Everything on the soundboard is made on the gateway and sent through Beni&apos;s speaker like your voice.
      </p>
    </div>
  );
}
