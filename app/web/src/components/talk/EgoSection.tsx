// Beni's own personality (gateway beni/ego.py, the official app's "Beni Interaction"): on/off, and "let Beni be
// itself" — stand for a while so it can act, since it only reacts while standing. The gateway pauses it while
// the brain moves Beni and puts it back afterwards.
import { useCallback, useEffect, useState } from 'react';
import { api, type EgoStatus } from '../../api';
import { ChipGroup, SwitchRow } from '../ui';

const STAND_MIN = [5, 15, 30];

export function EgoSection() {
  const [st, setSt] = useState<EgoStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [mins, setMins] = useState(15);
  const load = useCallback(
    () =>
      api.ego().then(
        (s) => {
          setSt(s);
          setErr(null); // a later success clears an old failure
        },
        (e: Error) => setErr(e.message),
      ),
    [],
  );
  useEffect(() => {
    void load();
    const id = setInterval(() => void load(), 3000);
    return () => clearInterval(id);
  }, [load]);
  const run = async (p: Promise<EgoStatus>) => {
    setErr(null);
    try {
      setSt(await p);
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  if (!st) return err ? <p className="xs dim">Beni’s own personality: {err}</p> : null;
  const left = st.stay_standing_s;
  return (
    <div className="stack" style={{ gap: 8 }}>
      <SwitchRow
        title="Beni’s own personality"
        sub="While it stands between chats, Beni reacts by itself: turns to “Beni Beni”, answers gestures (thumb left or right = a flip, open palm = comes to you, V sign = a 15 s video), touch, and dances to music it hears."
        checked={!!st.enabled}
        onChange={(v) => void run(api.egoSet(v))}
      />
      {st.enabled && (
        <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          {left > 0 ? (
            <>
              <span className="small grow">Standing and being itself for {Math.max(1, Math.ceil(left / 60))} more min.</span>
              <button type="button" className="btn small" onClick={() => void run(api.egoStand(0))}>
                Sit down
              </button>
            </>
          ) : (
            <>
              <ChipGroup label="How long" options={STAND_MIN.map((m) => ({ value: String(m), label: `${m} min` }))} value={String(mins)} onChange={(v) => setMins(Number(v))} />
              <button type="button" className="btn small primary" onClick={() => void run(api.egoStand(mins))}>
                Let Beni be itself
              </button>
            </>
          )}
        </div>
      )}
      {st.paused_for.length > 0 && <p className="xs dim">Paused while the brain moves Beni; it comes back after.</p>}
      {st.active && <p className="xs" style={{ color: 'var(--accent)' }}>Beni is doing its own thing right now.</p>}
      {(err ?? st.error) && (
        <p className="xs" style={{ color: 'var(--danger)' }}>
          {err ?? st.error}
        </p>
      )}
    </div>
  );
}
