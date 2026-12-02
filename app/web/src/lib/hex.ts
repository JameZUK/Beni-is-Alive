export function cleanHex(s: string): string {
  return s.replace(/0x/gi, '').replace(/[^0-9a-f]/gi, '').toLowerCase();
}

export function isHex(s: string): boolean {
  const c = cleanHex(s);
  return c.length % 2 === 0 && /^[0-9a-f]*$/.test(c) && s.replace(/0x|[\s:,-]/gi, '').length === c.length;
}

export function hexToBytes(hex: string): Uint8Array {
  const c = cleanHex(hex);
  const out = new Uint8Array(Math.floor(c.length / 2));
  for (let i = 0; i < out.length; i++) out[i] = parseInt(c.slice(i * 2, i * 2 + 2), 16);
  return out;
}

export function bytesToHex(b: Uint8Array): string {
  let s = '';
  for (const x of b) s += x.toString(16).padStart(2, '0');
  return s;
}

export function textToHex(text: string): string {
  return bytesToHex(new TextEncoder().encode(text));
}

/** UTF-8 decode when the bytes look like printable text, else undefined. */
export function hexToText(hex: string): string | undefined {
  const b = hexToBytes(hex);
  if (b.length === 0) return '';
  for (const x of b) if (x < 0x09 || (x > 0x0d && x < 0x20) || x === 0x7f) return undefined;
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(b);
  } catch {
    return undefined;
  }
}

export interface HexRow {
  offset: string;
  hex: string;
  ascii: string;
}

export function hexDump(hex: string, width = 16): HexRow[] {
  const b = hexToBytes(hex);
  const rows: HexRow[] = [];
  for (let i = 0; i < b.length; i += width) {
    const slice = b.subarray(i, i + width);
    const parts: string[] = [];
    let ascii = '';
    for (let j = 0; j < width; j++) {
      if (j < slice.length) {
        parts.push(slice[j].toString(16).padStart(2, '0'));
        ascii += slice[j] >= 0x20 && slice[j] < 0x7f ? String.fromCharCode(slice[j]) : '·';
      } else parts.push('  ');
      if (j === 7) parts.push('');
    }
    rows.push({ offset: i.toString(16).padStart(6, '0'), hex: parts.join(' '), ascii });
  }
  return rows;
}
