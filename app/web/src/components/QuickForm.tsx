// A compact form for one command, generated from its schema fields (scalars only; nested messages
// and repeated fields are left to the Lab console). Used wherever the app exposes a command whose
// field meanings are still raw numbers.
import { useEffect, useId, useState } from 'react';
import type { Field } from '../api/types';
import { textToHex } from '../lib/hex';
import { isBoolType, isBytesType, isFloatType, isIntType, isMessageType, isStringType, lengthTarget } from '../lib/schema';
import { CommandButton, ConsoleLink, Outcome, SchemaNote, useCommand } from './Command';
import type { RunOutcome } from '../store';

type Values = Record<string, string | boolean>;

function initial(fields: Field[], defaults: Record<string, unknown> = {}): Values {
  const v: Values = {};
  for (const f of fields) {
    const d = defaults[f.name];
    if (isBoolType(f.type)) v[f.name] = d === undefined ? false : !!d;
    else v[f.name] = d === undefined ? '' : String(d);
  }
  return v;
}

export function buildData(fields: Field[], values: Values, bytesAsText: boolean): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of fields) {
    if (f.repeated || isMessageType(f)) continue;
    const raw = values[f.name];
    if (isBoolType(f.type)) {
      if (raw) out[f.name] = true;
      continue;
    }
    if (raw === '' || raw === undefined) continue;
    const s = String(raw);
    if (isIntType(f.type) || isFloatType(f.type)) {
      const n = Number(s);
      if (Number.isFinite(n)) out[f.name] = n;
    } else if (isBytesType(f.type)) out[f.name] = bytesAsText ? textToHex(s) : s.replace(/\s+/g, '');
    else out[f.name] = s;
  }
  // nanopb-style explicit lengths: fill `xLen` from `x` when left empty.
  for (const f of fields) {
    const target = lengthTarget(f, fields);
    if (target && out[f.name] === undefined && typeof out[target.name] === 'string') {
      out[f.name] = isBytesType(target.type) ? (out[target.name] as string).length / 2 : new TextEncoder().encode(out[target.name] as string).length;
    }
  }
  return out;
}

export function QuickForm({ path, label, defaults, hide = [], submitLabel = 'Send', onResult }: { path: string; label?: string; defaults?: Record<string, unknown>; hide?: string[]; submitLabel?: string; onResult?: (r: RunOutcome) => void }) {
  const c = useCommand(path);
  const id = useId();
  const fields = c.fields.filter((f) => !hide.includes(f.name));
  const [values, setValues] = useState<Values>(() => initial(fields, defaults));
  const [bytesAsText, setBytesAsText] = useState(true);
  const [last, setLast] = useState<RunOutcome>();
  const fieldKey = fields.map((f) => f.name).join(',');
  useEffect(() => {
    setValues((v) => ({ ...initial(fields, defaults), ...v }));
    // when the schema arrives
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fieldKey]);
  const scalar = fields.filter((f) => !f.repeated && !isMessageType(f));
  const skipped = fields.length - scalar.length;
  const hasBytes = scalar.some((f) => isBytesType(f.type));
  if (c.noSchema || c.missing) return <SchemaNote path={path} />;
  return (
    <form
      className="quick-form"
      onSubmit={(e) => {
        e.preventDefault();
      }}
    >
      <div className="quick-grid">
        {scalar.map((f) => {
          const fid = `${id}-${f.name}`;
          if (isBoolType(f.type)) {
            return (
              <label key={f.name} className="row small" style={{ gap: 8, minHeight: 44 }}>
                <input type="checkbox" checked={!!values[f.name]} onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.checked }))} style={{ width: 20, height: 20, accentColor: 'var(--accent)' }} />
                {f.name}
              </label>
            );
          }
          return (
            <div key={f.name} className="field">
              <label htmlFor={fid}>
                {f.name} <span className="faint xs mono">{f.type}</span>
              </label>
              <input
                id={fid}
                className="input mono"
                inputMode={isIntType(f.type) ? 'numeric' : isFloatType(f.type) ? 'decimal' : undefined}
                placeholder={lengthTarget(f, scalar) ? 'auto' : isBytesType(f.type) ? (bytesAsText ? 'text' : 'hex') : isStringType(f.type) ? 'text' : '0'}
                value={String(values[f.name] ?? '')}
                onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))}
              />
            </div>
          );
        })}
      </div>
      {hasBytes && (
        <label className="row xs dim" style={{ gap: 6 }}>
          <input type="checkbox" checked={bytesAsText} onChange={(e) => setBytesAsText(e.target.checked)} /> bytes fields are text (UTF-8 → hex)
        </label>
      )}
      {skipped > 0 && <p className="xs faint">{skipped} nested/repeated field(s) only in the console.</p>}
      <div className="row wrap">
        <CommandButton path={path} label={label ?? path} data={() => buildData(scalar, values, bytesAsText)} className="btn primary small" needsFields={false} onResult={(r) => {
            setLast(r);
            onResult?.(r);
          }}>
          {submitLabel}
        </CommandButton>
        <ConsoleLink path={path} data={buildData(scalar, values, bytesAsText)} />
      </div>
      <Outcome r={last} />
    </form>
  );
}
