// Beni's eye LEDs (gateway beni/eyes.py): pick a pattern or a colour. "Auto" = what the gateway shows by
// itself (dance lights, a glow while Beni listens, the personality's mood eyes); "Beni's own" hands the eyes
// back to Beni's default look.
import { useEffect, useState } from 'react';
import { apiBase } from '../api/transport';
import { gatewayFetch } from '../api';
import { useApp } from '../store';

const PATTERNS: { id: string; label: string; swatch: string }[] = [
  { id: 'auto', label: 'Auto', swatch: 'linear-gradient(135deg,#ff8a3d,#3dd6ff)' },
  { id: 'rainbow', label: 'Rainbow', swatch: 'linear-gradient(90deg,#f33,#fc3,#3f6,#3cf,#93f)' },
  { id: 'party', label: 'Party', swatch: 'linear-gradient(90deg,#f3c,#3cf)' },
  { id: 'scanner', label: 'Scanner', swatch: 'linear-gradient(90deg,#300,#f00,#300)' },
  { id: 'police', label: 'Police', swatch: 'linear-gradient(90deg,#f00 50%,#00f 50%)' },
  { id: 'computer', label: 'Computer', swatch: 'repeating-linear-gradient(90deg,#fa0 0 6px,#310 6px 12px)' },
  { id: 'breathe', label: 'Breathe', swatch: 'radial-gradient(#0af,#024)' },
  { id: 'pirate', label: 'Pirate', swatch: 'linear-gradient(90deg,#fb0 50%,#111 50%)' },
  { id: 'default', label: 'Beni’s own', swatch: 'radial-gradient(#7ef 30%,#012 70%)' },
  { id: 'off', label: 'Off', swatch: '#111' },
];

async function setEyes(body: object): Promise<{ manual: string | null; showing: string | null } | null> {
  try {
    const r = await gatewayFetch(`${apiBase()}/eyes`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    return r.ok ? r.json() : null;
  } catch {
    return null;
  }
}

export function EyesPanel() {
  const ready = useApp((s) => s.link?.state === 'ready');
  const [cur, setCur] = useState<string>('auto');
  const [showing, setShowing] = useState<string | null>(null);
  const [color, setColor] = useState('#00a0ff');
  useEffect(() => {
    gatewayFetch(`${apiBase()}/eyes`, { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((j: { manual: string | null; showing: string | null } | null) => {
        if (j) {
          setCur(j.manual ?? 'auto');
          setShowing(j.showing);
        }
      }, () => undefined);
  }, []);
  const pick = async (body: { pattern: string; color?: string }) => {
    setCur(body.pattern);
    const j = await setEyes(body);
    if (j) setShowing(j.showing);
  };
  return (
    <div className="stack-sm">
      <div className="row between">
        <div style={{ fontWeight: 600 }}>Eyes</div>
        <span className="xs dim">{showing ? `showing: ${showing.replace('mood:', 'mood ')}` : 'Beni’s own look'}</span>
      </div>
      <div className="eye-grid" role="radiogroup" aria-label="Eye lights">
        {PATTERNS.map((p) => (
          <button key={p.id} type="button" role="radio" aria-checked={cur === p.id} className={`eye-chip ${cur === p.id ? 'on' : ''}`} disabled={!ready} onClick={() => void pick({ pattern: p.id })}>
            <span className="eye-swatch" style={{ background: p.swatch }} aria-hidden="true" />
            <span>{p.label}</span>
          </button>
        ))}
        <label className={`eye-chip ${cur === 'color' ? 'on' : ''}`}>
          <input type="color" value={color} disabled={!ready} onChange={(e) => setColor(e.target.value)} onBlur={() => void pick({ pattern: 'color', color: color.slice(1) })} aria-label="Eye colour" />
          <span>Colour</span>
        </label>
      </div>
      <p className="xs faint">Auto: party lights when Beni dances, a glow while it listens, and its personality’s mood eyes. Beni’s own emotes and games take the eyes over while they run.</p>
    </div>
  );
}
