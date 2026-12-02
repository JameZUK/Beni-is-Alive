// Beni's mood: one word for "what is Beni doing right now", from the link, its body, battery and brain.
// Drives the animated face (components/BeniFace.tsx) everywhere in the app.
import { useMemo } from 'react';
import { useBattery, useRecording } from '../hooks';
import { useApp, useStream } from '../store';
import { useBrain } from './brain';
import { STREAM, findNumber } from './derive';

export type Mood =
  | 'offline'
  | 'resting'
  | 'awake'
  | 'listening'
  | 'hearing'
  | 'thinking'
  | 'looking'
  | 'driving'
  | 'tricks'
  | 'speaking'
  | 'sleepy';

export interface MoodInfo {
  mood: Mood;
  label: string;
  /** Extra context for a subtitle, e.g. "on the charger · 68%". */
  detail?: string;
  standing: boolean;
  recording: boolean;
  battery?: number;
  charging?: boolean;
}

const TOOL_MOOD: Record<string, Mood> = { move: 'driving', stunt: 'tricks', look: 'looking', play_sound: 'speaking', track_person: 'looking' };

export function useBeniMood(): MoodInfo {
  const wsOpen = useApp((s) => s.ws.phase === 'open');
  const linkState = useApp((s) => s.link?.state);
  const mock = useApp((s) => s.mock);
  const robot = useStream(STREAM.robot);
  const bat = useBattery();
  const rec = useRecording();
  const status = useBrain((s) => s.status);
  const sending = useBrain((s) => s.sending);
  return useMemo(() => {
    const rs = findNumber(robot?.value, [/^robot_?state$/i]);
    const standing = rs === 1 || rs === 3;
    const battery = bat.percent;
    const base = { standing, recording: !!rec.recording, battery, charging: bat.charging };
    const pct = battery !== undefined ? `${Math.round(battery)}%` : undefined;
    if (!wsOpen || (!mock && linkState !== 'ready')) {
      return { ...base, mood: 'offline' as Mood, label: wsOpen ? 'Looking for Beni' : 'Can’t reach the gateway', detail: wsOpen ? `link ${linkState ?? '…'}` : 'reconnecting' };
    }
    const turn = status?.turn;
    const ear = status?.ear;
    if (turn) {
      if (turn.phase === 'speaking') return { ...base, mood: 'speaking' as Mood, label: 'Talking', detail: 'telling you about it' };
      const live = [...turn.steps].reverse().find((s) => !s.done);
      if (turn.phase === 'acting' && live) {
        const m = TOOL_MOOD[live.tool] ?? 'thinking';
        const label = { driving: 'On the move', tricks: 'Showing off', looking: 'Having a look', speaking: 'Making a noise' }[m as string] ?? 'Busy';
        return { ...base, mood: m, label, detail: turn.text };
      }
      return { ...base, mood: 'thinking' as Mood, label: 'Thinking…', detail: turn.text };
    }
    if (sending) return { ...base, mood: 'thinking' as Mood, label: 'Thinking…', detail: sending };
    if (ear?.hearing) return { ...base, mood: 'hearing' as Mood, label: 'Hearing you…' };
    if (ear?.transcribing) return { ...base, mood: 'listening' as Mood, label: 'Catching that…' };
    if ((ear?.followup_until ?? 0) > Date.now()) return { ...base, mood: 'listening' as Mood, label: 'Listening…', detail: 'go ahead, I’m listening' };
    if (battery !== undefined && battery <= 15 && !bat.charging) return { ...base, mood: 'sleepy' as Mood, label: 'Sleepy', detail: `battery ${pct} · charge me soon` };
    if (standing) return { ...base, mood: 'awake' as Mood, label: 'Up and about', detail: ear?.listening ? 'say “Beni Beni” or tap Talk' : 'ready to play' };
    return {
      ...base,
      mood: 'resting' as Mood,
      label: bat.charging ? 'Resting on the charger' : 'Resting',
      detail: ear?.listening ? 'say “Beni Beni” to wake me' : 'folded up and comfy',
    };
  }, [wsOpen, linkState, mock, robot, bat.percent, bat.charging, rec.recording, status, sending]);
}
