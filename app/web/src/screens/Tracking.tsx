import { useMemo } from 'react';
import { Link } from 'react-router';
import { Outcome, SchemaNote, useCommand } from '../components/Command';
import { Icon } from '../components/Icon';
import { JsonView } from '../components/JsonView';
import { ParamTable } from '../components/ParamTable';
import { Card, ChipGroup, KV, PageHead } from '../components/ui';
import { useNow, useTracking } from '../hooks';
import { build, CMD, TRACKING_ALGOS, TRACKING_MODELS } from '../lib/commands';
import { deriveTargets, findNumber, STREAM, type Box } from '../lib/derive';
import { formatNumber, timeAgo } from '../lib/format';
import { enumEntries } from '../lib/schema';
import { follow } from '../lib/follow';
import { useApp, useStream } from '../store';

function useEnumOptions(re: RegExp, fallback: { id: number; label: string }[]) {
  const schema = useApp((s) => s.schema);
  return useMemo(() => {
    const name = Object.keys(schema?.enums ?? {}).find((n) => re.test(n));
    const entries = enumEntries(schema, name);
    return entries.length ? entries.map(([label, id]) => ({ id, label })) : fallback;
  }, [schema, re, fallback]);
}

const ALGO_RE = /track.*algo|algo.*type/i;
const MODEL_RE = /track.*model|model.*type/i;

function Controls() {
  const algo = useCommand(CMD.trackingAlgo);
  const model = useCommand(CMD.trackingModel);
  const algos = useEnumOptions(ALGO_RE, TRACKING_ALGOS);
  const algoCurrent = findNumber(algo.last?.response, [/^current_?model_?version$/i]);
  const trkStream = useStream(STREAM.tracking);
  const targetLabel = ((trkStream?.value as { _meaning?: { labels?: Record<string, string> } } | undefined)?._meaning?.labels ?? {}).targetType;
  const models = useEnumOptions(MODEL_RE, TRACKING_MODELS);
  return (
    <Card title="Tracker model">
      <div className="stack">
        <p className="small dim">
          Follow-me is on the <Link to="/drive">Drive</Link> screen: tap a person on the video, then pick Watch, Follow or Side.
        </p>
        <div className="stack-sm">
          <div className="small dim" style={{ fontWeight: 600 }}>
            Tracker model version{algoCurrent !== undefined ? ` · active v${algoCurrent}` : ''}
          </div>
          <ChipGroup
            label="Tracker model version"
            value={algoCurrent}
            disabled={algo.busy || algo.missing || algo.noSchema}
            onChange={(id) => void algo.run((f) => build.trackingAlgo(f, id), { label: `Tracker model ${algos.find((a) => a.id === id)?.label ?? id}` })}
            options={algos.map((a) => ({ value: a.id, label: a.label }))}
          />
          <SchemaNote path={CMD.trackingAlgo} data={build.trackingAlgo(undefined, 0)} />
          {algo.last?.ok && algo.last.unconfirmed ? (
            <p className="xs dim">
              Sent. Beni doesn’t acknowledge the tracker model, so it can’t be confirmed here; the target type below shows what it is tracking ({targetLabel ?? '—'}).
            </p>
          ) : (
            <Outcome r={algo.last} />
          )}
        </div>
        <div className="stack-sm">
          <div className="small dim" style={{ fontWeight: 600 }}>
            Model
          </div>
          <ChipGroup
            label="Tracking model"
            value={undefined}
            disabled={model.busy || model.missing || model.noSchema}
            onChange={(id) => void model.run((f) => build.trackingModel(f, id), { label: `Model: ${models.find((a) => a.id === id)?.label ?? id}` })}
            options={models.map((a) => ({ value: a.id, label: a.label }))}
          />
          <SchemaNote path={CMD.trackingModel} data={build.trackingModel(undefined, 0)} />
          <Outcome r={model.last} />
          <p className="xs dim">Beni’s tracker ignores this switch on purpose (it is disabled in the firmware). To follow a dog, tap the dog on the Drive video: the tracker switches to dogs by itself.</p>
        </div>

      </div>
    </Card>
  );
}

function Status() {
  const trk = useTracking();
  const now = useNow(1000);
  const raw = trk.stream?.value;
  const uwb = findNumber(raw, [/uwb_?follow/i]);
  return (
    <Card title="Status" sub={trk.stream ? `Updated ${timeAgo(trk.stream.ts, now)} · ${formatNumber(trk.stream.rate_hz, 1)} Hz` : 'No tracking status yet'}>
      <KV
        items={[
          ['State', trk.enabled === undefined ? '—' : trk.enabled ? 'Tracking' : 'Idle'],
          ['Target id', trk.targetId ?? '—'],
          ['Target type', trk.mode ?? '—'],
          ['Targets', trk.targetCount ?? '—'],
          ['Distance', trk.distance !== undefined ? String(trk.distance) : '—'],
          ['Speed', trk.speed !== undefined ? String(trk.speed) : '—'],
          ['UWB follow', uwb === undefined ? '—' : uwb ? 'On' : 'Off'],
        ]}
      />
      <details className="details-plain">
        <summary>Raw status</summary>
        <JsonView value={raw} />
      </details>
    </Card>
  );
}

