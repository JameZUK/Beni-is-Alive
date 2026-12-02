// The chat's own settings: who Beni is (personality, voice, mood eyes) and how hard it thinks. Listening,
// wake-word and driving settings live in Settings > Listening & driving (screens/settings/BrainSettingsPage).
import { createPortal } from 'react-dom';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router';
import { Icon } from '../Icon';
import { ChipGroup, Field, SwitchRow } from '../ui';
import { EgoSection } from './EgoSection';
import { brain, useBrain, type BrainSettingsReply } from '../../lib/brain';
import { useApp } from '../../store';

export const EFFORT_HINT: Record<string, string> = {
  low: 'quickest replies',
  medium: 'a bit more thought',
  high: 'thinks harder, slower',
  xhigh: 'slow, very thorough',
  max: 'slowest, deepest',
};

export function BrainSheet({ onClose }: { onClose: () => void }) {
  const [opt, setOpt] = useState<BrainSettingsReply | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const ready = useApp((s) => s.link?.state === 'ready');
  const model = useBrain((s) => s.status?.model);
  // load once; Escape through a ref (Talk re-renders every second with a new onClose, which used to refetch
  // the settings each time and could flip a choice just made back)
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    brain.settings().then(setOpt, (e: Error) => setErr(e.message));
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && closeRef.current();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  const save = useCallback(async (patch: Record<string, unknown>) => {
    setErr(null);
    try {
      setOpt(await brain.saveSettings(patch));
      void brain.refresh();
    } catch (e) {
      setErr((e as Error).message);
    }
  }, []);
  const groups = useMemo(() => (opt?.voices ?? []).reduce<Record<string, BrainSettingsReply['voices']>>((g, v) => ((g[v.accent] ??= []).push(v), g), {}), [opt]);
  const s = opt?.settings;
  const persona = opt?.personalities?.find((p) => p.id === (s?.personality ?? 'cheeky'));
  return createPortal(
    <div className="sheet-scrim" onClick={onClose}>
      <aside className="sheet" role="dialog" aria-modal="true" aria-label="Beni’s personality and voice" onClick={(e) => e.stopPropagation()}>
        <div className="sheet-head">
          <h3>Personality & voice</h3>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close">
            <Icon name="x" />
          </button>
        </div>
        {!s || !opt ? (
          <p className="small dim">{err ? `Settings unavailable: ${err}` : 'Loading…'}</p>
        ) : (
          <div className="stack">
            {opt.personalities && opt.personalities.length > 0 && (
              <Field label="Personality" hint={persona?.voice ? `Speaks as ${persona.label}${persona.fx ? ', with a voice effect' : ''}.` : 'Uses the voice below.'}>
                <div className="persona-grid" role="radiogroup" aria-label="Personality">
                  {opt.personalities.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      role="radio"
                      aria-checked={(s.personality ?? 'cheeky') === p.id}
                      className={`persona ${(s.personality ?? 'cheeky') === p.id ? 'on' : ''}`}
                      onClick={() => void save({ personality: p.id })}
                    >
                      <span className="persona-emoji" aria-hidden="true">
                        {p.emoji}
                      </span>
                      <span className="persona-label">{p.label}</span>
                      {p.hint && <span className="persona-hint">{p.hint}</span>}
                    </button>
                  ))}
                </div>
              </Field>
            )}
            <SwitchRow title="Mood eyes" sub="Beni’s eye lights match its personality" checked={s.mood_eyes ?? true} onChange={(v) => void save({ mood_eyes: v })} />
            <SwitchRow title="Hello when connected" sub="Beni chirps and flashes its eyes when the app connects to it" checked={s.connect_hello ?? true} onChange={(v) => void save({ connect_hello: v })} />
            <SwitchRow title="Look when blocked" sub="On a map drive, the brain looks round with the camera and picks a way past what’s in the way" checked={s.nav_look ?? true} onChange={(v) => void save({ nav_look: v })} />
            <EgoSection />
            <Field label="Voice" htmlFor="brain-voice" hint={persona?.voice ? 'Used when the personality has no voice of its own.' : undefined}>
              <div className="row" style={{ gap: 8 }}>
                <select id="brain-voice" className="select grow" value={s.voice} onChange={(e) => void save({ voice: e.target.value })}>
                  {Object.entries(groups).map(([accent, vs]) => (
                    <optgroup key={accent} label={accent}>
                      {vs.map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.label}
                          {v.gender ? ` (${v.gender})` : ''}
                        </option>
                      ))}
                    </optgroup>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn small"
                  disabled={!ready || previewing}
                  onClick={async () => {
                    setPreviewing(true);
                    try {
                      await brain.say('Hello! I’m Beni, and this is my voice now.', persona?.voice ?? s.voice);
                    } catch (e) {
                      setErr((e as Error).message);
                    }
                    setPreviewing(false);
                  }}
                >
                  <Icon name="speaker" size={16} /> {previewing ? 'Speaking…' : 'Preview'}
                </button>
              </div>
            </Field>
            <Field label="Thinking effort" hint={EFFORT_HINT[s.effort]}>
              <ChipGroup
                label="Thinking effort"
                options={opt.efforts.map((e) => ({ value: e, label: e, title: EFFORT_HINT[e] }))}
                value={s.effort}
                onChange={(e) => void save({ effort: e })}
              />
            </Field>
            <Link to="/settings/brain" className="list-item" onClick={onClose}>
              <Icon name="ear" size={20} />
              <span className="grow">
                <span style={{ fontWeight: 700 }}>Listening & driving</span>
                <span className="xs dim" style={{ display: 'block' }}>
                  Wake word, chimes, sounds, how fast Beni drives for the brain
                </span>
              </span>
              <Icon name="chevronRight" size={18} />
            </Link>
            <p className="xs faint">{(model ?? '').replace('claude-', 'Claude ')} · replies spoken by kokoro on the speech server · your voice transcribed by Whisper</p>
            {err && (
              <p className="xs" style={{ color: 'var(--danger)' }}>
                {err}
              </p>
            )}
          </div>
        )}
      </aside>
    </div>,
    document.body,
  );
}
