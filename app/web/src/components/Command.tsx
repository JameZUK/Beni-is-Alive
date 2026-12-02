// Friendly command buttons: look the command up in the gateway catalogue, gate on whether its
// request schema is known, run it (typed confirmation for destructive ones) and offer the Lab
// console as the escape hatch.
import { useCallback, useState, type ReactNode } from 'react';
import { Link } from 'react-router';
import type { CommandInfo, Field } from '../api/types';
import { commandFields } from '../lib/schema';
import { runCommand, useApp, useCommandInfo, type RunOptions, type RunOutcome } from '../store';
import { Icon, type IconName } from './Icon';
import { DangerBadge, Spinner } from './ui';

export type DataArg = Record<string, unknown> | ((fields: Field[]) => Record<string, unknown>) | undefined;

export interface CommandState {
  info?: CommandInfo;
  fields: Field[];
  /** The catalogue loaded and this path is not in it. */
  missing: boolean;
  /** The command is known but its request schema is not extracted yet. */
  noSchema: boolean;
  busy: boolean;
  last?: RunOutcome;
  run: (data?: DataArg, o?: RunOptions) => Promise<RunOutcome | undefined>;
}

export function useCommand(path: string): CommandState {
  const info = useCommandInfo(path);
  const schema = useApp((s) => s.schema);
  const loaded = useApp((s) => s.commands !== undefined);
  const [busy, setBusy] = useState(false);
  const [last, setLast] = useState<RunOutcome>();
  const fields = commandFields(info, schema);
  const run = useCallback(
    async (data?: DataArg, o?: RunOptions) => {
      setBusy(true);
      try {
        const body = typeof data === 'function' ? data(fields) : data;
        const r = await runCommand(path, body, o);
        setLast(r);
        return r;
      } finally {
        setBusy(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [path, info, schema],
  );
  return {
    info,
    fields,
    missing: loaded && !info,
    noSchema: !!info && (info.schema === false || (!info.req_message && fields.length === 0)),
    busy,
    last,
    run,
  };
}

export function consoleHref(path: string, data?: Record<string, unknown>): string {
  const q = new URLSearchParams({ path });
  if (data && Object.keys(data).length) q.set('data', JSON.stringify(data));
  return `/lab/console?${q.toString()}`;
}

export function ConsoleLink({ path, data, children }: { path: string; data?: Record<string, unknown>; children?: ReactNode }) {
  return (
    <Link to={consoleHref(path, data)} className="small" title={`Open ${path} in the Lab console`}>
      {children ?? 'Open in console'}
    </Link>
  );
}

/**
 * A button that runs one command. `needsFields` (default true when `data` is given) disables it
 * while the request schema is unknown, rather than sending guessed bytes to the robot.
 */
export function CommandButton({
  path,
  data,
  label,
  icon,
  className = 'btn',
  needsFields,
  onResult,
  runOptions,
  showDanger = true,
  children,
}: {
  path: string;
  data?: DataArg;
  label: string;
  icon?: IconName;
  className?: string;
  needsFields?: boolean;
  onResult?: (r: RunOutcome) => void;
  runOptions?: RunOptions;
  showDanger?: boolean;
  children?: ReactNode;
}) {
  const c = useCommand(path);
  const wantFields = needsFields ?? data !== undefined;
  const reason = c.missing ? `${path} is not in the gateway catalogue` : wantFields && c.noSchema ? `No request schema for ${path} yet — use the Lab console` : undefined;
  return (
    <button
      type="button"
      className={className}
      disabled={c.busy || !!reason}
      title={reason ?? path}
      aria-busy={c.busy}
      onClick={async () => {
        const r = await c.run(data, { label, ...runOptions });
        if (r) onResult?.(r);
      }}
    >
      {c.busy ? <Spinner /> : icon ? <Icon name={icon} size={18} /> : null}
      {children ?? label}
      {showDanger && c.info?.danger === 'destructive' && <DangerBadge danger="destructive" />}
    </button>
  );
}

/** One-line note shown under a control whose command lacks a schema. */
export function SchemaNote({ path, data }: { path: string; data?: Record<string, unknown> }) {
  const c = useCommand(path);
  if (c.missing) return <p className="xs faint">{path} is not in the gateway catalogue.</p>;
  if (!c.noSchema) return null;
  return (
    <p className="xs faint">
      <code>{path}</code> has no extracted request schema yet, so this control is disabled. <ConsoleLink path={path} data={data}>Send it by hand</ConsoleLink>.
    </p>
  );
}

/** Compact outcome line: ok/error, latency, link to the full result in the console. */
/** A command's result as one line that always keeps its place (empty until there is a result). */
export function Outcome({ r }: { r?: RunOutcome }) {
  const show = !!r && !r.cancelled;
  return (
    <p className={`outcome-line xs ${show && r.ok ? 'dim' : ''}`} style={show && !r.ok ? { color: 'var(--danger)' } : undefined} role="status">
      {show && (
        <>
          {r.ok ? '✓' : '✕'} <code>{r.path}</code> {r.latency_ms !== undefined ? `· ${Math.round(r.latency_ms)} ms` : ''} {r.error ? `· ${r.error}` : ''}
        </>
      )}
    </p>
  );
}
