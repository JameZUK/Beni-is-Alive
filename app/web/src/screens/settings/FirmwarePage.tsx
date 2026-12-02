// Firmware: what each part of Beni runs, the update packages the gateway keeps, and installing one through
// Beni's own update service, no cloud (gateway beni/firmware.py). Two deliberate steps: "Send to Beni"
// (upload + Beni's check, nothing flashed) and "Install" (typed version to confirm; flashes the parts that
// differ, Beni restarts). Beni skips every part already on the package's version, so re-installing the running
// package only brings lagging parts (e.g. a Motion Tracker) up to date.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api, type FirmwareJob, type FirmwarePackage, type FirmwarePlanRow, type FirmwareStatus } from '../../api';
import { useCommand } from '../../components/Command';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { QuickForm } from '../../components/QuickForm';
import { Badge, Callout, Card, KV, Meter, PageHead, Spinner, StatusDot, StatusLine } from '../../components/ui';
import { useNow, usePageVisible } from '../../hooks';
import { CMD } from '../../lib/commands';
import { formatBytes, timeAgo } from '../../lib/format';

const CHUNK = 16 * 1024 * 1024; // browser -> gateway upload chunks (the gateway takes up to 32 MiB)
const ACTIVE = ['hashing', 'uploading', 'verifying', 'installing', 'rebooting', 'confirming'];
const FINISHED = ['done', 'failed', 'cancelled'];
const STEPS: { key: string; label: string; phases: string[] }[] = [
  { key: 'send', label: 'Send to Beni', phases: ['hashing', 'uploading'] },
  { key: 'check', label: 'Beni checks it', phases: ['verifying'] },
  { key: 'ready', label: 'Ready', phases: ['ready'] },
  { key: 'install', label: 'Install', phases: ['installing'] },
  { key: 'restart', label: 'Restart', phases: ['rebooting', 'confirming'] },
  { key: 'done', label: 'Done', phases: ['done'] },
];
const GROUPS: Record<string, string> = { core: 'Beni', motors: 'Motors', accessories: 'Accessories' };
const ACTION_BADGE: Record<string, string> = { update: 'accent', 'reflash (older)': 'warn', 'up to date': 'ok', 'not fitted': '', 'not in package': '' };

function ago(sec?: number | null, now?: number): string {
  return sec ? timeAgo(sec * 1000, now) : '—';
}

function Steps({ job }: { job: FirmwareJob }) {
  const at = STEPS.findIndex((s) => s.phases.includes(job.phase));
  const failed = job.phase === 'failed' || job.phase === 'cancelled';
  return (
    <ol className="fw-steps" aria-label="Update steps">
      {STEPS.map((s, i) => {
        const state = job.phase === 'done' || i < at ? 'done' : i === at ? (failed ? 'failed' : 'now') : 'todo';
        return (
          <li key={s.key} className={`fw-step ${state}`}>
            <span className="fw-step-dot" aria-hidden="true">
              {state === 'done' ? <Icon name="check" size={12} /> : i + 1}
            </span>
            <span>{s.label}</span>
          </li>
        );
      })}
    </ol>
  );
}

