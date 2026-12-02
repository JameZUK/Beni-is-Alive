// The live view on the Drive screen: go2rtc (WebRTC/MSE, native HEVC where the browser can) with MJPEG from the
// gateway as the fallback and refreshing stills as the last resort. People Beni's tracker sees are drawn on it
// (tap one to watch them). Moved out of screens/Pilot.tsx. `hud="min"` (Drive) keeps only the REC chip while
// recording: Drive's page bar already shows the battery.
import { useEffect, useMemo, useRef, useState } from 'react';
import { gatewayFetch } from '../../api';
import { apiBase } from '../../api/transport';
import { useBattery, useLinkQuality, useNow, useRecording, useStorage } from '../../hooks';
import { go2rtcWsUrl, loadGo2rtc, type RtcElement } from '../../lib/go2rtc';
import { hevcMseSupported, useMseVideo } from '../../lib/mseVideo';
import { MjpegImg } from '../MjpegImg';
import { onPhoneGateway } from '../../lib/native';
import { deriveTargets, findNumber, STREAM } from '../../lib/derive';
import { formatBytes, formatClock, formatKbps } from '../../lib/format';
import { loadPref, savePref } from '../../lib/prefs';
import { useStream } from '../../store';
import { Icon } from '../Icon';
import { TrackBoxes, type FollowCtl } from '../TrackHud';
import { BatteryGlyph, StatusDot } from '../ui';

/** go2rtc player (WebRTC/MSE, native HEVC where supported). Mounted imperatively into `host`. */
function useRtc(enabled: boolean) {
  const host = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<'off' | 'loading' | 'playing' | 'failed'>('off');
  const [kind, setKind] = useState('');
  useEffect(() => {
    if (!enabled) {
      setState('off');
      return;
    }
    let el: RtcElement | null = null;
    let cancelled = false;
    let poll: ReturnType<typeof setInterval> | undefined;
    let giveUp: ReturnType<typeof setTimeout> | undefined;
    setState('loading');
    void loadGo2rtc().then((ok) => {
      if (cancelled) return;
      if (!ok || !host.current) {
        setState('failed');
        return;
      }
      el = document.createElement('beni-rtc') as RtcElement;
      el.mode = 'webrtc,mse';
      el.media = 'video';
      (el as unknown as { visibilityCheck: boolean }).visibilityCheck = false;
      host.current.appendChild(el);
      el.src = go2rtcWsUrl();
      // "playing" only while frames keep coming: a stalled stream (Wi-Fi blip, go2rtc restart) must not
      // stay labelled LIVE over a frozen picture with the fallbacks switched off
      let lastT = -1;
      let still = 0;
      poll = setInterval(() => {
        const v = el?.video;
        if (!v || v.readyState < 2) return;
        if (v.currentTime !== lastT) {
          lastT = v.currentTime;
          still = 0;
          setState('playing');
          setKind(el?.pc ? 'WebRTC' : 'MSE');
        } else if (++still >= 6) {
          setState('failed'); // 3 s without a new frame: let MJPEG / stills take over until it moves again
        }
      }, 500);
      giveUp = setTimeout(() => {
        if (!(el?.video && el.video.readyState >= 2)) setState('failed');
      }, 10000);
    });
    return () => {
      cancelled = true;
      if (poll) clearInterval(poll);
      if (giveUp) clearTimeout(giveUp);
      el?.remove();
    };
  }, [enabled]);
  return { host, state, kind };
}

/** Live video: GET /api/video.mjpg (the gateway decodes Beni's HEVC stream with one long-running ffmpeg and serves
 *  MJPEG; an <img> plays it everywhere). Paused while the tab is hidden; if it fails (simulator, no ffmpeg) we
 *  fall back to stills and retry every 10 s. */
function useLiveVideo(enabled = true) {
  const [visible, setVisible] = useState(() => document.visibilityState === 'visible');
  const [failed, setFailed] = useState(false);
  const [live, setLive] = useState(false);
  const [fps, setFps] = useState<number | null>(null);
  const [nonce, setNonce] = useState(0);
  useEffect(() => {
    const f = () => setVisible(document.visibilityState === 'visible');
    document.addEventListener('visibilitychange', f);
    return () => document.removeEventListener('visibilitychange', f);
  }, []);
  useEffect(() => {
    if (!failed) return;
    const t = setTimeout(() => {
      setFailed(false);
      setNonce((n) => n + 1);
    }, 10000);
    return () => clearTimeout(t);
  }, [failed]);
  const src = visible && !failed && enabled ? `${apiBase()}/video.mjpg?v=${nonce}` : null;
  // <img> load events for multipart streams differ per browser: confirm frames from the gateway's counter.
  useEffect(() => {
    if (!src) return;
    let stop = false;
    const poll = async () => {
      try {
        const r = await gatewayFetch(`${apiBase()}/video/status`, { cache: 'no-store' });
        const j = (await r.json()) as { mjpeg?: { fps_out?: number; viewers?: number } };
        if (!stop) {
          setFps(j.mjpeg?.fps_out ?? null);
          const f = j.mjpeg?.fps_out;
          if ((f ?? 0) > 0) setLive(true);
          else if (f === 0) setLive(false); // the gateway sends no frames: not live, whatever <img> shows
        }
      } catch {
        /* keep trying */
      }
    };
    void poll();
    const t = setInterval(poll, 2000);
    return () => {
      stop = true;
      clearInterval(t);
    };
  }, [src]);
  return {
    src,
    live: live && !!src,
    fps,
    onLoad: () => setLive(true),
    onError: () => {
      setFailed(true);
      setLive(false);
    },
  };
}

