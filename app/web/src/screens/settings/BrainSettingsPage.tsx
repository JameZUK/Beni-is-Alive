// Settings > Listening & driving: how Beni hears you (wake word, chimes, this device's sounds) and how fast it
// drives when the brain is in charge. Personality, voice and thinking effort stay on the chat (Talk).
import { useCallback, useEffect, useRef, useState } from 'react';
import { WakeTest } from '../../components/talk/WakeTest';
import { Card, ChipGroup, Field, PageHead, Slider, Switch } from '../../components/ui';
import { brain, type BrainSettingsReply } from '../../lib/brain';
import { earconsEnabled, playEarcon } from '../../lib/earcons';
import { savePref } from '../../lib/prefs';

export default function BrainSettingsPage() {
  const [opt, setOpt] = useState<BrainSettingsReply | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [speed, setSpeed] = useState<number | null>(null);
  const [appSounds, setAppSounds] = useState(earconsEnabled());
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => {
    brain.settings().then(setOpt, (e: Error) => setErr(e.message));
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
  const s = opt?.settings;
  return (
    <div className="stack">
      <PageHead title="Listening & driving" sub="How Beni hears you, and how it drives when its brain is in charge. Personality and voice are on the Talk screen." />
      {!s || !opt ? (
        <p className="small dim">{err ? `Settings unavailable: ${err}` : 'Loading…'}</p>
      ) : (
        <>
          <Card title="Wake word" sub="“Beni Beni” on Beni’s own microphone">
            <div className="stack">
              <Field label="Engine" hint="Beni’s own model is the wake word Beni uses itself; Vosk is the older spotter. “Both” wakes on either.">
                <ChipGroup
                  label="Wake word engine"
                  options={[
                    { value: 'both', label: 'Both' },
                    { value: 'beni', label: 'Beni’s model' },
                    { value: 'vosk', label: 'Vosk' },
                  ]}
                  value={s.kws_mode ?? 'both'}
                  onChange={(v) => void save({ kws_mode: v })}
                />
              </Field>
              {(s.kws_mode ?? 'both') !== 'vosk' && (
                <Slider
                  label="Sensitivity (Beni’s model)"
                  value={Math.round((1 - (s.kws_threshold ?? 0.55)) * 100)}
                  min={20}
                  max={65}
                  step={5}
                  onChange={(v) => void save({ kws_threshold: Math.round((1 - v / 100) * 100) / 100 })}
                  format={(v) => `${v} (threshold ${(1 - v / 100).toFixed(2)})`}
                />
              )}
              <WakeTest listening={!!s.listening} />
            </div>
          </Card>
          <Card title="Sounds">
            <div className="stack">
              <div className="switch-row">
                <div className="grow">
                  <div>Beni’s listening chimes</div>
                  <div className="small dim">A chime from Beni when it hears its name, and when it’s your turn to reply.</div>
                </div>
                <Switch checked={s.chimes !== false} onChange={(v) => void save({ chimes: v })} label="Beni’s listening chimes" />
              </div>
              <div className="switch-row">
                <div className="grow">
                  <div>Sounds on this device</div>
                  <div className="small dim">Cues when you hold the mic and when Beni replies.</div>
                </div>
                <Switch
                  checked={appSounds}
                  onChange={(v) => {
                    setAppSounds(v);
                    savePref('beni.ui.sounds', v);
                    if (v) playEarcon('reply');
                  }}
                  label="Sounds on this device"
                />
              </div>
            </div>
          </Card>
          <Card title="When the brain drives" sub="Moves, dances, going to places">
            <div className="stack">
              <Slider
                label="Top speed"
                value={speed ?? Math.round(s.speed * 100)}
                min={10}
                max={100}
                step={5}
                onChange={(v) => {
                  setSpeed(v);
                  clearTimeout(timer.current);
                  timer.current = setTimeout(() => void save({ speed: v / 100 }), 400);
                }}
                format={(v) => `${v}%`}
              />
              <Field label="Speed gear" hint="Collision avoidance stays on. While Beni’s obstacle sensing isn’t reporting distances the brain also drives slowly, and it stops and backs off if it bumps into something.">
                <ChipGroup label="Speed gear" options={opt.gears.map((g) => ({ value: g, label: g }))} value={s.gear} onChange={(g) => void save({ gear: g })} />
              </Field>
            </div>
          </Card>
          {err && (
            <p className="xs" style={{ color: 'var(--danger)' }}>
              {err}
            </p>
          )}
        </>
      )}
    </div>
  );
}
