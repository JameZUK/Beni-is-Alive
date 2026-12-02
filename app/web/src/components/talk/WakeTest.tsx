// Wake-word calibration (Settings > Listening & driving).
import { useEffect, useState } from 'react';
import { Icon } from '../Icon';
import { brain, useBrain, type WakeTestStatus } from '../../lib/brain';

/** Wake-word calibration: 60 s of Beni's mic while you say "Beni Beni" ~10 times; each detection pings. The
 *  recording stays on the gateway (data/captures) so Claude can tune the spotter on your voice and room. */
export function WakeTest({ listening }: { listening: boolean }) {
  const [st, setSt] = useState<WakeTestStatus | null>(null);
  const kws = useBrain((b) => b.status?.ear?.kws);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!st?.active) return;
    const t = setInterval(() => brain.wakeTestStatus().then(setSt, () => undefined), 700);
    return () => clearInterval(t);
  }, [st?.active]);
  const start = async () => {
    setErr(null);
    try {
      setSt(await brain.wakeTest(60));
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  return (
    <div className="wake-test">
      <div className="row between">
        <div>
          <div style={{ fontWeight: 600 }}>Test the wake word</div>
          <div className="xs dim">
            {st?.active
              ? `Say “Beni Beni” now, about 10 times, from different spots · ${Math.ceil(st.left ?? 0)} s left`
              : st && !st.active && st.heard !== undefined
                ? `Done: Beni heard “Beni Beni” ${st.heard} time${st.heard === 1 ? '' : 's'}. Tell Claude how many times you said it.`
                : 'Records Beni’s mic for 60 s so the wake word can be tuned to your voice and room.'}
          </div>
        </div>
        {st?.active ? (
          <span className="wake-count" aria-live="polite" title={kws?.beni_score != null ? `Beni’s model score ${kws.beni_score}` : undefined}>
            {st.heard ?? 0}
          </span>
        ) : (
          <button type="button" className="btn small" disabled={!listening} title={listening ? '' : 'Turn listening on first'} onClick={() => void start()}>
            <Icon name="mic" size={16} /> Start
          </button>
        )}
      </div>
      {err && <p className="xs" style={{ color: 'var(--danger)' }}>{err}</p>}
    </div>
  );
}

