// The conversation's building blocks (Talk screen): message bubbles with the photos Beni took, its actions
// and sounds, the live turn with a Stop, and time dividers.
import { useState } from 'react';
import { BeniFace } from '../BeniFace';
import { Icon, type IconName } from '../Icon';
import { formatTime } from '../../lib/format';
import { shotUrl, type BrainAction, type BrainLogEntry, type BrainStep } from '../../lib/brain';
import { emojiOf, senseVerb } from '../../lib/senses';

const TOOL: Record<string, { icon: IconName; done: string; live: string }> = {
  look: { icon: 'eye', done: 'Looked', live: 'Having a look' },
  get_status: {
    icon: 'battery',
    done: 'Checked status',
    live: 'Checking myself',
  },
  move: { icon: 'drive', done: 'Moved', live: 'On the move' },
  stunt: { icon: 'star', done: 'Trick', live: 'Doing a trick' },
  sit_down: { icon: 'moon', done: 'Sat down', live: 'Sitting down' },
  play_sound: { icon: 'music', done: 'Sound', live: 'Making a noise' },
  record_video: { icon: 'record', done: 'Recording', live: 'Recording' },
  track_person: { icon: 'tracking', done: 'Tracking', live: 'Locking on' },
  stop_tracking: { icon: 'stop', done: 'Stopped tracking', live: 'Stopping' },
  find_commands: { icon: 'search', done: 'Looked up', live: 'Looking it up' },
  run_command: { icon: 'terminal', done: 'Ran', live: 'Doing it' },
  read_status: { icon: 'activity', done: 'Checked status', live: 'Checking' },
  look_around: { icon: 'eye', done: 'Looked around', live: 'Looking around' },
  dance: { icon: 'music', done: 'Danced', live: 'Dancing' },
  go_charge: { icon: 'battery', done: 'Went to charge', live: 'Heading to the charger' },
  places: { icon: 'map', done: 'Checked where I am', live: 'Working out where I am' },
  scan_room: { icon: 'map', done: 'Mapped the room', live: 'Looking round to map the room' },
  senses: { icon: 'hand', done: 'Watched for a gesture', live: 'Watching for your gesture' },
};

/** The chip / live-step wording for a tool call (some depend on what it was asked to do). */
function labelOf(tool: string, input: Record<string, unknown>, done: boolean): { icon: IconName; label: string } {
  const t = TOOL[tool] ?? { icon: 'sparkles' as IconName, done: tool.replace(/_/g, ' '), live: tool.replace(/_/g, ' ') };
  if (tool === 'places') {
    const name = String(input.name ?? '');
    const a = String(input.action ?? 'list');
    const w: Record<string, [string, string]> = {
      remember: ['Remembered', 'Remembering'],
      go: ['Went to', 'Going to'],
      here_is: ['Now at', 'Fixing my position at'],
      forget: ['Forgot', 'Forgetting'],
      reset: ['Started a new map', 'Starting a new map'],
    };
    if (w[a]) return { icon: 'map', label: `${w[a][done ? 0 : 1]}${name && a !== 'reset' ? ` “${name}”` : ''}` };
  }
  if (tool === 'move' && typeof input.turn_deg === 'number') {
    const d = input.turn_deg as number;
    return { icon: 'refresh', label: `${done ? 'Turned' : 'Turning'} ${Math.abs(Math.round(d))}° ${d >= 0 ? 'right' : 'left'}` };
  }
  return { icon: t.icon, label: done ? t.done : t.live };
}

/** Pictures Beni took for an action: small thumbnails, tap to see them big. */
export function Shots({ urls, onOpen }: { urls: string[]; onOpen: (u: string) => void }) {
  return (
    <div className="msg-shots">
      {urls.map((u) => (
        <button key={u} type="button" className="msg-shot" onClick={() => onOpen(shotUrl(u))} aria-label="What Beni saw: tap to enlarge">
          <img src={shotUrl(u)} alt="What Beni saw" loading="lazy" />
        </button>
      ))}
    </div>
  );
}

function detailOf(tool: string, input: Record<string, unknown>): string {
  const n = (k: string) => (typeof input[k] === 'number' ? (input[k] as number) : undefined);
  if (tool === 'move') {
    const parts: string[] = [];
    const f = n('forward');
    const t = n('turn');
    const dist = n('distance_m');
    if (dist !== undefined) parts.push(`${dist.toFixed(1)} m`);
    else if (f) parts.push(f > 0 ? 'forward' : 'back');
    if (t) parts.push(t > 0 ? 'turning right' : 'turning left');
    if (n('pan') || n('pitch')) parts.push('looking around');
    return parts.join(', ');
  }
  if (tool === 'stunt') return String(input.action ?? '').replace('_', ' ');
  if (tool === 'find_commands') return String(input.query ?? '');
  if (tool === 'run_command') return String(input.path ?? '');
  if (tool === 'read_status') return String(input.key ?? 'all');
  if (tool === 'track_person') return `${input.mode === 'follow' ? 'follow' : 'watch'}${input.target_id !== undefined ? ` #${String(input.target_id)}` : ''}`;
  if (tool === 'play_sound') return String(input.name ?? '');
  if (tool === 'record_video') return String(input.action ?? '');
  return '';
}

function ActionChips({ actions }: { actions: BrainAction[] }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <div className="act-chips">
      {actions.map((a, i) => {
        const t = labelOf(a.tool, a.input, true);
        const d = a.tool === 'places' || typeof a.input.turn_deg === 'number' ? '' : detailOf(a.tool, a.input);
        return (
          <button
            key={i}
            type="button"
            className={`act-chip ${a.error ? 'err' : ''} ${open === i ? 'open' : ''}`}
            onClick={() => setOpen(open === i ? null : i)}
            title={a.result}
            aria-expanded={open === i}
          >
            <Icon name={t.icon} size={14} />
            {t.label}
            {d && <span className="act-d"> · {d}</span>}
            {a.error && ' (failed)'}
          </button>
        );
      })}
      {open !== null && actions[open]?.result && <p className="act-result">{actions[open].result}</p>}
    </div>
  );
}

