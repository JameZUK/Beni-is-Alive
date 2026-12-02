// Beni's native HEVC, decoded by the browser itself through Media Source Extensions. GET /api/video.mp4 is the
// gateway's stream copy as fragmented MP4 (the init segment, then a fragment per frame). In the phone's WebView
// (away mode) that decode is the phone's hardware decoder, instead of the gateway decoding in software to MJPEG
// (~90% of a phone core, live 2026-11-23). Anything that fails falls back to MJPEG.
import { useEffect, useRef, useState } from 'react';
import { gatewayFetch } from '../api';
import { apiBase } from '../api/transport';

/** HEVC Main, level 4: what Beni's 960x720@60 live view is (used to ask before any bytes arrive). */
const PROBE = 'hev1.1.6.L120.90';
const START_S = 8; // no first frame within this: give up (the relay waits for Beni's next keyframe)
const STALL_S = 3; // frames stopped for this long once playing: give up, MJPEG takes over
const RETRY_MS = 15000;
const MAX_PENDING = 8 << 20; // fallen this far behind the stream: start again rather than lag

export function hevcMseSupported(): boolean {
  const MS = (globalThis as { MediaSource?: typeof MediaSource }).MediaSource;
  try {
    return !!MS && MS.isTypeSupported(`video/mp4; codecs="${PROBE}"`);
  } catch {
    return false;
  }
}

function indexOf(b: Uint8Array, fourcc: string, from = 0): number {
  const c = [...fourcc].map((x) => x.charCodeAt(0));
  for (let i = from; i + 4 <= b.length; i++) if (b[i] === c[0] && b[i + 1] === c[1] && b[i + 2] === c[2] && b[i + 3] === c[3]) return i;
  return -1;
}

/** The RFC 6381 codec string from an init segment's hvcC box (ISO/IEC 14496-15 annex E), e.g. hev1.1.6.L120.90. */
export function hevcCodec(init: Uint8Array): string | null {
  const i = indexOf(init, 'hvcC');
  if (i < 0 || i + 4 + 13 > init.length) return null;
  const c = init.subarray(i + 4, i + 4 + 13);
  const entry = indexOf(init, 'hvc1') >= 0 ? 'hvc1' : 'hev1';
  const space = ['', 'A', 'B', 'C'][c[1] >> 6];
  const tier = (c[1] >> 5) & 1 ? 'H' : 'L';
  const profile = c[1] & 31;
  const compat = ((c[2] << 24) | (c[3] << 16) | (c[4] << 8) | c[5]) >>> 0;
  let rev = 0;
  for (let k = 0; k < 32; k++) if (compat & (1 << k)) rev |= 1 << (31 - k);
  const cons = [...c.subarray(6, 12)];
  while (cons.length && cons[cons.length - 1] === 0) cons.pop();
  return `${entry}.${space}${profile}.${(rev >>> 0).toString(16)}.${tier}${c[12]}${cons.map((x) => '.' + x.toString(16)).join('')}`;
}

/** Where the init segment (ftyp + moov) ends in the bytes so far, or -1 while it's incomplete. */
export function initEnd(b: Uint8Array): number {
  let off = 0;
  while (off + 8 <= b.length) {
    const size = ((b[off] << 24) | (b[off + 1] << 16) | (b[off + 2] << 8) | b[off + 3]) >>> 0;
    const type = String.fromCharCode(b[off + 4], b[off + 5], b[off + 6], b[off + 7]);
    if (size < 8) return -1;
    if (type === 'moov') return off + size <= b.length ? off + size : -1;
    off += size;
  }
  return -1;
}

function concat(parts: Uint8Array[]): Uint8Array<ArrayBuffer> {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of parts) {
    out.set(p, o);
    o += p.length;
  }
  return out;
}

export type MseState = 'off' | 'loading' | 'playing' | 'failed';

/**
 * Live video from /api/video.mp4 in a <video> mounted into `host` (with `className`). 'playing' only while frames
 * keep coming; on failure it says so (the caller shows MJPEG) and tries again in 15 s.
 */