/** Refreshing stills (GET /api/snapshot.jpg: newest decodable HEVC frame, or the simulator's test card): the
 *  fallback while live video is unavailable. One request at a time, ~1/s, only while visible. */
function useSnapshot(width: number, enabled = true) {
  const [url, setUrl] = useState<string | null>(null);
  const [info, setInfo] = useState<{ age?: number; mode?: string; error?: string }>({});
  useEffect(() => {
    let stop = false;
    let current: string | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      if (stop) return;
      if (enabled && document.visibilityState === 'visible') {
        try {
          const r = await gatewayFetch(`${apiBase()}/snapshot.jpg?width=${width}`, { cache: 'no-store' });
          if (r.ok && (r.headers.get('content-type') ?? '').startsWith('image/')) {
            const blob = await r.blob();
            if (stop) return;
            const u = URL.createObjectURL(blob);
            if (current) URL.revokeObjectURL(current);
            current = u;
            setUrl(u);
            setInfo({ age: Number(r.headers.get('x-beni-age-ms') ?? 0), mode: r.headers.get('x-beni-mode') ?? undefined });
          } else {
            setInfo({ error: `HTTP ${r.status}` });
          }
        } catch (e) {
          setInfo({ error: String(e) });
        }
      }
      if (!stop) timer = setTimeout(tick, 1000);
    };
    void tick();
    return () => {
      stop = true;
      if (timer) clearTimeout(timer);
      if (current) URL.revokeObjectURL(current);
    };
  }, [width, enabled]);
  return { url, info };
}

/** The tracker's people on the video, plus the follow controller that acts on them (screen-level, shared with the
 *  Follow tab). */
export function useTargets() {
  const targetsStream = useStream(STREAM.targets);
  const targets = useMemo(() => deriveTargets(targetsStream?.value), [targetsStream]);
  const now = useNow(1000);
  const fresh = !!targetsStream && now - targetsStream.ts < 3000;
  return { boxes: targets.boxes, fresh };
}

