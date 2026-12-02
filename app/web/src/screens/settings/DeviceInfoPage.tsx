import { useState } from 'react';
import { DangerBadge } from '../../components/ui';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { Card, KV, PageHead, Spinner } from '../../components/ui';
import { DEVICE_READS } from '../../lib/commands';
import { formatTime } from '../../lib/format';
import { refreshDevice, runCommand, useApp, type RunOutcome } from '../../store';

function ReadRow({ path, result, busy, onRun }: { path: string; result?: RunOutcome; busy: boolean; onRun: () => void }) {
  return (
    <li className="read-row">
      <div className="row">
        <code className="grow ellipsis">{path}</code>
        {result && <span className={`badge ${result.ok ? 'ok' : 'error'}`}>{result.ok ? `${Math.round(result.latency_ms ?? result.client_ms)} ms` : 'error'}</span>}
        <button type="button" className="btn small" onClick={onRun} disabled={busy} aria-label={`Run ${path}`}>
          {busy ? <Spinner size={16} /> : <Icon name="play" size={14} />} Run
        </button>
      </div>
      {result && (
        <div style={{ marginTop: 8 }}>
          {result.error && <p className="small" style={{ color: 'var(--danger)' }}>{result.error}</p>}
          {result.response && <JsonView value={result.response} openDepth={1} maxHeight={240} />}
        </div>
      )}
    </li>
  );
}

export default function DeviceInfoPage() {
  const device = useApp((s) => s.device);
  const loading = useApp((s) => s.deviceLoading);
  const error = useApp((s) => s.deviceError);
  const commands = useApp((s) => s.commands);
  const [results, setResults] = useState<Record<string, RunOutcome>>({});
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const reads = DEVICE_READS.filter((p) => !commands || commands.some((c) => c.path === p));

  const run = async (path: string) => {
    setBusy((b) => ({ ...b, [path]: true }));
    const r = await runCommand(path, {}, { silent: true });
    setResults((x) => ({ ...x, [path]: r }));
    setBusy((b) => ({ ...b, [path]: false }));
  };
  const modes = device?.capabilities?.video_modes ?? [];
  return (
    <div>
      <PageHead
        title="Device info"
        sub="Everything Beni says about itself."
        actions={
          <button type="button" className="btn small" onClick={() => void refreshDevice()} disabled={loading}>
            {loading ? <Spinner size={16} /> : <Icon name="refresh" size={16} />} Refresh
          </button>
        }
      />
      {error && !device && <p className="small" style={{ color: 'var(--danger)' }}>Couldn't load device info: {error}</p>}
      <div className="grid-2">
        <div className="stack">
          <Card title="Identity">
            <KV
              items={[
                ['Name', device?.name],
                ['Serial', <code key="sn">{device?.sn ?? '—'}</code>],
                ['Core board SN', <code key="cb">{device?.core_board_sn ?? '—'}</code>],
                ['Firmware', device?.firmware],
                ['Hardware', device?.hardware],
                ['Loader', device?.loader],
                ['Activated', device?.activated === undefined ? '—' : device.activated ? `Yes (state ${device.activation_state ?? '?'})` : `No (state ${device.activation_state ?? '?'})`],
                ['Crypto batch', <code key="b">{device?.crypto?.batch_id ?? '—'}</code>],
              ]}
            />
          </Card>
          <Card title="Network">
            <KV
              items={[
                ['IP', device?.network?.ip],
                ['Hostname', device?.network?.hostname],
                ['SSID', device?.network?.ssid],
                ['MAC', device?.network?.mac],
              ]}
            />
          </Card>
          <Card title="Video modes" sub="capabilities.video_modes (from capability/hardware_snapshot)">
            {modes.length === 0 ? (
              <p className="small dim">None reported.</p>
            ) : (
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr>
                      <th scope="col">id</th>
                      <th scope="col">Resolution</th>
                      <th scope="col">fps</th>
                      <th scope="col">Aspect</th>
                    </tr>
                  </thead>
                  <tbody>
                    {modes.map((m) => (
                      <tr key={m.id}>
                        <td className="mono">{m.id}</td>
                        <td>{m.resolution}</td>
                        <td>{m.fps}</td>
                        <td>{m.aspect?.join(', ') ?? '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </div>
        <div className="stack">
          <Card
            title="Read commands"
            sub="Side-effect free queries; run any or all."
            actions={
              <button type="button" className="btn small primary" onClick={async () => { for (const p of reads) await run(p); }}>
                Run all
              </button>
            }
          >
            <ul className="list read-list">
              {reads.map((p) => (
                <ReadRow key={p} path={p} result={results[p]} busy={!!busy[p]} onRun={() => void run(p)} />
              ))}
            </ul>
            <p className="xs faint" style={{ marginTop: 8 }}>
              <DangerBadge danger="read" /> commands only. Full raw device record in Lab → Dossier.
            </p>
          </Card>
          {device?.raw && (
            <Card title="Raw device record" sub={`GET /api/device · ${formatTime(Date.now(), false)}`}>
              <JsonView value={device.raw} openDepth={1} maxHeight={360} />
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