export function useMseVideo(enabled: boolean, className = 'liveview-img') {
  const host = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<MseState>('off');
  const [attempt, setAttempt] = useState(0);
  const [hadFailure, setHadFailure] = useState(false); // callers keep MJPEG up while it tries again
  useEffect(() => {
    const box = host.current;
    if (!enabled || !box) {
      setState('off');
      return;
    }
    const ctrl = new AbortController();
    const video = document.createElement('video');
    video.muted = true;
    video.autoplay = true;
    video.playsInline = true;
    video.disablePictureInPicture = true;
    video.className = className;
    box.appendChild(video);
    const ms = new MediaSource();
    const url = URL.createObjectURL(ms);
    video.src = url;
    setState('loading');
    let dead = false;
    let sb: SourceBuffer | null = null;
    let pending: Uint8Array[] = [];
    let pendingBytes = 0;
    const fail = () => {
      if (dead) return;
      dead = true;
      setState('failed');
      setHadFailure(true);
      ctrl.abort();
    };
    const feed = () => {
      if (!sb || sb.updating || dead) return;
      const b = sb.buffered;
      if (b.length) {
        const start = b.start(0);
        const end = b.end(b.length - 1);
        // Stay at the live edge. Seeking makes the decoder restart from the last keyframe, so a little behind is
        // caught up by playing 15% faster; only a big gap (a stall) is jumped over.
        const lag = end - video.currentTime;
        if (video.currentTime < start || lag > 2) video.currentTime = Math.max(start, end - 0.1);
        else video.playbackRate = lag > 0.25 ? 1.15 : lag < 0.1 ? 1 : video.playbackRate;
        if (end - start > 30) {
          sb.remove(0, end - 10); // updateend feeds again
          return;
        }
      }
      if (!pending.length) return;
      const data = concat(pending);
      pending = [];
      pendingBytes = 0;
      try {
        sb.appendBuffer(data);
      } catch {
        fail();
      }
    };
    ms.addEventListener(
      'sourceopen',
      () => {
        void (async () => {
          try {
            const r = await gatewayFetch(`${apiBase()}/video.mp4`, { signal: ctrl.signal, cache: 'no-store' });
            if (!r.ok || !r.body) throw new Error(`HTTP ${r.status}`);
            const reader = r.body.getReader();
            let head: Uint8Array[] = [];
            for (;;) {
              const { done, value } = await reader.read();
              if (done || dead) break;
              if (!sb) {
                head.push(value);
                const init = concat(head);
                if (initEnd(init) < 0) {
                  if (init.length > 1 << 20) throw new Error('no init segment');
                  continue;
                }
                const type = `video/mp4; codecs="${hevcCodec(init) ?? PROBE}"`;
                if (!MediaSource.isTypeSupported(type)) throw new Error(`can't play ${type}`);
                sb = ms.addSourceBuffer(type);
                sb.mode = 'segments';
                sb.addEventListener('updateend', feed);
                sb.addEventListener('error', fail);
                pending.push(init);
                pendingBytes += init.length;
                head = [];
              } else {
                pending.push(value);
                pendingBytes += value.length;
                if (pendingBytes > MAX_PENDING) throw new Error('fell behind');
              }
              feed();
            }
            fail(); // the stream ended: Beni went, or the gateway restarted
          } catch {
            fail();
          }
        })();
      },
      { once: true },
    );
    // 'playing' = frames advancing; not started or stalled too long = failed
    let lastT = -1;
    let waited = 0;
    let started = false;
    const tick = setInterval(() => {
      if (dead) return;
      const t = video.currentTime;
      if (video.readyState >= 2 && t > lastT) {
        waited = 0;
        started = true;
        setState('playing');
        if (video.paused) void video.play().catch(() => undefined);
      } else if ((waited += 0.5) >= (started ? STALL_S : START_S)) {
        fail();
      }
      lastT = t;
    }, 500);
    return () => {
      dead = true;
      clearInterval(tick);
      ctrl.abort();
      video.removeAttribute('src');
      video.load();
      URL.revokeObjectURL(url);
      video.remove();
    };
  }, [enabled, attempt, className]);
  useEffect(() => {
    if (state !== 'failed' || !enabled) return;
    const t = setTimeout(() => setAttempt((n) => n + 1), RETRY_MS);
    return () => clearTimeout(t);
  }, [state, enabled]);
  return { host, state, hadFailure };
}
