// Beni's soundboard (gateway beni/sfx.py): robot voices and effects in the style of film robots, all made on
// the gateway (synthesized, or a TTS line through a voice effect) and played through Beni's speaker.
// The first play of a voice sound waits for the TTS server; the gateway renders the board in the background
// as soon as this lists it, so later taps are instant.
import { useEffect, useState } from 'react';
import { apiBase } from '../api/transport';
import { gatewayFetch } from '../api';
import { useApp } from '../store';

interface Sound {
  id: string;
  label: string;
  emoji: string;
  ready: boolean;
}
interface Group {
  id: string;
  label: string;
  hint: string;
  sounds: Sound[];
}

export function SoundBoard() {
  const ready = useApp((s) => s.link?.state === 'ready');
  const [groups, setGroups] = useState<Group[] | null>(null);
  const [open, setOpen] = useState<string>('beni');
  const [playing, setPlaying] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    gatewayFetch(`${apiBase()}/sfx`, { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((j: { groups: Group[] }) => alive && setGroups(j.groups))
      .catch((e: Error) => alive && setMsg(`Soundboard unavailable: ${e.message}`));
    return () => {
      alive = false;
    };
  }, []);

  const play = async (s: Sound) => {
    setPlaying(s.id);
    setMsg(s.ready ? null : `Making “${s.label}”…`);
    try {
      const r = await gatewayFetch(`${apiBase()}/sfx/${encodeURIComponent(s.id)}`, { method: 'POST' });
      if (!r.ok) {
        const j = (await r.json().catch(() => ({}))) as { detail?: string };
        setMsg(j.detail ?? `HTTP ${r.status}`);
      } else {
        setMsg(null);
        s.ready = true;
      }
    } catch (e) {
      setMsg(String(e));
    }
    setPlaying(null);
  };

  return (
    <div className="stack-sm">
      <div className="row between">
        <div style={{ fontWeight: 600 }}>Soundboard</div>
        <span className="xs dim">{playing ? 'Playing…' : 'Tap a sound'}</span>
      </div>
      {!groups && !msg && <p className="xs dim">Loading…</p>}
      {groups?.map((g) => (
        <details key={g.id} className="sb-group" open={open === g.id} onToggle={(e) => (e.currentTarget as HTMLDetailsElement).open && setOpen(g.id)}>
          <summary>
            <span className="sb-group-label">{g.label}</span>
            {g.hint && <span className="xs dim"> · {g.hint}</span>}
          </summary>
          <div className="sb-grid">
            {g.sounds.map((s) => (
              <button
                key={s.id}
                type="button"
                className={`sb-tile ${playing === s.id ? 'playing' : ''}`}
                disabled={!ready || (playing !== null && playing !== s.id)}
                onClick={() => void play(s)}
                title={s.ready ? s.label : `${s.label} (first play takes a moment)`}
              >
                <span className="sb-emoji" aria-hidden="true">
                  {s.emoji}
                </span>
                <span className="sb-label">{s.label}</span>
              </button>
            ))}
          </div>
        </details>
      ))}
      {msg && <p className="xs dim">{msg}</p>}
      {!ready && <p className="xs faint">Sounds play once Beni is connected.</p>}
    </div>
  );
}
