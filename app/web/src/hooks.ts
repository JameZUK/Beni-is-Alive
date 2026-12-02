import { useEffect, useMemo, useState } from 'react';
import { deriveBattery, deriveRecording, deriveStorage, deriveTracking, linkQuality, STREAM } from './lib/derive';
import { useApp, useStream } from './store';

/** Re-render every `ms` (for "x s ago" labels and timers). */
export function useNow(ms = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

export function useBattery() {
  const s = useStream(STREAM.battery);
  return useMemo(() => ({ ...deriveBattery(s?.value), stream: s }), [s]);
}

export function useStorage() {
  const s = useStream(STREAM.storage);
  return useMemo(() => ({ ...deriveStorage(s?.value), stream: s }), [s]);
}

export function useRecording() {
  const s = useStream(STREAM.camera);
  return useMemo(() => ({ ...deriveRecording(s?.value), stream: s }), [s]);
}

export function useTracking() {
  const s = useStream(STREAM.tracking);
  return useMemo(() => ({ ...deriveTracking(s?.value), stream: s }), [s]);
}

export function useLinkQuality() {
  const link = useApp((s) => s.link);
  const open = useApp((s) => s.ws.phase === 'open');
  return useMemo(() => ({ ...linkQuality(link, open), link }), [link, open]);
}

/** Subscribe to the `messages` WS channel while mounted. */
export { useMessagesChannel } from './store/channels';

/** The page is visible (not a background tab / locked phone). */
export function usePageVisible(): boolean {
  const [v, setV] = useState(() => typeof document === 'undefined' || document.visibilityState === 'visible');
  useEffect(() => {
    const f = () => setV(document.visibilityState === 'visible');
    document.addEventListener('visibilitychange', f);
    return () => document.removeEventListener('visibilitychange', f);
  }, []);
  return v;
}
