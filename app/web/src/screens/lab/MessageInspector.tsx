import { useMemo, useState } from 'react';
import type { WireMessage } from '../../api/types';
import { HexView } from '../../components/HexView';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { ChipGroup, Empty } from '../../components/ui';
import { useMessagesChannel } from '../../hooks';
import { downloadJson, stamp } from '../../lib/download';
import { formatTime } from '../../lib/format';
import { objKey as keyOf } from '../../lib/keys';
import { clearMessages, useApp } from '../../store';

const MAX_ROWS = 400;


function Row({ m, showHex }: { m: WireMessage; showHex: boolean }) {
  const [open, setOpen] = useState(false);
  const hasDecoded = m.decoded !== undefined && m.decoded !== null;
  return (
    <li className={`msg-row ${open ? 'open' : ''}`}>
      <button type="button" className="msg-line" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="mono xs faint msg-ts">{formatTime(m.ts)}</span>
        <span className={`badge ${m.dir === 'tx' ? 'warn' : 'info'}`}>{m.dir === 'tx' ? '→ tx' : '← rx'}</span>
        <span className="mono small msg-topic">{m.topic}</span>
        <span className="xs dim msg-meta">
          {m.kind}
          {m.seq !== undefined && m.seq !== null ? ` #${m.seq}` : ''} · {m.size} B{m.message ? ` · ${m.message}` : ''}
        </span>
      </button>
      {open && (
        <div className="msg-body">
          {hasDecoded && !showHex && <JsonView value={m.decoded} openDepth={2} maxHeight={320} />}
          {(showHex || !hasDecoded) && <HexView hex={m.raw_hex} />}
          {hasDecoded && showHex && (
            <details className="details-plain">
              <summary>Decoded</summary>
              <JsonView value={m.decoded} />
            </details>
          )}
        </div>
      )}
    </li>
  );
}

export default function MessageInspector() {
  useMessagesChannel();
  const live = useApp((s) => s.messages);
  const seen = useApp((s) => s.messagesSeen);
  const [frozen, setFrozen] = useState<WireMessage[]>();
  const paused = frozen !== undefined;
  const [frozenSeen, setFrozenSeen] = useState(0);
  const [topic, setTopic] = useState('');
  const [dir, setDir] = useState<'all' | 'tx' | 'rx'>('all');
  const [kind, setKind] = useState<'all' | 'ctl' | 'sealed' | 'plain'>('all');
  const [showHex, setShowHex] = useState(false);
  const source = frozen ?? live;
  const filtered = useMemo(() => {
    const t = topic.trim().toLowerCase();
    return source.filter((m) => (dir === 'all' || m.dir === dir) && (kind === 'all' || m.kind === kind) && (!t || m.topic.toLowerCase().includes(t) || (m.message ?? '').toLowerCase().includes(t)));
  }, [source, topic, dir, kind]);
  const rows = filtered.slice(-MAX_ROWS).reverse();
  const newSincePause = frozen ? Math.max(0, seen - frozenSeen) : 0;
  return (
    <div className="stack">
      {/* one compact toolbar that stays at the top while the list scrolls */}
      <div className="lab-bar" role="toolbar" aria-label="Messages">
        <div className="lab-bar-row">
          <label htmlFor="msg-topic" className="sr-only">
            Filter by topic
          </label>
          <input id="msg-topic" className="input mono grow" placeholder="filter topic or message…" value={topic} onChange={(e) => setTopic(e.target.value)} autoCapitalize="off" spellCheck={false} />
          <button
            type="button"
            className={`btn small ${paused ? 'primary' : ''}`}
            aria-pressed={paused}
            aria-label={paused ? 'Resume' : 'Pause'}
            onClick={() => {
              if (paused) setFrozen(undefined);
              else {
                setFrozen(live);
                setFrozenSeen(seen);
              }
            }}
          >
            <Icon name={paused ? 'play' : 'pause'} size={16} /> <span className="lab-bar-label">{paused ? 'Resume' : 'Pause'}</span>
            {paused && newSincePause ? ` +${newSincePause}` : ''}
          </button>
          <button type="button" className={`icon-btn filled ${showHex ? 'active' : ''}`} aria-pressed={showHex} aria-label="Raw hex" title="Show raw hex" onClick={() => setShowHex(!showHex)}>
            <Icon name="terminal" size={18} />
          </button>
          <button type="button" className="icon-btn filled" aria-label="Export" title="Export the shown messages as JSON" onClick={() => downloadJson(filtered, `beni-messages-${stamp()}.json`)} disabled={filtered.length === 0}>
            <Icon name="download" size={18} />
          </button>
          <button type="button" className="icon-btn filled" aria-label="Clear" title="Clear the buffer" onClick={() => clearMessages()}>
            <Icon name="trash" size={18} />
          </button>
        </div>
        <div className="lab-bar-chips">
          <ChipGroup
            label="Direction"
            value={dir}
            onChange={setDir}
            options={[
              { value: 'all', label: 'All' },
              { value: 'tx', label: '→ TX' },
              { value: 'rx', label: '← RX' },
            ]}
          />
          <ChipGroup
            label="Kind"
            value={kind}
            onChange={setKind}
            options={[
              { value: 'all', label: 'Any kind' },
              { value: 'sealed', label: 'sealed' },
              { value: 'plain', label: 'plain' },
              { value: 'ctl', label: 'ctl' },
            ]}
          />
        </div>
        <p className="xs faint lab-bar-count">
          {filtered.length} shown of {source.length} buffered · {seen} received since opening the app{filtered.length > MAX_ROWS ? ` · newest ${MAX_ROWS} rendered` : ''}
        </p>
      </div>
      {rows.length === 0 ? (
        <Empty icon="list" title="No messages yet">
          The gateway streams every message in and out while this page is open.
        </Empty>
      ) : (
        <ul className="msg-list card flush" aria-label="Wire messages, newest first">
          {rows.map((m) => (
            <Row key={keyOf(m)} m={m} showHex={showHex} />
          ))}
        </ul>
      )}
    </div>
  );
}
