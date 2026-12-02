// Beni's senses (gateway beni/senses.py): the hand gestures it sees and the touches it feels. Events arrive
// on the WebSocket "senses" channel (subscribed for the whole app, store/index.ts boot) and go to `last` (the
// little pop on Beni's face) and `feed`; GET /senses fills in everything else (bindings, the gesture lab,
// what Beni sees right now) while a screen that shows it is open (useSensesLive).
import { useEffect } from 'react';
import { create } from 'zustand';
import { api, type SenseEvent, type SensesStatus } from '../api';

const EMOJI: Record<string, string> = {
  palm: '✋',
  'thumbs-up': '👍',
  ok: '👌',
  'thumb-right': '👉',
  'thumb-left': '👈',
  peace: '✌️',
  head: '🥰',
  'head-turn': '🔄',
  press: '⏬',
  lift: '🙌',
  push: '👐',
  fall: '💫',
  hand: '🖐️',
  motion: '⚙️',
};
export const emojiOf = (icon?: string | null): string => EMOJI[icon ?? ''] ?? '✨';

/** "Beni saw" / "Beni felt", for the chat and the feed. */
export const senseVerb = (kind: string): string => (kind === 'touch' ? 'felt' : kind === 'motion' ? 'did' : 'saw');

interface SensesState {
  status: SensesStatus | null;
  error: string | null;
  /** The newest gesture or touch pushed, and when it arrived here. */
  last: { ev: SenseEvent; at: number } | null;
  /** Events pushed since the app opened (newest last), merged with the status's list. */
  feed: SenseEvent[];
}

export const useSenses = create<SensesState>(() => ({ status: null, error: null, last: null, feed: [] }));

const FEED_MAX = 80;

/** A pushed event (WebSocket frame "sense"). */
export function pushSense(ev: SenseEvent): void {
  useSenses.setState((s) => {
    const feed = s.feed.filter((e) => e.id !== ev.id).concat(ev);
    if (feed.length > FEED_MAX) feed.splice(0, feed.length - FEED_MAX);
    return { feed, last: ev.kind === 'motion' ? s.last : { ev, at: Date.now() } };
  });
}

export async function refreshSenses(): Promise<SensesStatus | null> {
  try {
    const st = await api.senses();
    useSenses.setState((s) => {
      const ids = new Set(st.events.map((e) => e.id));
      // the gateway's list is the truth for what it still holds; keep pushed ones it doesn't list yet
      const feed = st.events.concat(s.feed.filter((e) => !ids.has(e.id) && e.ts > (st.events.at(-1)?.ts ?? 0)));
      return { status: st, error: null, feed: feed.slice(-FEED_MAX) };
    });
    return st;
  } catch (e) {
    useSenses.setState({ error: (e as Error).message });
    return null;
  }
}

/** Apply a fresh status from a write (settings, label) without waiting for the next poll. */
export function setSensesStatus(st: SensesStatus): void {
  useSenses.setState({ status: st, error: null });
}

/** Keep GET /senses fresh while the calling screen is open. */
export function useSensesLive(pollMs = 2000): void {
  useEffect(() => {
    void refreshSenses();
    const t = setInterval(() => void refreshSenses(), pollMs);
    return () => clearInterval(t);
  }, [pollMs]);
}
