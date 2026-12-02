// Settings > Senses: what happens when Beni sees a hand gesture or feels a touch (gateway beni/senses.py,
// re_work/media/fw/SENSING.md). Beni's own reflexes (its personality) react by themselves; on top of that each
// gesture and touch can make Claude react, play a sound, light the eyes, stop, follow or dance. The gesture
// lab names the classifier's other classes (it knows 25 hand classes; Beni itself acts on 6 gestures) so they can be
// used too.
import { useEffect, useMemo, useState } from 'react';
import { api, type SenseBinding, type SenseItem, type SensesStatus, gatewayFetch } from '../../api';
import { apiBase } from '../../api/transport';
import { Icon } from '../../components/Icon';
import { SenseRow } from '../../components/SensesCard';
import { Card, PageHead, StatusLine, SwitchRow } from '../../components/ui';
import { useNow } from '../../hooks';
import { emojiOf, refreshSenses, setSensesStatus, useSenses, useSensesLive } from '../../lib/senses';
import { useApp } from '../../store';

interface Sound {
  id: string;
  label: string;
  emoji: string;
}

function useSounds(): Sound[] {
  const [sounds, setSounds] = useState<Sound[]>([]);
  useEffect(() => {
    let alive = true;
    gatewayFetch(`${apiBase()}/sfx`, { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((j: { groups: { sounds: Sound[] }[] }) => alive && setSounds(j.groups.flatMap((g) => g.sounds)))
      .catch(() => alive && setSounds([]));
    return () => {
      alive = false;
    };
  }, []);
  return sounds;
}

function BindingRow({
  item,
  st,
  sounds,
  onBind,
  onTest,
  onRename,
  busy,
  extra,
}: {
  item: SenseItem;
  st: SensesStatus;
  sounds: Sound[];
  onBind: (key: string, b: SenseBinding) => void;
  onTest: (key: string) => void;
  /** Beni's own gestures: which hand shape triggers which one was a guess, so they can be renamed. */
  onRename?: (key: string, name: string) => void;
  busy: boolean;
  extra?: React.ReactNode;
}) {
  const b = item.binding;
  const [renaming, setRenaming] = useState(false);
  const [draft, setDraft] = useState(item.name);
  const setAction = (action: SenseBinding['action']) => {
    const arg = action === 'sound' ? (b.action === 'sound' ? b.arg : sounds[0]?.id ?? null) : action === 'eyes' ? (b.action === 'eyes' ? b.arg : st.eye_shows[0]) : null;
    onBind(item.key, { action, arg });
  };
  return (
    <div className="sense-bind">
      <span className="sense-emoji big" aria-hidden>
        {emojiOf(item.icon)}
      </span>
      <div className="grow sense-bind-what">
        {renaming && onRename ? (
          <form
            className="row"
            style={{ gap: 6 }}
            onSubmit={(e) => {
              e.preventDefault();
              onRename(item.key, draft);
              setRenaming(false);
            }}
          >
            <input className="input grow" value={draft} autoFocus maxLength={32} onChange={(e) => setDraft(e.target.value)} aria-label={`New name for ${item.name}`} />
            <button type="submit" className="btn small primary">
              Save
            </button>
          </form>
        ) : (
          <div className="sense-name">
            {item.name}
            {onRename && (
              <button
                type="button"
                className="btn small ghost sense-rename"
                onClick={() => {
                  setDraft(item.name);
                  setRenaming(true);
                }}
              >
                Rename
              </button>
            )}
          </div>
        )}
        {item.default_name && item.default_name !== item.name && <div className="xs dim">Beni’s id {item.code} (was “{item.default_name}”)</div>}
        {item.beni_does && <div className="sm dim">Beni itself: {item.beni_does}</div>}
        {extra}
      </div>
      <div className="sense-bind-do">
        <select className="select" value={b.action} disabled={busy} aria-label={`When Beni senses ${item.name}`} onChange={(e) => setAction(e.target.value as SenseBinding['action'])}>
          {Object.entries(st.actions).map(([id, label]) => (
            <option key={id} value={id} disabled={id === 'sound' && !sounds.length}>
              {label}
            </option>
          ))}
        </select>
        {b.action === 'sound' && (
          <select className="select" value={b.arg ?? ''} disabled={busy} aria-label="Which sound" onChange={(e) => onBind(item.key, { action: 'sound', arg: e.target.value })}>
            {sounds.map((s) => (
              <option key={s.id} value={s.id}>
                {s.emoji} {s.label}
              </option>
            ))}
          </select>
        )}
        {b.action === 'eyes' && (
          <select className="select" value={b.arg ?? ''} disabled={busy} aria-label="Which light show" onChange={(e) => onBind(item.key, { action: 'eyes', arg: e.target.value })}>
            {st.eye_shows.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        )}
        <button type="button" className="btn small ghost" disabled={busy} onClick={() => onTest(item.key)} title="Send a pretend one through this action">
          Test
        </button>
      </div>
    </div>
  );
}

function GestureLab({ st, onStatus }: { st: SensesStatus; onStatus: (s: SensesStatus) => void }) {
  const [name, setName] = useState('');
  const [err, setErr] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState('');
  const ready = useApp((s) => s.link?.state === 'ready');
  const cap = st.capture;
  const recording = cap?.state === 'recording';
  const start = async () => {
    setErr(null);
    try {
      await api.sensesCapture(name.trim(), 3);
      await refreshSenses();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const label = async (raw: number, n: string) => {
    setErr(null);
    try {
      onStatus(await api.sensesLabel(raw, n));
      setEditing(null);
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const seen = st.custom.filter((c) => c.stats?.frames).sort((a, b) => (b.stats?.last_ms ?? 0) - (a.stats?.last_ms ?? 0));
  return (
    <Card title="Gesture lab" sub="Beni’s hand classifier knows more shapes than Beni uses. Teach the gateway a name for one, then give it an action above.">
      <div className="stack">
        <ol className="sm lab-steps">
          <li>Stand 1 to 2 m in front of Beni’s camera, in good light, with Beni looking at you.</li>
          <li>Type a name, press Record, and hold the gesture up for 3 seconds.</li>
          <li>The shape Beni sees most gets the name. Show it again any time and it counts.</li>
        </ol>
        <div className="row wrap" style={{ gap: 8 }}>
          <input className="input grow" list="sense-names" placeholder="Name, e.g. fist" value={name} onChange={(e) => setName(e.target.value)} disabled={recording} aria-label="Gesture name" maxLength={32} />
          <datalist id="sense-names">
            {st.suggested_names.map((n) => (
              <option key={n} value={n} />
            ))}
          </datalist>
          <button type="button" className={`btn ${recording ? 'warn' : 'primary'}`} disabled={!name.trim() || recording || !ready} onClick={() => void start()}>
            <Icon name="record" size={16} /> {recording ? `Hold it… ${Math.ceil(cap?.left_s ?? 0)}` : 'Record 3 s'}
          </button>
        </div>
        {!ready && <p className="sm dim">Beni isn’t connected, so the lab can’t see you yet.</p>}
        {cap && cap.state !== 'recording' && (
          <p className={`sm ${cap.state === 'done' ? 'ok' : cap.state === 'failed' ? 'err' : ''}`} role="status">
            {cap.state === 'done' && `Got it: shape #${cap.result?.raw} is now “${cap.name}” (${cap.result?.frames} of ${cap.result?.of} frames).`}
            {cap.state === 'known' && `That’s Beni’s own “${cap.result?.is}”, which it already knows. Try another shape.`}
            {cap.state === 'failed' && `I didn’t see one clear shape (${cap.frames} frames). Try closer to the camera, facing it, in good light.`}
          </p>
        )}
        {recording && (
          <div className="sense-meter" aria-label="Recording">
            <span style={{ width: `${Math.round((1 - (cap?.left_s ?? 0) / (cap?.seconds || 3)) * 100)}%` }} />
          </div>
        )}
        <StatusLine tone="err">{err}</StatusLine>
        <div>
          <h4 className="sense-h4">Shapes Beni has seen</h4>
          {seen.length ? (
            <ul className="lab-list">
              {seen.map((c) => (
                <li key={c.key} className="lab-item">
                  <span className="mono dim">#{c.code}</span>
                  {editing === c.code ? (
                    <>
                      <input className="input grow" value={draft} autoFocus maxLength={32} onChange={(e) => setDraft(e.target.value)} aria-label={`Name for shape ${c.code}`} />
                      <button type="button" className="btn small primary" onClick={() => void label(c.code, draft)}>
                        Save
                      </button>
                      <button type="button" className="btn small ghost" onClick={() => setEditing(null)}>
                        Cancel
                      </button>
                    </>
                  ) : (
                    <>
                      <span className="grow">
                        {c.named ? <b>{c.name}</b> : <span className="dim">no name</span>}
                        {c.hint && <span className="sm dim"> ({c.hint})</span>}
                        <span className="sm dim"> · {c.stats?.frames} frames, best {Math.round((c.stats?.best ?? 0) * 100)}%</span>
                      </span>
                      <button
                        type="button"
                        className="btn small ghost"
                        onClick={() => {
                          setEditing(c.code);
                          setDraft(c.named ? c.name : '');
                        }}
                      >
                        {c.named ? 'Rename' : 'Name'}
                      </button>
                      {c.named && (
                        <button type="button" className="btn small ghost" onClick={() => void label(c.code, '')}>
                          Forget
                        </button>
                      )}
                    </>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="sm dim">None yet: once Beni sees hands, every shape it recognises is listed here, named or not.</p>
          )}
        </div>
      </div>
    </Card>
  );
}

export default function SensesPage() {
  useSensesLive(1000);
  const st = useSenses((s) => s.status);
  const error = useSenses((s) => s.error);
  const feed = useSenses((s) => s.feed);
  const sounds = useSounds();
  const now = useNow(1000);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const write = async (body: Parameters<typeof api.sensesUpdate>[0]) => {
    setBusy(true);
    setErr(null);
    try {
      setSensesStatus(await api.sensesUpdate(body));
    } catch (e) {
      setErr((e as Error).message);
    }
    setBusy(false);
  };
  const test = async (key: string) => {
    setErr(null);
    try {
      await api.sensesTest(key);
      await refreshSenses();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const named = useMemo(() => st?.custom.filter((c) => c.named) ?? [], [st]);
  const recent = feed.slice(-12).reverse();
  if (!st) {
    return (
      <div className="stack">
        <PageHead title="Senses" />
        <p className="sm dim">{error ? `Senses aren’t available: ${error}` : 'Loading…'}</p>
      </div>
    );
  }
  const bind = (key: string, b: SenseBinding) => void write({ bindings: { [key]: b } });
  const rename = async (key: string, name: string) => {
    setErr(null);
    try {
      setSensesStatus(await api.sensesName(key, name));
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const row = (it: SenseItem) => (
    <BindingRow key={it.key} item={it} st={st} sounds={sounds} onBind={bind} onTest={(k) => void test(k)} onRename={it.kind === 'gesture' ? (k, n) => void rename(k, n) : undefined} busy={busy} />
  );
  return (
    <div className="stack">
      <PageHead
        title="Senses"
        sub="Beni feels touch through its motors (no touch pads: a hand on its head moves the head motor) and reads hand gestures with its camera, but only while it is standing. Choose what happens when it does."
      />
      <p className={`sm ${st.reading ? 'ok' : 'dim'}`} role="status">
        <Icon name={st.reading ? 'check' : 'info'} size={14} /> {st.reading ? 'Reading Beni’s senses live.' : st.error ? `Not reading yet: ${st.error}` : 'Not reading: Beni isn’t connected.'}
      </p>
      <StatusLine tone="err">{err}</StatusLine>
      <Card title="In the conversation">
        <div className="stack">
          <SwitchRow title="Claude reacts" sub="For gestures and touches set to “Claude reacts”: Beni says something in character (at most every few seconds, never in the middle of something)." checked={st.settings.react} disabled={busy} onChange={(v) => void write({ settings: { react: v } })} />
          <SwitchRow title="Show them in the chat" sub="Every gesture and touch appears in the conversation, with what was done about it." checked={st.settings.notes} disabled={busy} onChange={(v) => void write({ settings: { notes: v } })} />
          <SwitchRow title="Your own gestures" sub="Use the gestures named in the gesture lab below (the gateway votes on them like Beni does: held for about a second)." checked={st.settings.custom} disabled={busy} onChange={(v) => void write({ settings: { custom: v } })} />
        </div>
      </Card>
      <Card title="Gestures Beni knows" sub="Its camera looks for these while it stands and a person is in view, and it reacts by itself. If a name doesn’t match the hand shape that triggers it, rename it.">
        <div className="sense-binds">{st.gestures.map(row)}</div>
      </Card>
      <Card title="Touches" sub="Felt through the motors: the head motor feels a stroke or a turn, the legs feel a press or being lifted.">
        <div className="sense-binds">{st.touches.map(row)}</div>
      </Card>
      {named.length > 0 && (
        <Card title="Your gestures" sub="Named in the gesture lab.">
          <div className="sense-binds">{named.map(row)}</div>
        </Card>
      )}
      <GestureLab st={st} onStatus={setSensesStatus} />
      <Card title="Lately">
        {recent.length ? (
          <ul className="sense-feed">
            {recent.map((e) => (
              <SenseRow key={e.id} ev={e} now={now} />
            ))}
          </ul>
        ) : (
          <p className="sm dim">Nothing sensed since the gateway started.</p>
        )}
      </Card>
      <details className="card tinker">
        <summary>For tinkerers: how the log is being read</summary>
        <div className="stack-sm sm">
          <p className="dim">Records read from Beni’s black-box topic log, and the layout each gesture topic decoded with (unchecked layouts are solved from the record length).</p>
          <pre className="mono sense-pre">{JSON.stringify({ counts: st.counts, layouts: st.layouts, unparsed: st.unparsed }, null, 2)}</pre>
        </div>
      </details>
    </div>
  );
}
