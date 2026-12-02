// Recursive form generated from protobuf field definitions (registry). Values are kept as the
// request `data` object the gateway expects: numbers, booleans, hex strings for bytes, nested
// objects for messages and arrays for repeated fields.
import { useId, useState } from 'react';
import type { Field, Schema } from '../../api/types';
import { Icon } from '../../components/Icon';
import { hexToText, isHex, textToHex } from '../../lib/hex';
import { enumEntries, isBoolType, isBytesType, isEnumField, isFloatType, isIntType, isMessageType, lengthTarget, messageFields } from '../../lib/schema';

type Obj = Record<string, unknown>;
const MAX_DEPTH = 4;

function parseNumber(s: string, type: string): unknown {
  if (s.trim() === '') return undefined;
  if (/^0x[0-9a-f]+$/i.test(s.trim()) && isIntType(type)) {
    const n = parseInt(s.trim(), 16);
    return Number.isSafeInteger(n) ? n : s.trim();
  }
  const n = Number(s);
  if (!Number.isFinite(n)) return s; // keep invalid text so the user can fix it
  if (isIntType(type) && !Number.isSafeInteger(n)) return s.trim(); // big uint64: send as string
  return n;
}

function ScalarInput({ f, v, onChange, all }: { f: Field; v: unknown; onChange: (v: unknown) => void; all: Field[] }) {
  const id = useId();
  const [textMode, setTextMode] = useState(() => isBytesType(f.type) && (v === undefined || (typeof v === 'string' && hexToText(v) !== undefined && v.length > 0)));
  const lenOf = lengthTarget(f, all);
  if (isBoolType(f.type)) {
    return (
      <label className="row small" style={{ gap: 8, minHeight: 44 }}>
        <input type="checkbox" checked={!!v} onChange={(e) => onChange(e.target.checked ? true : undefined)} style={{ width: 20, height: 20, accentColor: 'var(--accent)' }} />
        <span>
          {f.name} <span className="faint xs mono">#{f.tag} bool</span>
        </span>
      </label>
    );
  }
  if (isEnumField(f)) {
    return null; // handled by EnumInput
  }
  const invalid = (isIntType(f.type) || isFloatType(f.type)) && typeof v === 'string' && !/^\d+$/.test(v);
  const bytesInvalid = isBytesType(f.type) && !textMode && typeof v === 'string' && v.length > 0 && !isHex(v);
  const display = isBytesType(f.type) ? (textMode ? (typeof v === 'string' ? (hexToText(v) ?? '') : '') : typeof v === 'string' ? v : '') : v === undefined ? '' : String(v);
  return (
    <div className="field">
      <label htmlFor={id}>
        {f.name} <span className="faint xs mono">#{f.tag} {f.type}</span>
        {f.max_len ? <span className="faint xs">max {f.max_len} B</span> : null}
        {isBytesType(f.type) && (
          <button type="button" className="btn small ghost" style={{ minHeight: 28, padding: '0 8px' }} onClick={() => setTextMode(!textMode)}>
            {textMode ? 'text → hex' : 'hex'}
          </button>
        )}
      </label>
      <input
        id={id}
        className="input mono"
        inputMode={isIntType(f.type) ? 'numeric' : isFloatType(f.type) ? 'decimal' : undefined}
        placeholder={lenOf ? `auto (= length of ${lenOf.name})` : isBytesType(f.type) ? (textMode ? 'UTF-8 text' : 'hex bytes') : '0'}
        value={display}
        aria-invalid={invalid || bytesInvalid}
        autoCapitalize="off"
        spellCheck={false}
        onChange={(e) => {
          const s = e.target.value;
          if (isBytesType(f.type)) onChange(s === '' ? undefined : textMode ? textToHex(s) : s.replace(/\s+/g, '').toLowerCase());
          else if (isIntType(f.type) || isFloatType(f.type)) onChange(parseNumber(s, f.type));
          else onChange(s === '' ? undefined : s);
        }}
      />
      {isBytesType(f.type) && typeof v === 'string' && v.length > 0 && (
        <div className="hint mono">
          {v.length / 2} B{textMode ? ` · ${v.slice(0, 48)}${v.length > 48 ? '…' : ''}` : ''}
        </div>
      )}
    </div>
  );
}

function EnumInput({ f, v, onChange, schema }: { f: Field; v: unknown; onChange: (v: unknown) => void; schema?: Schema }) {
  const id = useId();
  const entries = enumEntries(schema, f.enum ?? undefined);
  if (entries.length === 0) {
    return <ScalarInput f={{ ...f, type: 'uint32', enum: null }} v={v} onChange={onChange} all={[f]} />;
  }
  return (
    <div className="field">
      <label htmlFor={id}>
        {f.name} <span className="faint xs mono">#{f.tag} {f.enum}</span>
      </label>
      <select id={id} className="select" value={v === undefined ? '' : String(v)} onChange={(e) => onChange(e.target.value === '' ? undefined : Number(e.target.value))}>
        <option value="">(unset)</option>
        {entries.map(([name, n]) => (
          <option key={name} value={n}>
            {name} ({n})
          </option>
        ))}
      </select>
    </div>
  );
}

