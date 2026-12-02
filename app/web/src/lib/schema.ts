import type { CommandInfo, Field, Schema, SchemaMessage } from '../api/types';

export function fieldsOf(m: SchemaMessage | undefined): Field[] | undefined {
  if (!m) return undefined;
  if (Array.isArray(m)) return m;
  if (Array.isArray(m.fields)) return m.fields;
  return undefined;
}

export function messageFields(schema: Schema | undefined, name: string | undefined): Field[] | undefined {
  if (!schema || !name || !schema.messages) return undefined;
  return fieldsOf(schema.messages[name]);
}

/** Request fields for a command: CommandInfo.fields, else the registry's req_message. */
export function commandFields(cmd: CommandInfo | undefined, schema: Schema | undefined): Field[] {
  if (!cmd) return [];
  if (cmd.fields && cmd.fields.length) return cmd.fields;
  return messageFields(schema, cmd.req_message) ?? [];
}

export function enumEntries(schema: Schema | undefined, name: string | undefined): [string, number][] {
  if (!schema || !name) return [];
  const e = schema.enums?.[name];
  if (!e) return [];
  return Object.entries(e).sort((a, b) => a[1] - b[1]);
}

const norm = (s: string) => s.toLowerCase().replace(/[_\s-]/g, '');

/**
 * The actual field name for a concept, given the command's schema fields: first candidate that
 * exists (ignoring case and underscores, so `ssid_len` matches `ssidLen`), else the first
 * candidate as written.
 */
export function fieldNamed(fields: Field[] | undefined, ...candidates: string[]): string {
  if (fields && fields.length) {
    for (const c of candidates) {
      const f = fields.find((x) => norm(x.name) === norm(c));
      if (f) return f.name;
    }
  }
  return candidates[0];
}

export function fieldOf(fields: Field[] | undefined, name: string): Field | undefined {
  return fields?.find((f) => norm(f.name) === norm(name));
}

export const INT_TYPES = /^(u?int(32|64)|s?int(32|64)|s?fixed(32|64)|uint|int|enum)$/i;
export const isIntType = (t: string) => INT_TYPES.test(t);
export const isFloatType = (t: string) => /^(double|float)$/i.test(t);
export const isBoolType = (t: string) => /^bool(ean)?$/i.test(t);
export const isBytesType = (t: string) => /^bytes$/i.test(t);
export const isStringType = (t: string) => /^string$/i.test(t);
export const isMessageType = (f: Field) => /^message$/i.test(f.type) || (!!f.message && !f.enum);
export const isEnumField = (f: Field) => /^enum$/i.test(f.type) || !!f.enum;

/** `ssid_len`/`ssidLen` → `ssid` (nanopb-style explicit length companions). */
export function lengthTarget(f: Field, all: Field[]): Field | undefined {
  const m = f.name.match(/^(.*?)(_?len|Len|_?length|Length)$/);
  if (!m || !isIntType(f.type)) return undefined;
  const base = norm(m[1]);
  return all.find((x) => x !== f && norm(x.name) === base && (isBytesType(x.type) || isStringType(x.type)));
}
