import { useMemo, useState } from 'react';
import type { EventLevel, GatewayEvent } from '../../api/types';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { Badge, ChipGroup, Empty } from '../../components/ui';
import { downloadJson, stamp } from '../../lib/download';
import { formatTime } from '../../lib/format';
import { objKey } from '../../lib/keys';
import { clearEvents, refreshEvents, useApp } from '../../store';

const LEVELS: EventLevel[] = ['debug', 'info', 'warn', 'error'];

function EventRow({ e }: { e: GatewayEvent }) {
  const [open, setOpen] = useState(false);
  const hasData = e.data !== undefined && e.data !== null;
  return (
    <li className="event-row">
      <button type="button" className="msg-line" aria-expanded={hasData ? open : undefined} onClick={() => hasData && setOpen(!open)} style={{ cursor: hasData ? 'pointer' : 'default' }}>
        <span className="mono xs faint msg-ts">{formatTime(e.ts)}</span>
        <Badge kind={e.level === 'error' ? 'error' : e.level === 'warn' ? 'warn' : e.level === 'info' ? 'info' : ''}>{e.level}</Badge>
        <span className="xs dim">{e.source}</span>
        <span className="small grow break">{e.message}</span>
        {hasData && <Icon name={open ? 'chevronDown' : 'chevronRight'} size={14} />}
      </button>
      {open && hasData && (
        <div className="msg-body">
          <JsonView value={e.data} />
        </div>
      )}
    </li>
  );
}

export default function EventsLog() {
  const events = useApp((s) => s.events);
  const [min, setMin] = useState<EventLevel>('info');
  const [source, setSource] = useState('all');
  const [q, setQ] = useState('');
  const sources = useMemo(() => ['all', ...new Set(events.map((e) => e.source))], [events]);
  const filtered = useMemo(() => {
    const lvl = LEVELS.indexOf(min);
    const t = q.trim().toLowerCase();
    return events.filter((e) => LEVELS.indexOf(e.level) >= lvl && (source === 'all' || e.source === source) && (!t || e.message.toLowerCase().includes(t)));
  }, [events, min, source, q]);
  const rows = filtered.slice(-500).reverse();
  return (
    <div className="stack">
      <div className="lab-bar" role="toolbar" aria-label="Events">
        <div className="lab-bar-row">
          <label htmlFor="ev-q" className="sr-only">
            Search events
          </label>
          <input id="ev-q" className="input grow" placeholder="Search messages…" value={q} onChange={(e) => setQ(e.target.value)} />
          <label htmlFor="ev-src" className="sr-only">
            Source
          </label>
          <select id="ev-src" className="select lab-bar-select" value={source} onChange={(e) => setSource(e.target.value)}>
            {sources.map((s) => (
              <option key={s} value={s}>
                {s === 'all' ? 'All sources' : s}
              </option>
            ))}
          </select>
          <button type="button" className="icon-btn filled" aria-label="Fetch" title="Fetch the gateway's events" onClick={() => void refreshEvents()}>
            <Icon name="refresh" size={18} />
          </button>
          <button type="button" className="icon-btn filled" aria-label="Export" title="Export the shown events as JSON" onClick={() => downloadJson(filtered, `beni-events-${stamp()}.json`)} disabled={!filtered.length}>
            <Icon name="download" size={18} />
          </button>
          <button type="button" className="icon-btn filled" aria-label="Clear" title="Clear the list" onClick={clearEvents}>
            <Icon name="trash" size={18} />
          </button>
        </div>
        <div className="lab-bar-chips">
          <ChipGroup label="Minimum level" value={min} onChange={setMin} options={LEVELS.map((l) => ({ value: l, label: `${l}+` }))} />
        </div>
        <p className="xs faint lab-bar-count">
          {filtered.length} of {events.length} events
        </p>
      </div>
      {rows.length === 0 ? (
        <Empty icon="history" title="No events" />
      ) : (
        <ul className="msg-list card flush" aria-label="Events, newest first">
          {rows.map((e) => (
            <EventRow key={objKey(e)} e={e} />
          ))}
        </ul>
      )}
    </div>
  );
}
