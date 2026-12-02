// Parameter editor for Beni's id-addressed parameters:
//   parameter/query {modeType, paramId} → {paramValue: float}   parameter/update {modeType, paramId, paramValue}
//   tracking/param_query {paramId} → {paramValue}                  tracking/param_update {paramId, paramValue}
// Rows (ids + optional names) are kept per device in localStorage; "Scan" probes a range of ids.
import { useEffect, useState } from 'react';
import { findNumber } from '../lib/derive';
import { fieldNamed } from '../lib/schema';
import { loadPref, savePref } from '../lib/prefs';
import { runCommand, toast } from '../store';
import { ConsoleLink, useCommand } from './Command';
import { Icon } from './Icon';
import { Spinner } from './ui';

interface Row {
  keys: Record<string, number>;
  name?: string;
  value?: number;
  draft?: string;
  status?: 'ok' | 'error' | 'busy';
  error?: string;
}

const keyOf = (r: Row) => Object.values(r.keys).join(':');

export function ParamTable({ queryPath, updatePath, keyFields, storageKey, defaultIds = [0, 1, 2, 3, 4, 5, 6, 7] }: { queryPath: string; updatePath: string; keyFields: string[]; storageKey: string; defaultIds?: number[] }) {
  const q = useCommand(queryPath);
  const u = useCommand(updatePath);
  const qName = (k: string) => fieldNamed(q.fields, k);
  const uName = (k: string) => fieldNamed(u.fields, k);
  const [rows, setRows] = useState<Row[]>(() =>
    loadPref<Row[]>(storageKey, defaultIds.map((id) => ({ keys: Object.fromEntries(keyFields.map((k, i) => [k, i === keyFields.length - 1 ? id : 0])) }))).map((r) => ({ keys: r.keys, name: r.name })),
  );
  const [newKeys, setNewKeys] = useState<Record<string, string>>(() => Object.fromEntries(keyFields.map((k) => [k, '0'])));
  const [scanning, setScanning] = useState(false);
  const [scanTo, setScanTo] = useState(31);

  useEffect(() => {
    savePref(storageKey, rows.map((r) => ({ keys: r.keys, name: r.name })));
  }, [rows, storageKey]);

  const patch = (k: string, p: Partial<Row>) => setRows((rs) => rs.map((r) => (keyOf(r) === k ? { ...r, ...p } : r)));

  const queryOne = async (r: Row): Promise<boolean> => {
    const k = keyOf(r);
    patch(k, { status: 'busy', error: undefined });
    const data = Object.fromEntries(Object.entries(r.keys).map(([kk, v]) => [qName(kk), v]));
    const res = await runCommand(queryPath, data, { silent: true });
    const ret = findNumber(res.response, [/^ret_?code$/i, /^return_?code$/i]);
    const value = findNumber(res.response, [/^param_?value$/i, /^value$/i]);
    const ok = res.ok && (ret === undefined || ret === 0);
    patch(k, { status: ok ? 'ok' : 'error', value: ok ? value : undefined, draft: ok && value !== undefined ? String(+value.toFixed(6)) : undefined, error: ok ? undefined : (res.error ?? `retCode ${ret}`) });
    return ok && value !== undefined;
  };

  const updateOne = async (r: Row) => {
    const v = Number(r.draft);
    if (!Number.isFinite(v)) {
      toast('error', 'Not a number');
      return;
    }
    const k = keyOf(r);
    patch(k, { status: 'busy' });
    const data: Record<string, unknown> = Object.fromEntries(Object.entries(r.keys).map(([kk, val]) => [uName(kk), val]));
    data[uName('paramValue')] = v;
    const res = await runCommand(updatePath, data, { label: `Set ${r.name ?? k} = ${v}` });
    const ret = findNumber(res.response, [/^ret_?code$/i]);
    if (res.ok && (ret === undefined || ret === 0)) await queryOne({ ...r });
    else patch(k, { status: 'error', error: res.error ?? `retCode ${ret}` });
  };

  const queryAll = async () => {
    for (const r of rows) await queryOne(r);
  };

  const scan = async () => {
    setScanning(true);
    const base = Object.fromEntries(keyFields.slice(0, -1).map((k) => [k, Number(newKeys[k]) || 0]));
    const idField = keyFields[keyFields.length - 1];
    let found = 0;
    for (let id = 0; id <= scanTo; id++) {
      const row: Row = { keys: { ...base, [idField]: id } };
      const k = keyOf(row);
      const data = Object.fromEntries(Object.entries(row.keys).map(([kk, v]) => [qName(kk), v]));
      const res = await runCommand(queryPath, data, { silent: true });
      const ret = findNumber(res.response, [/^ret_?code$/i, /^return_?code$/i]);
      const value = findNumber(res.response, [/^param_?value$/i, /^value$/i]);
      if (res.ok && (ret === undefined || ret === 0) && value !== undefined) {
        found++;
        setRows((rs) => (rs.some((x) => keyOf(x) === k) ? rs.map((x) => (keyOf(x) === k ? { ...x, value, draft: String(+value.toFixed(6)), status: 'ok' } : x)) : [...rs, { ...row, value, draft: String(+value.toFixed(6)), status: 'ok' }]));
      }
    }
    setScanning(false);
    toast('info', `Scan done: ${found} parameter(s) answered`);
  };

  const add = () => {
    const keys = Object.fromEntries(keyFields.map((k) => [k, Number(newKeys[k]) || 0]));
    const row: Row = { keys };
    if (rows.some((r) => keyOf(r) === keyOf(row))) return;
    setRows((rs) => [...rs, row]);
    void queryOne(row);
  };

  const disabled = q.missing || q.noSchema;
  return (
    <div className="stack-sm">
      <div className="row wrap">
        <button type="button" className="btn small" onClick={queryAll} disabled={disabled || scanning}>
          <Icon name="refresh" size={16} /> Query all
        </button>
        <span className="row" style={{ gap: 6 }}>
          <button type="button" className="btn small ghost" onClick={scan} disabled={disabled || scanning}>
            {scanning ? <Spinner size={16} /> : <Icon name="search" size={16} />} Scan ids 0–
          </button>
          <input className="input mono" style={{ width: 72, minHeight: 36, padding: '4px 8px' }} type="number" min={1} max={255} value={scanTo} onChange={(e) => setScanTo(Math.max(1, Math.min(255, Number(e.target.value) || 1)))} aria-label="Scan up to id" />
        </span>
        <ConsoleLink path={queryPath} />
      </div>
      <div className="table-wrap">
        <table className="data">
          <thead>
            <tr>
              {keyFields.map((k) => (
                <th key={k} scope="col">
                  {k}
                </th>
              ))}
              <th scope="col">Name</th>
              <th scope="col">Value</th>
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const k = keyOf(r);
              return (
                <tr key={k}>
                  {keyFields.map((f) => (
                    <td key={f} className="mono">
                      {r.keys[f]}
                    </td>
                  ))}
                  <td>
                    <input className="input" style={{ minHeight: 36, padding: '4px 8px', minWidth: 90 }} value={r.name ?? ''} placeholder="label" aria-label={`Name for ${k}`} onChange={(e) => patch(k, { name: e.target.value || undefined })} />
                  </td>
                  <td>
                    <input
                      className="input mono"
                      style={{ minHeight: 36, padding: '4px 8px', width: 110 }}
                      inputMode="decimal"
                      value={r.draft ?? ''}
                      placeholder={r.status === 'error' ? 'error' : '—'}
                      aria-label={`Value for ${k}`}
                      aria-invalid={r.status === 'error'}
                      title={r.error}
                      onChange={(e) => patch(k, { draft: e.target.value })}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') void updateOne(r);
                      }}
                    />
                  </td>
                  <td className="nowrap">
                    {r.status === 'busy' ? (
                      <Spinner size={16} />
                    ) : (
                      <>
                        <button type="button" className="icon-btn" aria-label={`Read ${k}`} title="Read" onClick={() => void queryOne(r)} disabled={disabled}>
                          <Icon name="refresh" size={18} />
                        </button>
                        <button
                          type="button"
                          className="icon-btn"
                          aria-label={`Write ${k}`}
                          title={r.value !== undefined && Number(r.draft) === r.value ? 'Unchanged' : 'Write'}
                          onClick={() => void updateOne(r)}
                          disabled={u.missing || u.noSchema || r.draft === undefined || Number(r.draft) === r.value}
                        >
                          <Icon name="send" size={18} />
                        </button>
                        <button type="button" className="icon-btn" aria-label={`Remove ${k}`} title="Remove row" onClick={() => setRows((rs) => rs.filter((x) => keyOf(x) !== k))}>
                          <Icon name="x" size={18} />
                        </button>
                      </>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="row wrap">
        {keyFields.map((k) => (
          <label key={k} className="row small" style={{ gap: 6 }}>
            {k}
            <input className="input mono" style={{ width: 80, minHeight: 36, padding: '4px 8px' }} type="number" min={0} value={newKeys[k]} onChange={(e) => setNewKeys((n) => ({ ...n, [k]: e.target.value }))} />
          </label>
        ))}
        <button type="button" className="btn small" onClick={add}>
          <Icon name="plus" size={16} /> Add row
        </button>
      </div>
    </div>
  );
}