function Targets() {
  const s = useStream(STREAM.targets);
  const canSelect = true;
  const select = (b: Box) => void follow.start('spotlight', Number(b.id)).catch(() => undefined);
  const now = useNow(500);
  const frame = useMemo(() => deriveTargets(s?.value), [s]);
  const stale = !s || now - s.ts > 3000;
  return (
    <Card
      title="Target data"
      sub={s ? `${formatNumber(s.rate_hz, 1)} Hz · ${s.count} frames · ${timeAgo(s.ts, now)}` : 'data/tracking/target_data has not arrived yet'}
    >
      <div className="target-canvas" aria-label="Target positions">
        <svg viewBox="0 0 160 90" preserveAspectRatio="xMidYMid meet" role="img" aria-label={`${frame.boxes.length} target box(es)`}>
          <rect x="0" y="0" width="160" height="90" rx="3" fill="var(--video-bg)" />
          <path d="M53.3 0V90M106.6 0V90M0 30H160M0 60H160" stroke="rgba(255,255,255,.08)" strokeWidth="0.4" />
          {!stale &&
            frame.boxes.map((b) => (
              <g
                key={b.id}
                className={canSelect ? 'target-box selectable' : 'target-box'}
                role={canSelect ? 'button' : undefined}
                tabIndex={canSelect ? 0 : undefined}
                aria-label={canSelect ? `Track target ${b.id}` : undefined}
                onClick={canSelect ? () => select(b) : undefined}
                onKeyDown={canSelect ? (e) => (e.key === 'Enter' || e.key === ' ') && select(b) : undefined}
              >
                <rect x={b.x * 160} y={b.y * 90} width={b.w * 160} height={b.h * 90} fill="var(--accent-soft)" stroke={b.primary ? 'var(--accent)' : '#fff'} strokeWidth={b.primary ? 1 : 0.6} rx="1" />
                <text x={b.x * 160 + 1.5} y={b.y * 90 + 5} fontSize="4" fill="#fff">
                  #{b.id}
                  {b.label ? ` ${b.label}` : ''}
                  {b.score !== undefined ? ` ${(b.score * (b.score <= 1 ? 100 : 1)).toFixed(0)}%` : ''}
                </text>
              </g>
            ))}
          {(stale || frame.boxes.length === 0) && (
            <text x="80" y="47" fontSize="5" fill="rgba(255,255,255,.5)" textAnchor="middle">
              {stale ? 'no recent target data' : 'no targets in frame'}
            </text>
          )}
        </svg>
      </div>
      {canSelect && frame.boxes.length > 0 && !stale && <p className="xs dim">Tap a box to track that target (Spotlight: select by id + box centre, then the camera mission).</p>}
      {frame.boxes.length > 0 && !stale && (
        <div className="table-wrap" style={{ marginTop: 12 }}>
          <table className="data">
            <thead>
              <tr>
                <th scope="col">id</th>
                <th scope="col">x</th>
                <th scope="col">y</th>
                <th scope="col">w</th>
                <th scope="col">h</th>
              </tr>
            </thead>
            <tbody>
              {frame.boxes.map((b) => (
                <tr key={b.id}>
                  <td className="mono">
                    {b.id} {b.primary ? <Icon name="tracking" size={14} /> : null}
                  </td>
                  <td className="mono">{b.x.toFixed(3)}</td>
                  <td className="mono">{b.y.toFixed(3)}</td>
                  <td className="mono">{b.w.toFixed(3)}</td>
                  <td className="mono">{b.h.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <details className="details-plain">
        <summary>Latest raw target_data</summary>
        <JsonView value={s?.value} />
      </details>
    </Card>
  );
}

export default function Tracking() {
  return (
    <div>
      <PageHead title="Tracker internals" sub="Beni’s tracker model, its parameters and the raw target data." />
      <div className="grid-2">
        <div className="stack">
          <Controls />
          <Status />
        </div>
        <div className="stack">
          <Targets />
          <Card title="Tracker parameters" sub="tracking/param_query · tracking/param_update (float per paramId)">
            <ParamTable queryPath={CMD.trackingParamQuery} updatePath={CMD.trackingParamUpdate} keyFields={['paramId']} storageKey="beni.params.tracking" />
          </Card>
        </div>
      </div>
    </div>
  );
}