function MessageInput({ f, v, onChange, schema, depth }: { f: Field; v: unknown; onChange: (v: unknown) => void; schema?: Schema; depth: number }) {
  const sub = messageFields(schema, f.message ?? undefined);
  const [jsonText, setJsonText] = useState(() => (v === undefined ? '' : JSON.stringify(v, null, 2)));
  const [bad, setBad] = useState(false);
  if (!sub || depth >= MAX_DEPTH) {
    return (
      <div className="field">
        <label>
          {f.name} <span className="faint xs mono">#{f.tag} {f.message ?? 'message'} (JSON)</span>
        </label>
        <textarea
          className="textarea"
          style={{ minHeight: 80 }}
          value={jsonText}
          aria-invalid={bad}
          spellCheck={false}
          onChange={(e) => {
            setJsonText(e.target.value);
            if (e.target.value.trim() === '') {
              setBad(false);
              onChange(undefined);
              return;
            }
            try {
              onChange(JSON.parse(e.target.value));
              setBad(false);
            } catch {
              setBad(true);
            }
          }}
        />
      </div>
    );
  }
  const obj = (v && typeof v === 'object' && !Array.isArray(v) ? v : {}) as Obj;
  return (
    <fieldset className="msg-fieldset">
      <legend>
        {f.name} <span className="faint xs mono">#{f.tag} {f.message}</span>
      </legend>
      <FieldsEditor fields={sub} value={obj} onChange={(o) => onChange(Object.keys(o).length ? o : undefined)} schema={schema} depth={depth + 1} />
    </fieldset>
  );
}

function SingleInput({ f, v, onChange, schema, depth, all }: { f: Field; v: unknown; onChange: (v: unknown) => void; schema?: Schema; depth: number; all: Field[] }) {
  if (isMessageType(f)) return <MessageInput f={f} v={v} onChange={onChange} schema={schema} depth={depth} />;
  if (isEnumField(f)) return <EnumInput f={f} v={v} onChange={onChange} schema={schema} />;
  return <ScalarInput f={f} v={v} onChange={onChange} all={all} />;
}

function RepeatedInput({ f, v, onChange, schema, depth, all }: { f: Field; v: unknown; onChange: (v: unknown) => void; schema?: Schema; depth: number; all: Field[] }) {
  const arr = Array.isArray(v) ? v : [];
  const single = { ...f, repeated: false };
  return (
    <fieldset className="msg-fieldset">
      <legend>
        {f.name} <span className="faint xs mono">#{f.tag} repeated {f.message ?? f.type}</span>
      </legend>
      {arr.map((item, i) => (
        <div key={i} className="row" style={{ alignItems: 'flex-start' }}>
          <div className="grow">
            <SingleInput f={{ ...single, name: `${f.name}[${i}]` }} v={item} onChange={(nv) => onChange(arr.map((x, j) => (j === i ? nv : x)))} schema={schema} depth={depth} all={all} />
          </div>
          <button type="button" className="icon-btn" aria-label={`Remove ${f.name}[${i}]`} onClick={() => onChange(arr.length > 1 ? arr.filter((_, j) => j !== i) : undefined)}>
            <Icon name="x" size={18} />
          </button>
        </div>
      ))}
      <button type="button" className="btn small ghost" onClick={() => onChange([...arr, isMessageType(f) ? {} : undefined])}>
        <Icon name="plus" size={16} /> Add {f.name}
      </button>
    </fieldset>
  );
}

export function FieldsEditor({ fields, value, onChange, schema, depth = 0 }: { fields: Field[]; value: Obj; onChange: (v: Obj) => void; schema?: Schema; depth?: number }) {
  const set = (name: string, v: unknown) => {
    const next = { ...value };
    if (v === undefined) delete next[name];
    else next[name] = v;
    onChange(next);
  };
  return (
    <div className="fields-editor">
      {fields.map((f) =>
        f.repeated ? (
          <RepeatedInput key={f.tag} f={f} v={value[f.name]} onChange={(v) => set(f.name, v)} schema={schema} depth={depth} all={fields} />
        ) : (
          <SingleInput key={f.tag} f={f} v={value[f.name]} onChange={(v) => set(f.name, v)} schema={schema} depth={depth} all={fields} />
        ),
      )}
    </div>
  );
}

/** Fill nanopb-style `xLen` fields from their byte fields when left empty (recursively). */
export function autoLengths(fields: Field[], value: Obj, schema?: Schema): Obj {
  const out: Obj = { ...value };
  for (const f of fields) {
    const target = lengthTarget(f, fields);
    if (target && out[f.name] === undefined && typeof out[target.name] === 'string') {
      const s = out[target.name] as string;
      out[f.name] = isBytesType(target.type) ? s.length / 2 : new TextEncoder().encode(s).length;
    }
    if (isMessageType(f) && f.message) {
      const sub = messageFields(schema, f.message);
      if (!sub) continue;
      const v = out[f.name];
      if (Array.isArray(v)) out[f.name] = v.map((x) => (x && typeof x === 'object' ? autoLengths(sub, x as Obj, schema) : x));
      else if (v && typeof v === 'object') out[f.name] = autoLengths(sub, v as Obj, schema);
    }
  }
  return out;
}
