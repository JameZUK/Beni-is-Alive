import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router';
import type { StreamValue } from '../../api/types';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { Sparkline } from '../../components/Sparkline';
import { Empty, KV } from '../../components/ui';
import { useNow } from '../../hooks';
import { numericLeaves } from '../../lib/derive';
import { downloadJson, stamp } from '../../lib/download';
import { formatNumber, formatTime, preview, timeAgo } from '../../lib/format';
import { refreshState, useApp } from '../../store';

function stripTags(v: unknown): unknown {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return v;
  const o = { ...(v as Record<string, unknown>) };
  delete o._tags;
  return o;
}

function Detail({ s }: { s: StreamValue }) {
  const hist = useApp((st) => st.streamHistory[s.key]);
  const [showTags, setShowTags] = useState(false);
  const series = useMemo(() => {
    const out: Record<string, number[]> = {};
    for (const h of hist ?? []) {
      const leaves = numericLeaves(stripTags(h.value));
      for (const [k, n] of Object.entries(leaves)) (out[k] ??= []).push(n);
    }
    return Object.entries(out)
      .filter(([, arr]) => arr.length >= 2)
      .slice(0, 12);
  }, [hist]);
  return (
    <div className="stream-detail">
      <div className="grid-2">
        <div className="stack-sm">
          <KV
            items={[
              ['Topic', <code key="t">{s.topic}</code>],
              ['Message', <code key="m">{s.message ?? '—'}</code>],
              ['Last update', s.ts ? formatTime(s.ts) : 'never'],
              ['Count / rate', `${s.count} · ${formatNumber(s.rate_hz, 2)} Hz`],
            ]}
          />
          <div className="row between">
            <span className="small dim" style={{ fontWeight: 600 }}>
              Latest value
            </span>
            <label className="row xs dim" style={{ gap: 6 }}>
              <input type="checkbox" checked={showTags} onChange={(e) => setShowTags(e.target.checked)} /> show _tags
            </label>
          </div>
          <JsonView value={showTags ? s.value : stripTags(s.value)} openDepth={2} maxHeight={360} />
        </div>
        <div className="stack-sm">
          <div className="small dim" style={{ fontWeight: 600 }}>
            History ({hist?.length ?? 0} samples this session)
          </div>
          {series.length === 0 ? (
            <p className="small dim">Numeric fields get a sparkline once two samples have arrived.</p>
          ) : (
            series.map(([k, arr]) => (
              <div key={k} className="series">
                <div className="row between xs">
                  <span className="mono">{k}</span>
                  <span className="mono dim">{formatNumber(arr[arr.length - 1], 2)}</span>
                </div>
                <Sparkline values={arr} height={32} label={k} />
              </div>
            ))
          )}
          {hist && hist.length > 0 && (
            <button type="button" className="btn small ghost" onClick={() => downloadJson(hist, `beni-stream-${s.key.replace(/\//g, '_')}-${stamp()}.json`)}>
              <Icon name="download" size={16} /> Export history
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export default function StreamExplorer() {
  const streams = useApp((s) => s.streams);
  const [params, setParams] = useSearchParams();
  const open = params.get('key');
  const [q, setQ] = useState('');
  const [activeOnly, setActiveOnly] = useState(false);
  const now = useNow(1000);
  const list = useMemo(
    () =>
      Object.values(streams)
        .filter((s) => (!q || s.key.includes(q.toLowerCase()) || (s.message ?? '').toLowerCase().includes(q.toLowerCase())) && (!activeOnly || s.count > 0))
        .sort((a, b) => a.key.localeCompare(b.key)),
    [streams, q, activeOnly],
  );
  const total = Object.keys(streams).length;
  return (
    <div className="stack">
      <div className="card row wrap">
        <label htmlFor="stream-q" className="sr-only">
          Filter streams
        </label>
        <input id="stream-q" className="input grow" style={{ minWidth: 180 }} placeholder={`Filter ${total} streams…`} value={q} onChange={(e) => setQ(e.target.value)} autoCapitalize="off" spellCheck={false} />
        <label className="row small" style={{ gap: 6 }}>
          <input type="checkbox" checked={activeOnly} onChange={(e) => setActiveOnly(e.target.checked)} /> active only
        </label>
        <button type="button" className="btn small" onClick={() => void refreshState()}>
          <Icon name="refresh" size={16} /> Reload
        </button>
      </div>
      {list.length === 0 ? (
        <Empty icon="activity" title={total ? 'No stream matches' : 'No streams yet'} />
      ) : (
        <div className="table-wrap card flush">
          <table className="data streams-table">
            <thead>
              <tr>
                <th scope="col">Stream</th>
                <th scope="col">Count</th>
                <th scope="col">Rate</th>
                <th scope="col">Age</th>
                <th scope="col" className="hide-sm">
                  Latest
                </th>
              </tr>
            </thead>
            <tbody>
              {list.map((s) => {
                const isOpen = open === s.key;
                const stale = !s.ts || now - s.ts > 10_000;
                return (
                  <FragmentRow
                    key={s.key}
                    s={s}
                    isOpen={isOpen}
                    stale={stale}
                    age={s.ts ? timeAgo(s.ts, now) : 'never'}
                    onToggle={() => setParams(isOpen ? {} : { key: s.key }, { replace: true })}
                  />
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function FragmentRow({ s, isOpen, stale, age, onToggle }: { s: StreamValue; isOpen: boolean; stale: boolean; age: string; onToggle: () => void }) {
  return (
    <>
      <tr className="clickable" onClick={onToggle}>
        <td>
          <button type="button" className="link-btn mono small" aria-expanded={isOpen} onClick={(e) => { e.stopPropagation(); onToggle(); }}>
            <Icon name={isOpen ? 'chevronDown' : 'chevronRight'} size={14} /> {s.key}
          </button>
          {s.message && <div className="xs faint">{s.message}</div>}
        </td>
        <td className="mono">{s.count}</td>
        <td className="mono">{formatNumber(s.rate_hz, 1)}</td>
        <td className={stale ? 'faint' : ''}>{age}</td>
        <td className="mono xs dim hide-sm" style={{ maxWidth: 360 }}>
          <span className="ellipsis" style={{ display: 'block' }}>{s.value === null || s.value === undefined ? '—' : preview(stripTags(s.value), 90)}</span>
        </td>
      </tr>
      {isOpen && (
        <tr>
          <td colSpan={5} style={{ background: 'var(--bg-elev)' }}>
            <Detail s={s} />
          </td>
        </tr>
      )}
    </>
  );
}
