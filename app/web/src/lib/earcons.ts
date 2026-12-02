// Little UI sounds (Web Audio, no files): the app's half of "Beni is listening". Beni plays its own
// chimes through its speaker (gateway brain.py earcons); these play on this device for hold-to-ask
// and replies. Off with the "App sounds" preference.
import { loadPref } from './prefs';

export type Earcon = 'listenStart' | 'listenStop' | 'send' | 'reply' | 'error';

const NOTES: Record<Earcon, [number, number, number][]> = {
  // [frequency Hz, start s, duration s]
  listenStart: [[660, 0, 0.08], [990, 0.09, 0.12]],
  listenStop: [[880, 0, 0.07], [587, 0.08, 0.11]],
  send: [[1046, 0, 0.07]],
  reply: [[784, 0, 0.09], [1175, 0.1, 0.14]],
  error: [[392, 0, 0.12], [311, 0.13, 0.18]],
};

let ctx: AudioContext | undefined;

export function earconsEnabled(): boolean {
  return loadPref('beni.ui.sounds', true);
}

export function playEarcon(name: Earcon, volume = 0.18): void {
  if (!earconsEnabled()) return;
  try {
    const AC = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AC) return;
    ctx ??= new AC();
    if (ctx.state === 'suspended') void ctx.resume();
    const t0 = ctx.currentTime + 0.01;
    for (const [f, start, dur] of NOTES[name]) {
      const osc = ctx.createOscillator();
      const g = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.value = f;
      g.gain.setValueAtTime(0.0001, t0 + start);
      g.gain.exponentialRampToValueAtTime(volume, t0 + start + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + start + dur);
      osc.connect(g).connect(ctx.destination);
      osc.start(t0 + start);
      osc.stop(t0 + start + dur + 0.02);
    }
  } catch {
    /* no audio: fine */
  }
}
