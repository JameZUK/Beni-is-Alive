// Collapsible JSON tree built on <details> (keyboard accessible, no library). Hex-looking strings
// get a decoded-text hint, because Beni's byte fields arrive as hex.
import { useState } from 'react';
import { copyText } from '../lib/download';
import { hexToText } from '../lib/hex';
import { Icon } from './Icon';

const HEXISH = /^(?:[0-9a-f]{2}){2,}$/i;
const MAX_ITEMS = 200;

function Leaf({ k, v }: { k?: string; v: unknown }) {
  let cls = 'z';
  let text: string;
  let hint: string | undefined;
  if (typeof v === 'string') {
    cls = 's';
    text = JSON.stringify(v);
    if (HEXISH.test(v)) {
      const t = hexToText(v);
      if (t && t.trim()) hint = `"${t.length > 60 ? t.slice(0, 60) + '…' : t}"`;
    }
  } else if (typeof v === 'number') {
    cls = 'n';
    text = String(v);
  } else if (typeof v === 'boolean') {
    cls = 'b';
    text = String(v);
  } else if (v === null) text = 'null';
  else text = String(v);
  return (
    <div className="leaf">
      {k !== undefined && <span className="k">{k}: </span>}
      <span className={cls}>{text}</span>
      {hint && <span className="hexhint"> ← {hint}</span>}
    </div>
  );
}

function Node({ k, v, depth, openDepth }: { k?: string; v: unknown; depth: number; openDepth: number }) {
  const [showAll, setShowAll] = useState(false);
  if (v === null || typeof v !== 'object') return <Leaf k={k} v={v} />;
  const isArr = Array.isArray(v);
  const entries = isArr ? (v as unknown[]).map((x, i) => [String(i), x] as const) : Object.entries(v as Record<string, unknown>);
  const shown = showAll ? entries : entries.slice(0, MAX_ITEMS);
  const summary = isArr ? `[${entries.length}]` : `{${entries.length}}`;
  if (entries.length === 0) return <Leaf k={k} v={isArr ? '[]' : '{}'} />;
  return (
    <details open={depth < openDepth}>
      <summary>
        {k !== undefined && <span className="k">{k}: </span>}
        <span className="meta">{summary}</span>
      </summary>
      {shown.map(([ck, cv]) => (
        <Node key={ck} k={ck} v={cv} depth={depth + 1} openDepth={openDepth} />
      ))}
      {!showAll && entries.length > MAX_ITEMS && (
        <button type="button" className="btn small ghost" onClick={() => setShowAll(true)}>
          Show {entries.length - MAX_ITEMS} more
        </button>
      )}
    </details>
  );
}

export function JsonView({ value, openDepth = 2, copy = true, maxHeight }: { value: unknown; openDepth?: number; copy?: boolean; maxHeight?: number }) {
  const [copied, setCopied] = useState(false);
  return (
    <div style={{ position: 'relative' }}>
      {copy && (
        <button
          type="button"
          className="icon-btn"
          style={{ position: 'absolute', right: 2, top: 2, zIndex: 1, width: 36, height: 36 }}
          aria-label={copied ? 'Copied' : 'Copy JSON'}
          title="Copy JSON"
          onClick={async () => {
            setCopied(await copyText(JSON.stringify(value, null, 2)));
            setTimeout(() => setCopied(false), 1500);
          }}
        >
          <Icon name={copied ? 'check' : 'copy'} size={18} />
        </button>
      )}
      <div className="json" style={maxHeight ? { maxHeight } : undefined}>
        {value === undefined ? <span className="z">no value</span> : <Node v={value} depth={0} openDepth={openDepth} />}
      </div>
    </div>
  );
}
