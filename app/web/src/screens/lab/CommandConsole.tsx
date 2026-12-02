import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router';
import type { CommandInfo } from '../../api/types';
import { HexView } from '../../components/HexView';
import { Icon } from '../../components/Icon';
import { JsonView } from '../../components/JsonView';
import { Badge, Card, ChipGroup, DangerBadge, Empty, KV, Spinner } from '../../components/ui';
import { cleanHex, isHex } from '../../lib/hex';
import { commandFields } from '../../lib/schema';
import { formatTime } from '../../lib/format';
import { clearConsoleHistory, recordConsole, refreshCatalog, runCommand, useApp, type ConsoleEntry, type RunOutcome } from '../../store';
import { autoLengths, FieldsEditor } from './SchemaForm';

type Mode = 'form' | 'json' | 'hex';

function Picker({ commands, selected, onSelect }: { commands: CommandInfo[]; selected?: string; onSelect: (p: string) => void }) {
  const [q, setQ] = useState('');
  const groups = useMemo(() => {
    const t = q.trim().toLowerCase();
    const m = new Map<string, CommandInfo[]>();
    for (const c of commands) {
      if (t && !c.path.toLowerCase().includes(t) && !(c.req_message ?? '').toLowerCase().includes(t)) continue;
      const g = c.path.split('/')[0];
      if (!m.has(g)) m.set(g, []);
      m.get(g)!.push(c);
    }
    return [...m.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [commands, q]);
  return (
    <div className="picker card flush">
      <div style={{ padding: 12, borderBottom: '1px solid var(--border)' }}>
        <label htmlFor="cmd-search" className="sr-only">
          Search commands
        </label>
        <input id="cmd-search" className="input" placeholder={`Search ${commands.length} commands…`} value={q} onChange={(e) => setQ(e.target.value)} autoCapitalize="off" spellCheck={false} />
      </div>
      <div className="picker-list" role="listbox" aria-label="Commands">
        {groups.map(([g, cmds]) => (
          <div key={g} role="group" aria-label={g}>
            <div className="picker-group">{g}</div>
            {cmds.map((c) => (
              <button key={c.path} type="button" role="option" aria-selected={c.path === selected} className={`picker-item ${c.path === selected ? 'on' : ''}`} onClick={() => onSelect(c.path)}>
                <span className="grow ellipsis mono small">{c.path.slice(g.length + 1)}</span>
                {c.schema === false && <Badge title="No schema: raw hex or tag-number JSON">raw</Badge>}
                <DangerBadge danger={c.danger} />
              </button>
            ))}
          </div>
        ))}
        {groups.length === 0 && <p className="small dim" style={{ padding: 16 }}>No match.</p>}
      </div>
    </div>
  );
}

function ResultView({ r }: { r: RunOutcome | ConsoleEntry['result'] }) {
  return (
    <div className="stack-sm">
      <div className="row wrap">
        <Badge kind={r.ok ? 'ok' : 'error'}>{r.ok ? 'ok' : 'error'}</Badge>
        {r.seq >= 0 && <span className="small mono">seq {r.seq}</span>}
        {r.latency_ms !== undefined && <span className="small">gateway {Math.round(r.latency_ms)} ms</span>}
        <span className="small dim">round trip {r.client_ms} ms</span>
        {r.http_status !== undefined && <span className="small dim">HTTP {r.http_status}</span>}
      </div>
      {r.error && <p className="small" style={{ color: 'var(--danger)' }}>{r.error}</p>}
      {r.response && (
        <>
          <div className="small dim" style={{ fontWeight: 600 }}>
            Decoded response
          </div>
          <JsonView value={r.response} openDepth={2} />
        </>
      )}
      {r.response_raw_hex !== undefined && (
        <details className="details-plain" open={!r.response}>
          <summary>Raw response ({cleanHex(r.response_raw_hex).length / 2} B)</summary>
          <HexView hex={r.response_raw_hex} />
        </details>
      )}
    </div>
  );
}

export default function CommandConsole() {
  const commands = useApp((s) => s.commands);
  const commandsError = useApp((s) => s.commandsError);
  const schema = useApp((s) => s.schema);
  const history = useApp((s) => s.consoleHistory);
  const [params, setParams] = useSearchParams();
  const path = params.get('path') ?? undefined;
  const info = commands?.find((c) => c.path === path);
  const fields = useMemo(() => commandFields(info, schema), [info, schema]);

  const [mode, setMode] = useState<Mode>('form');
  const [data, setData] = useState<Record<string, unknown>>({});
  const [jsonText, setJsonText] = useState('{}');
  const [jsonErr, setJsonErr] = useState<string>();
  const [hex, setHex] = useState('');
  const [timeout, setTimeoutMs] = useState('');
  const [via, setVia] = useState<'rest' | 'ws'>('rest');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<RunOutcome>();
  const [pending, setPending] = useState<ConsoleEntry>();

  const apply = (h: ConsoleEntry) => {
    if (h.call.raw_hex) {
      setMode('hex');
      setHex(h.call.raw_hex);
    } else {
      setData(h.call.data ?? {});
      setJsonText(JSON.stringify(h.call.data ?? {}, null, 2));
      setJsonErr(undefined);
      setMode('json');
    }
    if (h.call.timeout_ms) setTimeoutMs(String(h.call.timeout_ms));
    setVia(h.via);
    setResult({ ...h.result, call: h.call });
  };

  // Load the command (and any prefilled data from ?data=) when the selection changes.
  const prefill = params.get('data');
  useEffect(() => {
    if (pending && pending.path === path) {
      apply(pending);
      setPending(undefined);
      return;
    }
    let initial: Record<string, unknown> = {};
    if (prefill) {
      try {
        initial = JSON.parse(prefill);
      } catch {
        /* ignore */
      }
    }
    setData(initial);
    setJsonText(JSON.stringify(initial, null, 2));
    setJsonErr(undefined);
    setHex('');
    setResult(undefined);
    setTimeoutMs('');
    const noSchema = info && (info.schema === false || commandFields(info, schema).length === 0);
    setMode(noSchema && !prefill ? (info?.schema === false ? 'hex' : 'json') : 'form');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, info?.path]);

  const select = (p: string) => setParams({ path: p });

  const switchMode = (m: Mode) => {
    if (m === 'json') setJsonText(JSON.stringify(data, null, 2));
    if (mode === 'json' && m === 'form' && !jsonErr) {
      try {
        setData(JSON.parse(jsonText));
      } catch {
        /* keep form data */
      }
    }
    setMode(m);
  };

  const send = async () => {
    if (!path) return;
    let body: Record<string, unknown> | undefined;
    let raw: string | undefined;
    if (mode === 'hex') {
      if (!isHex(hex)) return;
      raw = cleanHex(hex);
    } else if (mode === 'json') {
      try {
        body = JSON.parse(jsonText || '{}');
        setJsonErr(undefined);
      } catch (e) {
        setJsonErr((e as Error).message);
        return;
      }
    } else body = autoLengths(fields, data, schema);
    setBusy(true);
    const r = await runCommand(path, body, { raw_hex: raw, timeout_ms: Number(timeout) || undefined, via, silent: true });
    setBusy(false);
    if (r.cancelled) return;
    setResult(r);
    recordConsole({ ts: Date.now(), path, call: r.call, via, result: { ...r } });
  };

  const load = (h: ConsoleEntry) => {
    if (h.path === path) apply(h);
    else {
      setPending(h);
      setParams({ path: h.path });
    }
  };

  if (!commands) {
    return commandsError ? (
      <Empty icon="alert" title="Command catalogue unavailable">
        {commandsError}{' '}
        <button type="button" className="btn small" onClick={() => void refreshCatalog(true)}>
          Retry
        </button>
      </Empty>
    ) : (
      <Empty icon="terminal" title="Loading commands…" />
    );
  }

  const hexOk = mode !== 'hex' || (hex.length > 0 && isHex(hex));
  return (
    <div className="console">
      <Picker commands={commands} selected={path} onSelect={select} />
      <div className="stack console-main">
        {!info ? (
          <Card>
            <Empty icon="terminal" title="Pick a command">
              {commands.length} commands from the gateway catalogue. Forms are generated from the protobuf registry; commands without a schema take raw hex or tag-number JSON.
            </Empty>
          </Card>
        ) : (
          <>
            <Card
              title={<span className="mono">{info.path}</span>}
              sub={
                <span className="mono xs">
                  {info.req_topic} → {info.rsp_topic ?? 'one-way'}
                </span>
              }
              actions={<DangerBadge danger={info.danger} />}
            >
              <KV
                items={[
                  ['Request', <code key="q">{info.req_message ?? '—'}</code>],
                  ['Response', <code key="r">{info.rsp_message ?? '—'}</code>],
                  ['Timeout', info.timeout_ms ? `${info.timeout_ms} ms` : '—'],
                  ['Schema', info.schema === false ? 'none (raw / tag numbers)' : `${fields.length} field(s)`],
                  ...(info.notes ? ([['Notes', info.notes]] as [string, string][]) : []),
                ]}
              />
              {info.rsp_fields && info.rsp_fields.length > 0 && (
                <details className="details-plain">
                  <summary>Response fields</summary>
                  <p className="xs mono dim">{info.rsp_fields.map((f) => `${f.tag}:${f.name} (${f.type}${f.repeated ? '[]' : ''})`).join(' · ')}</p>
                </details>
              )}
            </Card>

            <Card
              title="Request"
              actions={
                <ChipGroup
                  label="Input mode"
                  value={mode}
                  onChange={switchMode}
                  options={[
                    { value: 'form', label: 'Form', disabled: fields.length === 0 },
                    { value: 'json', label: 'JSON' },
                    { value: 'hex', label: 'Raw hex' },
                  ]}
                />
              }
            >
              {mode === 'form' &&
                (fields.length === 0 ? (
                  <p className="small dim">This request has no fields. Send it as is.</p>
                ) : (
                  <FieldsEditor fields={fields} value={data} onChange={setData} schema={schema} />
                ))}
              {mode === 'json' && (
                <div className="field">
                  <label htmlFor="cmd-json">data (field name → value; bytes as hex; tag numbers allowed when there is no schema)</label>
                  <textarea
                    id="cmd-json"
                    className="textarea"
                    style={{ minHeight: 160 }}
                    value={jsonText}
                    aria-invalid={!!jsonErr}
                    spellCheck={false}
                    onChange={(e) => {
                      setJsonText(e.target.value);
                      try {
                        JSON.parse(e.target.value || '{}');
                        setJsonErr(undefined);
                      } catch (err) {
                        setJsonErr((err as Error).message);
                      }
                    }}
                  />
                  {jsonErr && <div className="hint" style={{ color: 'var(--danger)' }}>{jsonErr}</div>}
                </div>
              )}
              {mode === 'hex' && (
                <div className="field">
                  <label htmlFor="cmd-hex">raw_hex — protobuf bytes sent as the request `data` body</label>
                  <textarea id="cmd-hex" className="textarea" style={{ minHeight: 100 }} value={hex} onChange={(e) => setHex(e.target.value)} aria-invalid={hex.length > 0 && !isHex(hex)} spellCheck={false} placeholder="08 01 12 04 …" />
                  <div className="hint">{hex && isHex(hex) ? `${cleanHex(hex).length / 2} bytes` : 'Spaces, colons and 0x are ignored.'}</div>
                </div>
              )}
              {mode === 'form' && Object.keys(data).length > 0 && (
                <details className="details-plain">
                  <summary>Preview data</summary>
                  <JsonView value={autoLengths(fields, data, schema)} copy />
                </details>
              )}
              <div className="row wrap console-send">
                <label className="row small" style={{ gap: 6 }}>
                  timeout
                  <input className="input mono" style={{ width: 96, minHeight: 36, padding: '4px 8px' }} inputMode="numeric" placeholder={String(info.timeout_ms ?? 5000)} value={timeout} onChange={(e) => setTimeoutMs(e.target.value.replace(/\D/g, ''))} aria-label="Timeout in ms" />
                  ms
                </label>
                <ChipGroup
                  label="Send via"
                  value={via}
                  onChange={setVia}
                  options={[
                    { value: 'rest', label: 'REST' },
                    { value: 'ws', label: 'WebSocket' },
                  ]}
                />
                <span className="grow" />
                <button type="button" className={`btn ${info.danger === 'destructive' ? 'danger solid' : 'primary'}`} onClick={send} disabled={busy || !hexOk || (mode === 'json' && !!jsonErr)}>
                  {busy ? <Spinner size={16} /> : <Icon name="send" size={16} />} Send{info.danger === 'destructive' ? '…' : ''}
                </button>
              </div>
            </Card>

            {result && (
              <Card title="Result" sub={`${formatTime(Date.now(), false)}`}>
                <ResultView r={result} />
                <details className="details-plain">
                  <summary>Request sent</summary>
                  <JsonView value={result.call} />
                </details>
              </Card>
            )}
          </>
        )}

        <Card
          title="History"
          sub="Stored on this device"
          actions={
            history.length > 0 && (
              <button type="button" className="btn small ghost" onClick={clearConsoleHistory}>
                Clear
              </button>
            )
          }
        >
          {history.length === 0 ? (
            <p className="small dim">Commands you send appear here.</p>
          ) : (
            <ul className="list">
              {history.slice(0, 25).map((h) => (
                <li key={h.id}>
                  <button type="button" className="list-item" style={{ minHeight: 48, padding: '6px 4px' }} onClick={() => load(h)}>
                    <Badge kind={h.result.ok ? 'ok' : 'error'}>{h.result.ok ? 'ok' : 'err'}</Badge>
                    <span className="grow">
                      <div className="mono small ellipsis">{h.path}</div>
                      <div className="xs dim ellipsis">
                        {formatTime(h.ts, false)} · {h.via} · {h.result.latency_ms !== undefined ? `${Math.round(h.result.latency_ms)} ms` : `${h.result.client_ms} ms`} · {h.call.raw_hex ? `hex ${h.call.raw_hex.length / 2} B` : JSON.stringify(h.call.data ?? {}).slice(0, 60)}
                      </div>
                    </span>
                    <Icon name="chevronRight" size={16} />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