export function Bubble({ e, onOpen, onEdit }: { e: BrainLogEntry; onOpen: (u: string) => void; onEdit?: (text: string) => void }) {
  if (e.kind === 'system' || e.kind === 'wake') {
    return (
      <div className="msg-sys" role="note">
        <Icon name={e.kind === 'wake' ? 'ear' : 'info'} size={14} />
        {e.kind === 'wake' ? `Heard “${e.text}”, listening…` : e.text}
      </div>
    );
  }
  if (e.kind === 'sense') return <SenseNote e={e} />;
  const mine = e.kind !== 'beni';
  return (
    <div className={`msg ${mine ? 'msg-me' : 'msg-beni'}`}>
      {!mine && (
        <div className="msg-avatar" aria-hidden>
          <BeniFace mood="awake" size={34} />
        </div>
      )}
      <div className="msg-col">
        <div className="msg-bubble" title={`${e.kind === 'heard' ? 'Said aloud · ' : ''}${formatTime(e.ts)}`}>
          {e.kind === 'heard' && <Icon name="mic" size={14} className="msg-mic" />}
          {e.text || '…'}
        </div>
        {onEdit && (
          <button type="button" className="msg-edit" onClick={() => onEdit(e.text)}>
            <Icon name="chat" size={13} /> {e.kind === 'heard' ? 'Misheard? Edit and resend' : 'Edit and resend'}
          </button>
        )}
        {e.actions?.some((a) => a.images?.length) && <Shots urls={e.actions.flatMap((a) => a.images ?? [])} onOpen={onOpen} />}
        {(e.sounds?.length || e.stopped) && (
          <div className="act-chips">
            {e.stopped && <span className="act-chip err">Stopped</span>}
            {e.sounds?.map((snd, i) => (
              <span key={i} className="act-chip sound-chip" title="A sound Beni played">
                <Icon name="speaker" size={13} /> {snd.emoji} {snd.label}
              </span>
            ))}
          </div>
        )}
        {e.actions && e.actions.length > 0 && <ActionChips actions={e.actions} />}
      </div>
    </div>
  );
}

/** A gesture Beni saw or a touch it felt, in the conversation (Claude's reaction, if any, follows it). */
function SenseNote({ e }: { e: BrainLogEntry }) {
  const se = e.sense;
  const kind = se?.kind ?? 'gesture';
  return (
    <div className={`msg-sense k-${kind} ${se?.sim ? 'sim' : ''}`} role="note" title={formatTime(e.ts)}>
      <span className="msg-sense-emoji" aria-hidden>
        {emojiOf(se?.icon)}
      </span>
      <span className="msg-sense-text">
        <span className="dim">Beni {senseVerb(kind)}</span> <b>{e.text}</b>
        {e.did && <span className="dim"> · {e.did}</span>}
      </span>
      {se?.sim && <span className="msg-sense-tag">test</span>}
    </div>
  );
}

function LiveStep({ icon, label, detail, state }: { icon: IconName; label: string; detail?: string; state: 'now' | 'done' | 'err' }) {
  return (
    <div className={`live-step ${state}`}>
      <span className="live-ico">
        <Icon name={state === 'done' ? 'check' : state === 'err' ? 'x' : icon} size={14} />
      </span>
      <span>
        {label}
        {detail && <span className="act-d"> · {detail}</span>}
        {state === 'now' && <span className="live-dots" />}
      </span>
    </div>
  );
}

export function LiveTurn({ steps, phase, onOpen, onStop }: { steps: BrainStep[]; phase: string; onOpen: (u: string) => void; onStop: () => void }) {
  const allDone = steps.every((s) => s.done);
  return (
    <div className="msg msg-beni msg-live" aria-live="polite">
      <div className="msg-avatar" aria-hidden>
        <BeniFace mood={phase === 'speaking' ? 'speaking' : phase === 'acting' ? 'driving' : 'thinking'} size={34} />
      </div>
      <div className="msg-col">
        <div className="msg-bubble live">
          {steps.map((s, i) => {
            const t = labelOf(s.tool, s.input, !!s.done);
            const d = s.tool === 'places' || typeof s.input.turn_deg === 'number' ? '' : detailOf(s.tool, s.input);
            return <LiveStep key={i} icon={t.icon} label={t.label} detail={d} state={!s.done ? 'now' : s.error ? 'err' : 'done'} />;
          })}
          {phase === 'thinking' && allDone && <LiveStep icon="sparkles" label="Thinking" state="now" />}
          {phase === 'speaking' && <LiveStep icon="speaker" label="Telling you" state="now" />}
          <button type="button" className="btn small danger live-stop" onClick={onStop}>
            <Icon name="stop" size={14} /> Stop
          </button>
        </div>
        {steps.some((s) => s.images?.length) && <Shots urls={steps.flatMap((s) => s.images ?? [])} onOpen={onOpen} />}
      </div>
    </div>
  );
}


/** "Today 17:24", "Yesterday 09:10", "Mon 18 Nov 20:31": shown when 10+ minutes pass between messages. */
export function dividerLabel(ts: number, now: number): string {
  const d = new Date(ts);
  const hm = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(new Date(now)) - day(d)) / 86400000);
  if (diff === 0) return `Today ${hm}`;
  if (diff === 1) return `Yesterday ${hm}`;
  return `${d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' })} ${hm}`;
}

export const GROUP_GAP_MS = 10 * 60 * 1000;