function JobCard({ job, names, onChange, busy, setBusy, setErr }: { job: FirmwareJob; names: Record<string, string>; onChange: () => void; busy: string | null; setBusy: (b: string | null) => void; setErr: (e: string | null) => void }) {
  const now = useNow(1000);
  const [typed, setTyped] = useState('');
  const act = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label);
    setErr(null);
    try {
      await fn();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
      onChange();
    }
  };
  const pct = job.total ? Math.min(100, Math.round(((job.sent ?? 0) / job.total) * 100)) : undefined;
  const installing = ['installing', 'rebooting', 'confirming'].includes(job.phase);
  const changed = Object.entries(job.changed ?? {});
  return (
    <Card
      title={`Update to ${job.version}`}
      sub={`${job.package} · started ${ago(job.started, now)}`}
      className={job.phase === 'failed' ? 'danger' : ''}
      actions={FINISHED.includes(job.phase) ? (
        <button type="button" className="btn small ghost" disabled={!!busy} onClick={() => void act('clear', () => api.firmwareClear())}>
          Dismiss
        </button>
      ) : undefined}
    >
      <Steps job={job} />
      {job.phase === 'uploading' && (
        <div className="stack" style={{ gap: 4 }}>
          <Meter value={pct} label="Upload" />
          <span className="xs dim">
            {formatBytes(job.sent)} of {formatBytes(job.total)}
            {job.rate ? ` · ${formatBytes(job.rate)}/s` : ''}
          </span>
        </div>
      )}
      {(job.phase === 'hashing' || job.phase === 'verifying') && (
        <p className="row" style={{ gap: 8 }}>
          <Spinner /> {job.phase === 'hashing' ? 'Checking the package on the gateway…' : 'Beni is checking the package…'}
        </p>
      )}
      {installing && (
        <Callout kind="warn" icon="alert">
          Installing. Don’t move Beni or its accessories, and don’t switch it off. It restarts once on its own; this page follows it.
        </Callout>
      )}
      {job.phase === 'ready' && (
        <div className="stack">
          <Callout icon="info">
            Beni has the package and has checked it. Nothing has been flashed yet. Install updates the parts listed as “update” below, then Beni restarts (a few minutes; it comes back by itself).
          </Callout>
          <form
            className="row wrap"
            style={{ gap: 8 }}
            onSubmit={(e) => {
              e.preventDefault();
              void act('install', () => api.firmwareInstall(typed.trim()));
            }}
          >
            <input className="input grow" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={`Type ${job.version} to confirm`} aria-label="Type the version to confirm" autoComplete="off" />
            <button type="submit" className="btn danger" disabled={typed.trim() !== job.version || !!busy}>
              {busy === 'install' ? 'Starting…' : 'Install'}
            </button>
          </form>
        </div>
      )}
      {job.phase === 'done' && (
        <Callout icon="check">
          {changed.length ? `Updated ${changed.length} part${changed.length === 1 ? '' : 's'}.` : 'Everything was already up to date.'}
        </Callout>
      )}
      {job.phase === 'failed' && (
        <Callout kind="danger" icon="alert">
          {job.error ?? 'The update failed.'}
        </Callout>
      )}
      {changed.length > 0 && (
        <div className="table-wrap">
          <table className="data">
            <tbody>
              {changed.map(([p, [a, b]]) => (
                <tr key={p}>
                  <td>
                    {names[p] ?? p} <span className="xs faint mono">{p}</span>
                  </td>
                  <td className="mono">{a ?? '—'}</td>
                  <td className="mono">→ {b}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <ul className="fw-log">
        {[...job.log].reverse().slice(0, 8).map((l, i) => (
          <li key={i}>
            <span className="xs faint">{ago(l.ts, now)}</span> {l.text}
          </li>
        ))}
      </ul>
      {!FINISHED.includes(job.phase) && !installing && (
        <button type="button" className="btn small" disabled={!!busy} onClick={() => void act('cancel', () => api.firmwareCancel())}>
          {busy === 'cancel' ? 'Cancelling…' : 'Cancel (nothing flashed)'}
        </button>
      )}
    </Card>
  );
}

function PlanTable({ rows }: { rows: FirmwarePlanRow[] }) {
  const shown = rows.filter((r) => r.running || r.package);
  const groups = ['core', 'motors', 'accessories'];
  return (
    <div className="table-wrap">
      <table className="data fw-plan">
        <thead>
          <tr>
            <th>Part</th>
            <th>Running</th>
            <th>Package</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {groups.flatMap((g) => {
            const rs = shown.filter((r) => r.group === g);
            if (!rs.length) return [];
            return [
              <tr key={g} className="fw-group">
                <td colSpan={4}>{GROUPS[g]}</td>
              </tr>,
              ...rs.map((r) => (
                <tr key={r.part} className={r.action === 'update' || r.action === 'reflash (older)' ? 'fw-changes' : ''}>
                  <td>
                    {r.name} <span className="xs faint mono">{r.part}</span>
                  </td>
                  <td className="mono">{r.running ?? '—'}</td>
                  <td className="mono">{r.package ?? '—'}</td>
                  <td>
                    <Badge kind={ACTION_BADGE[r.action] ?? ''}>{r.action}</Badge>
                  </td>
                </tr>
              )),
            ];
          })}
        </tbody>
      </table>
    </div>
  );
}

function AddPackage({ onDone, disabled }: { onDone: (p?: FirmwarePackage) => void; disabled?: boolean }) {
  const [state, setState] = useState<{ name: string; sent: number; total: number } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const cancel = useRef(false);
  const upload = async (file: File) => {
    setErr(null);
    cancel.current = false;
    setState({ name: file.name, sent: 0, total: file.size });
    try {
      let off = 0;
      let last: FirmwarePackage | undefined;
      while (off < file.size) {
        if (cancel.current) throw new Error('Cancelled');
        const r = await api.firmwareUploadChunk(file.name, off, file.size, file.slice(off, off + CHUNK));
        off = r.received;
        last = r.package;
        setState({ name: file.name, sent: off, total: file.size });
      }
      setState(null);
      onDone(last);
    } catch (e) {
      setErr((e as Error).message);
      setState(null);
    }
  };
  return (
    <div className="stack" style={{ gap: 6 }}>
      {state ? (
        <div className="stack" style={{ gap: 4 }}>
          <span className="sm">
            Adding <strong>{state.name}</strong>…
          </span>
          <Meter value={Math.round((state.sent / Math.max(1, state.total)) * 100)} label="Adding the package" />
          <span className="xs dim">
            {formatBytes(state.sent)} of {formatBytes(state.total)}{' '}
            <button type="button" className="btn small ghost" onClick={() => (cancel.current = true)}>
              Stop
            </button>
          </span>
        </div>
      ) : (
        <label className={`btn small ${disabled ? 'disabled' : ''}`}>
          <Icon name="plus" size={16} /> Add a package (.zip)
          <input
            type="file"
            accept=".zip,application/zip"
            hidden
            disabled={disabled}
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = '';
              if (f) void upload(f);
            }}
          />
        </label>
      )}
      {err && (
        <Callout kind="warn" icon="alert">
          {err}
        </Callout>
      )}
    </div>
  );
}

function PackageDetails({ pkg, names }: { pkg: FirmwarePackage; names: Record<string, string> }) {
  const d = pkg.details;
  if (!d) return null;
  const mb = d.main_board;
  const cb = d.camera_board;
  return (
    <details className="details-plain">
      <summary>What’s in this package</summary>
      <p className="xs dim" style={{ marginTop: 6 }}>
        Mondo publishes no changelog: this is what the package says about itself.
      </p>
      <KV
        items={[
          ['Package', pkg.package_id ?? '—'],
          ['Created', pkg.created_at ? pkg.created_at.replace('T', ' ').replace('Z', ' UTC') : '—'],
          ['Batch', pkg.batch ?? '—'],
          ...(mb?.system ? [['Main board system', <span key="s" className="mono">{mb.system}</span>] as [string, JSX.Element]] : []),
          ...(cb
            ? ([
                ['Camera board build', <span key="b" className="mono">{cb.built ?? cb.build}{cb.commit ? ` · ${cb.commit}` : ''}</span>],
                ['Camera SDK', <span key="k" className="mono">{cb.sdk_commit?.slice(0, 12) ?? '—'}</span>],
                ['Camera security', cb.security ?? '—'],
              ] as [string, JSX.Element | string][])
            : []),
          ['Install strategy', d.strategy ? `${d.strategy.max_concurrent ?? '?'} parts at a time · ${Math.round((d.strategy.global_timeout ?? 0) / 60)} min limit` : '—'],
        ]}
      />
      {mb && (
        <>
          <div className="xs dim" style={{ fontWeight: 700, marginTop: 10 }}>
            Main board partitions
          </div>
          <div className="row wrap" style={{ gap: 6, marginTop: 4 }}>
            {mb.partitions.map((p) => (
              <Badge key={p.name} kind={p.anti_rollback ? 'warn' : ''} title={p.anti_rollback ? 'Anti-rollback: once installed, older versions are refused' : undefined}>
                {p.name} · {p.slots}
                {p.anti_rollback ? ' · no rollback' : ''}
              </Badge>
            ))}
          </div>
        </>
      )}
      <div className="table-wrap" style={{ marginTop: 10 }}>
        <table className="data">
          <thead>
            <tr>
              <th>Part</th>
              <th>Version</th>
              <th>Built</th>
              <th>Size</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {d.entries.map((e) => (
              <tr key={e.part}>
                <td>
                  {names[e.part] ?? e.type ?? e.part} <span className="xs faint mono">{e.part}</span>
                </td>
                <td className="mono">{e.version}</td>
                <td className="mono" style={{ whiteSpace: 'nowrap' }}>
                  {e.built}
                </td>
                <td style={{ whiteSpace: 'nowrap' }}>{formatBytes(e.size)}</td>
                <td className="xs dim">{[e.type, e.mode, e.signed ? 'signed' : 'unsigned', e.plain ? 'plain' : 'encrypted'].filter(Boolean).join(' · ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function Compare({ pkg, others, names }: { pkg: FirmwarePackage; others: FirmwarePackage[]; names: Record<string, string> }) {
  const [other, setOther] = useState<string>('');
  const o = others.find((x) => x.file === other);
  const rows = useMemo(() => {
    if (!o) return [];
    const parts = [...new Set([...Object.keys(o.parts ?? {}), ...Object.keys(pkg.parts ?? {})])].sort();
    return parts.filter((p) => o.parts?.[p] !== pkg.parts?.[p]).map((p) => ({ part: p, from: o.parts?.[p] ?? null, to: pkg.parts?.[p] ?? null }));
  }, [o, pkg]);
  if (!others.length) return null;
  return (
    <details className="details-plain">
      <summary>Compare with another package</summary>
      <div className="stack" style={{ marginTop: 8 }}>
        <select className="select" value={other} onChange={(e) => setOther(e.target.value)} aria-label="Package to compare with">
          <option value="">Choose a package…</option>
          {others.map((x) => (
            <option key={x.file} value={x.file}>
              {x.version} ({x.file})
            </option>
          ))}
        </select>
        {o && !rows.length && <p className="sm dim">Every part is the same version in both.</p>}
        {rows.length > 0 && (
          <div className="table-wrap">
            <table className="data">
              <thead>
                <tr>
                  <th>Part</th>
                  <th>{o?.version}</th>
                  <th>{pkg.version}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.part}>
                    <td>
                      {names[r.part] ?? r.part} <span className="xs faint mono">{r.part}</span>
                    </td>
                    <td className="mono">{r.from ?? '—'}</td>
                    <td className="mono">{r.to ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </details>
  );
}

function Advanced() {
  const mod = useCommand(CMD.getModuleVersion);
  return (
    <details className="details-plain">
      <summary>Advanced: raw commands</summary>
      <div className="stack" style={{ marginTop: 10 }}>
        <button type="button" className="btn small" disabled={mod.busy || mod.noSchema} onClick={() => mod.run({}, { silent: true })}>
          <Icon name="refresh" size={16} /> common/get_module_version
        </button>
        {mod.last?.response && <JsonView value={mod.last.response} openDepth={1} />}
        <Callout kind="warn" icon="alert">
          ota/upgrade_control by hand. The steps above do this safely; a wrong command can leave a task stuck on Beni.
        </Callout>
        <QuickForm path={CMD.otaControl} label="OTA control" submitLabel="Send OTA control" />
      </div>
    </details>
  );
}

export default function FirmwarePage() {
  const [st, setSt] = useState<FirmwareStatus | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [pick, setPick] = useState<string | null>(null);
  const [confirmDel, setConfirmDel] = useState<string | null>(null);
  const visible = usePageVisible();
  const now = useNow(5000);

  const load = useCallback(async (refresh = false) => {
    try {
      const s = await api.firmware(refresh);
      setSt(s);
      setLoadErr(null);
    } catch (e) {
      setLoadErr((e as Error).message);
    }
  }, []);
  const job = st?.job ?? null;
  const active = !!job && ACTIVE.includes(job.phase);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    if (!visible) return;
    const id = setInterval(() => void load(), active || job?.phase === 'ready' ? 2000 : 10000);
    return () => clearInterval(id);
  }, [load, visible, active, job?.phase]);

  const packages = st?.packages ?? [];
  const chosen = pick ?? st?.selected ?? packages.find((p) => !p.error)?.file ?? null;
  const chosenPkg = packages.find((p) => p.file === chosen);
  const rows = chosen ? (st?.plans[chosen] ?? []) : [];
  const updates = rows.filter((r) => r.action === 'update' || r.action === 'reflash (older)');
  const ready = (st?.preflight ?? []).every((c) => c.ok);
  const jobOpen = !!job && !FINISHED.includes(job.phase);
  const last = st?.service.last;
  const names = useMemo(() => Object.fromEntries((st?.parts ?? []).map((p) => [p.part, p.name])), [st?.parts]);

  const run = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label);
    setErr(null);
    try {
      await fn();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
      void load();
    }
  };

  const summary = useMemo(() => {
    if (!chosenPkg || !rows.length) return null;
    if (!updates.length) return 'Every part already runs this package: installing it would change nothing.';
    return `Installing this updates ${updates.map((r) => r.name).join(', ')}. Everything else already matches and is skipped.`;
  }, [chosenPkg, rows.length, updates]);

  return (
    <div>
      <PageHead
        title="Firmware"
        sub="What each part of Beni runs, and updates through Beni’s own update service (no cloud)."
        actions={
          <button type="button" className="btn small" disabled={!!busy || active} onClick={() => void run('refresh', () => load(true))}>
            <Icon name="refresh" size={16} /> {busy === 'refresh' ? 'Asking Beni…' : 'Check versions'}
          </button>
        }
      />
      {loadErr && !st && (
        <Callout kind="warn" icon="alert">
          {loadErr}
        </Callout>
      )}
      <StatusLine tone="err">{err}</StatusLine>
      {st && (
        <div className="grid-2">
          <div className="stack">
            <Card title="Beni">
              <KV
                items={[
                  ['Firmware', st.device.firmware ?? '—'],
                  ['Board', st.device.hardware ?? '—'],
                  [
                    'Update service',
                    <span key="svc" className="row" style={{ gap: 6 }}>
                      <StatusDot kind={st.service.healthy ? 'ok' : 'error'} />
                      {st.service.healthy ? 'ready' : st.service.error ? 'unreachable' : 'unknown'}
                    </span>,
                  ],
                  ['Last install', last ? `${last.version ?? '?'} · ${last.state ?? '?'} · ${ago(last.completedAt, now)}` : '—'],
                  ['Versions read', st.versions_ts ? ago(st.versions_ts, now) : 'not yet'],
                ]}
              />
              {st.versions_error && <p className="xs dim">{st.versions_error}</p>}
            </Card>
            {job && <JobCard job={job} names={names} onChange={() => void load()} busy={busy} setBusy={setBusy} setErr={setErr} />}
            <Card title="Packages" sub="Kept on the gateway. Add the .zip Mondo’s update uses for your board.">
              {packages.length === 0 && <p className="sm dim">No packages yet.</p>}
              <ul className="fw-packages">
                {packages.map((p) => (
                  <li key={p.file} className={p.file === chosen ? 'picked' : ''}>
                    <button type="button" className="fw-pkg" onClick={() => setPick(p.file)} aria-pressed={p.file === chosen}>
                      <strong>{p.version ?? p.file}</strong>
                      <span className="xs dim">
                        {formatBytes(p.size)} · added {ago(p.added, now)}
                        {p.version === st.device.firmware?.split('.').map((x) => x.padStart(2, '0')).join('.') ? ' · installed' : ''}
                      </span>
                      <span className="xs faint mono">{p.error ? p.error : p.hashing ? 'checking sha256…' : p.sha256 ? `sha256 ${p.sha256.slice(0, 12)}…` : ''}</span>
                    </button>
                    <span className="row" style={{ gap: 6 }}>
                      {p.matches_board === false && <Badge kind="error">other board ({p.board})</Badge>}
                      {p.matches_board === true && <Badge kind="ok">{p.board}</Badge>}
                      <button
                        type="button"
                        className="btn small ghost"
                        aria-label={`Delete ${p.file}`}
                        disabled={!!busy || (jobOpen && job?.package === p.file)}
                        onClick={() => {
                          if (confirmDel !== p.file) {
                            setConfirmDel(p.file);
                            setTimeout(() => setConfirmDel(null), 4000);
                            return;
                          }
                          setConfirmDel(null);
                          void run('delete', () => api.firmwareDelete(p.file));
                        }}
                      >
                        {confirmDel === p.file ? 'Tap again to delete' : <Icon name="trash" size={14} />}
                      </button>
                    </span>
                  </li>
                ))}
              </ul>
              <AddPackage disabled={!!busy} onDone={(p) => (p && setPick(p.file), void load())} />
            </Card>
          </div>
          <div className="stack">
            {chosenPkg && !chosenPkg.error && (
              <Card title={`Install ${chosenPkg.version}`} sub={chosenPkg.file}>
                {summary && <p className="sm">{summary}</p>}
                <PlanTable rows={rows} />
                <ul className="fw-checks">
                  {st.preflight.map((c) => (
                    <li key={c.id} className={c.ok ? 'ok' : 'bad'}>
                      <Icon name={c.ok ? 'check' : 'x'} size={14} /> {c.text}
                    </li>
                  ))}
                </ul>
                <button
                  type="button"
                  className="btn primary"
                  disabled={!!busy || jobOpen || !ready || !chosenPkg.sha256 || chosenPkg.matches_board === false}
                  onClick={() => void run('stage', () => api.firmwareStage(chosenPkg.file))}
                >
                  <Icon name="update" size={16} /> {busy === 'stage' ? 'Starting…' : 'Send to Beni'}
                </button>
                <p className="xs dim">
                  Sends the package and lets Beni check it (a couple of minutes). Nothing is flashed until you confirm Install.
                  {!chosenPkg.sha256 ? ' Waiting for the gateway to finish checking the package.' : ''}
                </p>
                <PackageDetails pkg={chosenPkg} names={names} />
                <Compare pkg={chosenPkg} others={packages.filter((x) => x.file !== chosenPkg.file && !x.error)} names={names} />
              </Card>
            )}
            <Card title="Parts" sub="What each part reports now">
              <div className="table-wrap">
                <table className="data">
                  <tbody>
                    {st.parts
                      .filter((p) => p.running)
                      .map((p) => (
                        <tr key={p.part}>
                          <td>
                            {p.name} <span className="xs faint mono">{p.part}</span>
                          </td>
                          <td className="mono">{p.running}</td>
                          <td className="xs dim">
                            {[p.hardware && `hw ${p.hardware}`, p.loader && `loader ${p.loader}`, p.mass_product === false ? 'dev build' : null].filter(Boolean).join(' · ')}
                          </td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
              <p className="xs dim">Parts that aren’t fitted (or paired) don’t answer and aren’t listed.</p>
            </Card>
            {(st.history?.length ?? 0) > 0 && (
              <Card title="Installed from here" sub="Updates this gateway has done">
                <ul className="fw-log">
                  {st.history!.map((h, i) => (
                    <li key={i}>
                      <strong>{h.version}</strong> <Badge kind={h.result === 'SUCCEEDED' ? 'ok' : 'error'}>{h.result}</Badge> <span className="xs dim">{ago(h.ts, now)}</span>
                      <div className="xs dim">
                        {Object.keys(h.changed).length
                          ? Object.entries(h.changed)
                              .map(([p, [a, b]]) => `${names[p] ?? p} ${a ?? '?'} → ${b}`)
                              .join(' · ')
                          : 'nothing needed changing'}
                      </div>
                    </li>
                  ))}
                </ul>
              </Card>
            )}
            <Advanced />
          </div>
        </div>
      )}
    </div>
  );
}
