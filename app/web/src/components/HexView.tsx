import { useMemo, useState } from 'react';
import { copyText } from '../lib/download';
import { cleanHex, hexDump } from '../lib/hex';
import { Icon } from './Icon';

export function HexView({ hex, maxBytes = 4096 }: { hex: string; maxBytes?: number }) {
  const [copied, setCopied] = useState(false);
  const clean = cleanHex(hex);
  const truncated = clean.length / 2 > maxBytes;
  const rows = useMemo(() => hexDump(truncated ? clean.slice(0, maxBytes * 2) : clean), [clean, truncated, maxBytes]);
  return (
    <div style={{ position: 'relative' }}>
      <button
        type="button"
        className="icon-btn"
        style={{ position: 'absolute', right: 2, top: 2, width: 36, height: 36 }}
        aria-label={copied ? 'Copied' : 'Copy hex'}
        title="Copy hex"
        onClick={async () => {
          setCopied(await copyText(clean));
          setTimeout(() => setCopied(false), 1500);
        }}
      >
        <Icon name={copied ? 'check' : 'copy'} size={18} />
      </button>
      <pre className="hex" aria-label={`${clean.length / 2} bytes`}>
        {rows.length === 0 && <span className="off">(empty)</span>}
        {rows.map((r) => (
          <div key={r.offset}>
            <span className="off">{r.offset}</span>  {r.hex}  <span className="asc">{r.ascii}</span>
          </div>
        ))}
        {truncated && <div className="off">… {clean.length / 2 - maxBytes} more bytes</div>}
      </pre>
    </div>
  );
}
