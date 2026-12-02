// Minimal protobuf encoder for the mock, driven by the registry field lists, so mock raw_hex is real
// wire data (WireHeader{seqNum} + data, same as Beni's <Name>Req/Rsp wrappers).
import type { Field, Schema } from '../api/types';
import { bytesToHex, hexToBytes } from '../lib/hex';
import { fieldsOf } from '../lib/schema';

function varint(n: number | bigint, out: number[]): void {
  let v = BigInt.asUintN(64, BigInt(n));
  do {
    let b = Number(v & 0x7fn);
    v >>= 7n;
    if (v) b |= 0x80;
    out.push(b);
  } while (v);
}

function key(tag: number, wire: number, out: number[]): void {
  varint((tag << 3) | wire, out);
}

function encodeValue(f: Field, v: unknown, schema: Schema | undefined, out: number[]): void {
  const t = f.type.toLowerCase();
  if (t === 'message' || f.message) {
    const sub = fieldsOf(schema?.messages[f.message ?? '']) ?? [];
    const body = encodeMessage(sub, (v ?? {}) as Record<string, unknown>, schema);
    key(f.tag, 2, out);
    varint(body.length, out);
    out.push(...body);
    return;
  }
  if (t === 'bytes' || t === 'string') {
    const b = t === 'bytes' ? hexToBytes(String(v ?? '')) : new TextEncoder().encode(String(v ?? ''));
    key(f.tag, 2, out);
    varint(b.length, out);
    out.push(...b);
    return;
  }
  if (t === 'float') {
    const buf = new DataView(new ArrayBuffer(4));
    buf.setFloat32(0, Number(v), true);
    key(f.tag, 5, out);
    for (let i = 0; i < 4; i++) out.push(buf.getUint8(i));
    return;
  }
  if (t === 'double') {
    const buf = new DataView(new ArrayBuffer(8));
    buf.setFloat64(0, Number(v), true);
    key(f.tag, 1, out);
    for (let i = 0; i < 8; i++) out.push(buf.getUint8(i));
    return;
  }
  if (t === 'bool') {
    key(f.tag, 0, out);
    out.push(v ? 1 : 0);
    return;
  }
  let n = BigInt(Math.trunc(Number(v ?? 0)));
  if (t.startsWith('sint')) n = n >= 0n ? n << 1n : (-n << 1n) - 1n;
  key(f.tag, 0, out);
  varint(n, out);
}

export function encodeMessage(fields: Field[], value: Record<string, unknown>, schema?: Schema): number[] {
  const out: number[] = [];
  for (const f of fields) {
    const v = value[f.name] ?? value[String(f.tag)];
    if (v === undefined || v === null) continue;
    if (f.repeated && Array.isArray(v)) for (const item of v) encodeValue(f, item, schema, out);
    else encodeValue(f, v, schema, out);
  }
  return out;
}

/** <Name>Req/Rsp{ header: WireHeader{seqNum}, data } as hex. */
export function encodeWrapped(seq: number, fields: Field[], value: Record<string, unknown>, schema?: Schema): string {
  const header: number[] = [];
  key(1, 0, header);
  varint(seq, header);
  const body = encodeMessage(fields, value, schema);
  const out: number[] = [];
  key(1, 2, out);
  varint(header.length, out);
  out.push(...header);
  key(2, 2, out);
  varint(body.length, out);
  out.push(...body);
  return bytesToHex(Uint8Array.from(out));
}

/** The gateway's `_tags` view of a decoded value: {tag: value}. */
export function tagsOf(fields: Field[], value: Record<string, unknown>, schema?: Schema): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const f of fields) {
    const v = value[f.name];
    if (v === undefined) continue;
    if (f.message && v && typeof v === 'object') {
      const sub = fieldsOf(schema?.messages[f.message]) ?? [];
      out[String(f.tag)] = Array.isArray(v) ? v.map((x) => tagsOf(sub, x as Record<string, unknown>, schema)) : tagsOf(sub, v as Record<string, unknown>, schema);
    } else out[String(f.tag)] = typeof v === 'boolean' ? (v ? 1 : 0) : v;
  }
  return out;
}