export function LiveView({ vertical, grid, ctl, hud = 'full' }: { vertical: boolean; grid: boolean; ctl: FollowCtl; hud?: 'full' | 'min' }) {
  const [engine, setEngine] = useState(() => loadPref('beni.video.engine', 'auto'));
  useEffect(() => savePref('beni.video.engine', engine), [engine]);
  const shown = document.visibilityState === 'visible';
  // On the phone's own gateway (away mode) there's no go2rtc: Beni's HEVC goes to the phone's hardware decoder
  // (MSE, lib/mseVideo.ts), with MJPEG only as the fallback (decoding on the phone in software costs ~a core).
  const phone = onPhoneGateway();
  const mseWanted = engine === 'auto' && shown && phone && hevcMseSupported();
  const mse = useMseVideo(mseWanted);
  const mseLive = mse.state === 'playing';
  const rtc = useRtc(engine === 'auto' && shown && !phone);
  const rtcLive = rtc.state === 'playing';
  const video = useLiveVideo(!rtcLive && !mseLive && !(mseWanted && !mse.hadFailure));
  const snap = useSnapshot(1280, !video.live && !rtcLive && !mseLive);
  const rec = useRecording();
  const bat = useBattery();
  const sto = useStorage();
  const q = useLinkQuality();
  const videoKbps = q.link?.ucp.video_kbps ?? 0;
  const cam = useStream(STREAM.camera);
  const perf = useStream(STREAM.perf);
  const eis = findNumber(cam?.value, [/^eis_?status$/i]);
  const rssi = findNumber(perf?.value, [/^rssi$/i]);
  const delay = findNumber(perf?.value, [/^video_?delay$/i]);
  const full = hud === 'full';
  return (
    <div className={`liveview ${vertical ? 'vertical' : ''} ${full ? '' : 'liveview-min'}`} aria-label="Live view">
      {!(mseLive || rtcLive || video.live) && <div className="liveview-noise" aria-hidden="true" />}
      <div ref={rtc.host} className="liveview-img" style={{ position: 'absolute', inset: 0, opacity: rtcLive ? 1 : 0, pointerEvents: 'none' }} />
      <div ref={mse.host} className="liveview-img" style={{ position: 'absolute', inset: 0, opacity: mseLive ? 1 : 0, pointerEvents: 'none' }} />
      {video.src && (
        <MjpegImg
          key={video.src}
          className="liveview-img"
          style={{ visibility: video.live ? 'visible' : 'hidden', position: video.live ? undefined : 'absolute' }}
          src={video.src}
          alt="Live video from Beni's camera"
          onLoad={video.onLoad}
          onError={video.onError}
        />
      )}
      {mseLive ? (
        <button type="button" className="liveview-still" style={{ cursor: 'pointer', border: 0 }} title="Beni's own HEVC, decoded by this phone's hardware. Tap for MJPEG." onClick={() => setEngine('mjpeg')}>
          LIVE · HEVC · phone decoder
        </button>
      ) : rtcLive ? (
        <button type="button" className="liveview-still" style={{ cursor: 'pointer', border: 0 }} title="go2rtc: native HEVC or H.264 over WebRTC/MSE. Tap for MJPEG." onClick={() => setEngine('mjpeg')}>
          LIVE · {rtc.kind}
        </button>
      ) : video.live ? (
        <button
          type="button"
          className="liveview-still"
          style={{ cursor: 'pointer', border: 0 }}
          title={phone ? (engine === 'mjpeg' ? 'MJPEG (decoded on this phone in software). Tap to use its hardware decoder.' : 'MJPEG while the hardware decoder starts / if it fails.') : engine === 'mjpeg' ? 'MJPEG (decoded on the gateway). Tap to try WebRTC.' : 'MJPEG while WebRTC connects / if it fails.'}
          onClick={() => setEngine(engine === 'mjpeg' ? 'auto' : 'mjpeg')}
        >
          LIVE · MJPEG{video.fps ? ` · ${Math.round(video.fps)} fps` : ''}
          {engine === 'auto' && rtc.state === 'loading' ? ' · WebRTC…' : engine === 'auto' && rtc.state === 'failed' ? ' · WebRTC failed' : ''}
        </button>
      ) : snap.url ? (
        <>
          <img className="liveview-img" src={snap.url} alt="Latest frame from Beni's camera" />
          <span className="liveview-still" title="Refreshing stills (~1/s) while live video is unavailable">
            {snap.info.mode === 'sim' ? 'SIM TEST CARD' : `STILL · ${snap.info.age ?? 0} ms`}
          </span>
        </>
      ) : (
        <div className="liveview-msg">
          <Icon name="pilot" size={34} />
          <strong>No picture yet</strong>
          <span className="small">{videoKbps > 0 ? `Beni is sending video (${formatKbps(videoKbps)}) — waiting for a keyframe.` : 'No video from Beni right now.'}</span>
        </div>
      )}
      {grid && (
        <svg className="liveview-grid" viewBox="0 0 3 3" preserveAspectRatio="none" aria-hidden="true">
          <path d="M1 0V3M2 0V3M0 1H3M0 2H3" stroke="rgba(255,255,255,.35)" strokeWidth="0.008" />
        </svg>
      )}
      <TrackBoxes ctl={ctl} />
      {full && (
        <>
          <div className="hud hud-tl">
            {rec.recording ? (
              <span className="hud-chip rec">
                <StatusDot kind="rec" /> {rec.elapsedS !== undefined ? formatClock(rec.elapsedS) : 'REC'}
              </span>
            ) : (
              <span className="hud-chip">STBY</span>
            )}
            {rec.width && rec.height ? (
              <span className="hud-chip">
                {rec.width}×{rec.height}
                {rec.fps ? ` · ${rec.fps}` : ''}
              </span>
            ) : null}
          </div>
          <div className="hud hud-tr">
            {sto.free !== undefined && (
              <span className="hud-chip">
                <Icon name="storage" size={14} /> {formatBytes(sto.free, 0)}
              </span>
            )}
            <span className="hud-chip">
              <BatteryGlyph percent={bat.percent} charging={bat.charging} /> {bat.percent !== undefined ? `${Math.round(bat.percent)}%` : '—'}
            </span>
          </div>
          <div className="hud hud-br">
            {rssi !== undefined && (
              <span className="hud-chip" title="Beni Wi-Fi RSSI (vt/perf_data)">
                <Icon name="wifi" size={14} /> {rssi} dBm
              </span>
            )}
            {delay !== undefined && (
              <span className="hud-chip" title="Video delay (vt/perf_data)">
                {delay} ms
              </span>
            )}
          </div>
        </>
      )}
      {!full && rec.recording && (
        <div className="hud hud-tr">
          <span className="hud-chip rec">
            <StatusDot kind="rec" /> REC{rec.elapsedS !== undefined ? ` ${formatClock(rec.elapsedS)}` : ''}
          </span>
        </div>
      )}
      <div className="hud hud-bl">
        {ctl.fresh && ctl.boxes.length > 0 && (
          <span className="hud-chip">
            <Icon name="tracking" size={14} /> {ctl.boxes.length}
          </span>
        )}
        {full && eis !== undefined && <span className="hud-chip">EIS {eis ? 'on' : 'off'}</span>}
      </div>
    </div>
  );
}
