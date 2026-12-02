// Beni's own volume, voice language, onboard wake word and name: the gateway's allow-list of system settings
// (beni/robotsettings.py, common/get_parameter · set_parameter). Volumes are attenuation in dB (0 = Beni's normal
// loudness; we never go louder).
import { useEffect, useRef, useState } from 'react';
import { apiBase } from '../api/transport';
import { gatewayFetch } from '../api';
import { Card, ChipGroup, Slider, SwitchRow } from './ui';

interface RobotSettings {
  robot_volume_db: number | null;
  intercom_volume_db: number | null;
  noise_reduction: boolean | null;
  voice_language: string | number | null;
  wake_word: boolean | null;
  wake_head_turn: boolean | null;
  wake_led: boolean | null;
  name: string | null;
  record_sound: boolean | null;
}

async function call(body?: Partial<RobotSettings>): Promise<Partial<RobotSettings>> {
  const r = await gatewayFetch(`${apiBase()}/settings/robot`, {
    method: body ? 'POST' : 'GET',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
    cache: 'no-store',
  });
  const j = (await r.json().catch(() => ({}))) as Partial<RobotSettings> & { detail?: string };
  if (!r.ok) throw new Error(j.detail ?? `HTTP ${r.status}`);
  return j;
}

const pct = (db: number) => Math.round(100 * (1 + db / 30));

export function RobotSettingsCard() {
  const [s, setS] = useState<RobotSettings | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [name, setName] = useState('');
  const timers = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  useEffect(() => {
    call().then(
      (v) => {
        setS(v as RobotSettings);
        setName(v.name ?? '');
      },
      (e: Error) => setErr(e.message),
    );
  }, []);
  const save = async (patch: Partial<RobotSettings>) => {
    setErr(null);
    setS((o) => (o ? { ...o, ...patch } : o));
    try {
      const back = await call(patch);
      setS((o) => (o ? { ...o, ...back } : o));
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const later = (key: keyof RobotSettings, v: number) => {
    setS((o) => (o ? { ...o, [key]: v } : o));
    clearTimeout(timers.current[key]);
    timers.current[key] = setTimeout(() => void save({ [key]: v }), 400);
  };
  return (
    <Card title="Volume & voice" sub="Kept on Beni">
      {!s ? (
        <p className="small dim">{err ? `Couldn’t read Beni’s settings: ${err}` : 'Reading…'}</p>
      ) : (
        <div className="stack">
          {s.robot_volume_db !== null && (
            <Slider label="Beni’s volume" value={s.robot_volume_db} min={-30} max={0} step={1} onChange={(v) => later('robot_volume_db', v)} format={(v) => `${pct(v)}% (${v} dB)`} />
          )}
          {s.intercom_volume_db !== null && (
            <Slider label="Talk-through volume" value={s.intercom_volume_db} min={-30} max={0} step={1} onChange={(v) => later('intercom_volume_db', v)} format={(v) => `${pct(v)}% (${v} dB)`} />
          )}
          <SwitchRow title="Noise reduction" sub="Cleans up Beni’s microphones (what the brain and the intercom hear)." checked={!!s.noise_reduction} disabled={s.noise_reduction === null} onChange={(v) => void save({ noise_reduction: v })} />
          <SwitchRow title="Record sound with videos" sub="Beni’s microphone on its recordings. A reset Beni has it off, so its videos are silent." checked={!!s.record_sound} disabled={s.record_sound === null} onChange={(v) => void save({ record_sound: v })} />
          <ChipGroup
            label="Beni’s own voice language"
            value={String(s.voice_language ?? '')}
            onChange={(v) => void save({ voice_language: v })}
            options={[
              { value: 'english', label: 'English' },
              { value: 'chinese', label: 'Chinese' },
            ]}
          />
          <details className="details-plain">
            <summary>Beni’s onboard wake word (used by its own personality)</summary>
            <div className="stack" style={{ marginTop: 8 }}>
              <SwitchRow title="“Beni Beni” on the robot" sub="Separate from the brain’s wake word. If it is off when Beni starts, it can’t be turned back on until Beni restarts." checked={!!s.wake_word} disabled={s.wake_word === null} onChange={(v) => void save({ wake_word: v })} />
              <SwitchRow title="Turn the head towards the voice" checked={!!s.wake_head_turn} disabled={s.wake_head_turn === null} onChange={(v) => void save({ wake_head_turn: v })} />
              <SwitchRow title="Light the eyes when it hears it" checked={!!s.wake_led} disabled={s.wake_led === null} onChange={(v) => void save({ wake_led: v })} />
            </div>
          </details>
          <div className="row" style={{ gap: 8, alignItems: 'flex-end' }}>
            <div className="field grow">
              <label htmlFor="beni-name">Beni’s name (on the robot)</label>
              <input id="beni-name" className="input" value={name} maxLength={32} placeholder="not set" onChange={(e) => setName(e.target.value)} />
            </div>
            <button type="button" className="btn small" disabled={name === (s.name ?? '')} onClick={() => void save({ name })}>
              Save
            </button>
          </div>
          {err && (
            <p className="xs" style={{ color: 'var(--danger)' }}>
              {err}
            </p>
          )}
        </div>
      )}
    </Card>
  );
}
