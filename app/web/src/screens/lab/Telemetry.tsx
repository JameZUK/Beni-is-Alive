// What Beni reports: the analytics/telemetry events Beni hands to the app for Mondo's cloud
// (status/gateway/analytics_event_transfer). The gateway logs them locally and never forwards them
// (gateway beni/analytics.py, GET /api/privacy/analytics).
import { useCallback, useEffect, useState } from 'react';
import { apiBase } from '../../api/transport';
import { gatewayFetch } from '../../api';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { ChipGroup, Empty } from '../../components/ui';
import { formatTime } from '../../lib/format';

interface Entry {
  delivery_id: string;
  event: string;
  producer: string;
  occurred_ms: number;
  received_ms: number;
  attributes: Record<string, unknown>;
}
interface Resp {
  total_unique: number;
  offers_seen: number;
  by_event: Record<string, number>;
  events: Entry[];
}

function Row({ e }: { e: Entry }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="event-row">
      <button type="button" className="msg-line" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="mono xs faint msg-ts">{formatTime(e.occurred_ms || e.received_ms)}</span>
        <span className="small">{e.event}</span>
        <span className="xs dim grow">{e.producer}</span>
        <Icon name={open ? 'chevronDown' : 'chevronRight'} size={14} />
      </button>
      {open && (
        <div className="msg-body">
          <JsonView value={e.attributes} />
        </div>
      )}
    </li>
  );
}

export default function Telemetry() {
  const [data, setData] = useState<Resp | null>(null);
  const [event, setEvent] = useState('all');
  const load = useCallback(async () => {
    try {
      const q = event === 'all' ? '' : `&event=${encodeURIComponent(event)}`;
      const r = await gatewayFetch(`${apiBase()}/privacy/analytics?limit=300${q}`, { cache: 'no-store' });
      if (r.ok) setData((await r.json()) as Resp);
    } catch {
      /* gateway unreachable */
    }
  }, [event]);
  useEffect(() => {
    void load();
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, [load]);

  const kinds = Object.keys(data?.by_event ?? {});
  return (
    <div className="stack">
      <div className="card stack-sm">
        <div style={{ fontWeight: 600 }} className="row">
          <Icon name="shield" size={18} /> What Beni reports
        </div>
        <p className="small dim">
          Telemetry Beni hands to the app for upload to Mondo&apos;s cloud. The official app forwards it; this gateway only keeps it here so you can read it. Beni&apos;s own encrypted cloud connections (MQTT over TLS, HTTPS) are separate and not readable.
        </p>
        {data && (
          <p className="xs dim">
            {data.total_unique} unique events logged ({data.offers_seen} offers seen this session; Beni re-offers events it thinks were not delivered).
          </p>
        )}
        {kinds.length > 0 && (
          <ChipGroup
            label="Event type"
            scroll
            options={[{ value: 'all', label: 'All' }, ...kinds.map((k) => ({ value: k, label: `${k} (${data?.by_event[k]})` }))]}
            value={event}
            onChange={setEvent}
          />
        )}
      </div>
      {data && data.events.length > 0 ? (
        <ul className="msg-list card flush" aria-label="Telemetry events, newest first">
          {data.events.map((e) => (
            <Row key={e.delivery_id} e={e} />
          ))}
        </ul>
      ) : (
        <Empty title="No telemetry yet">Events arrive about once a minute while Beni is connected.</Empty>
      )}
    </div>
  );
}
