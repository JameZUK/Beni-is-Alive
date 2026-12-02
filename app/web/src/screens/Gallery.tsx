// Gallery: Beni's videos, straight from its local media server (gateway beni/gallery.py, HTTPS :8084, no
// cloud). A toolbar that stays put (which days, how many, storage, refresh), clips grouped by day in a grid that
// uses the width, and a full-screen viewer: the 720p preview with the full recording's sound added by the gateway
// (HEVC where the browser can, otherwise the gateway's H.264 copy), stepping through clips, downloading the 4K
// original and deleting (with confirmation). Its details and the delete question open over the picture, so the
// buttons never move. Storage, the media catalogue, snapshots and storage operations are in a sheet.
import { createPortal } from 'react-dom';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { apiBase } from '../api/transport';
import { gatewayFetch } from '../api';
import { BeniFace } from '../components/BeniFace';
import { Outcome, useCommand } from '../components/Command';
import { Icon } from '../components/Icon';
import { JsonView } from '../components/JsonView';
import { Sheet } from '../components/Sheet';
import { Card, KV, Meter } from '../components/ui';
import { useNow, useRecording, useStorage } from '../hooks';
import { build, CMD, STORAGE_OPS } from '../lib/commands';
import { findNumber, STREAM } from '../lib/derive';
import { playEarcon } from '../lib/earcons';
import { formatBytes, formatTime, timeAgo } from '../lib/format';
import { toast, useApp, useStream } from '../store';

interface Rec {
  session_id: string;
  started_at: number;
  duration_ms: number;
  status: string;
  video: {
    id: number;
    file_name: string;
    file_size: number;
    width?: number;
    height?: number;
    fps?: number;
  } | null;
  preview_id: number | null;
  thumb_id: number | null;
  files?: {
    id: number;
    file_name: string;
    file_type: string;
    file_size: number;
  }[];
}

type Range = 'all' | 'today' | 'week';

function fmtDur(ms?: number): string {
  if (!ms) return '0:00';
  const s = Math.round(ms / 1000);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}` : `${m}:${String(s % 60).padStart(2, '0')}`;
}

function totalDur(ms: number): string {
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m} min ${s % 60} s` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

function quality(v: Rec['video']): string | undefined {
  if (!v?.height) return undefined;
  const p = v.height >= 2160 ? '4K' : v.height >= 1440 ? '2.7K' : v.height >= 1080 ? '1080p' : `${v.height}p`;
  return v.fps ? `${p}${Math.round(v.fps)}` : p;
}

function dayKey(ts: number): string {
  const d = new Date(ts);
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

function dayLabel(ts: number): string {
  const d = new Date(ts);
  const today = new Date();
  const y = new Date();
  y.setDate(today.getDate() - 1);
  if (dayKey(ts) === dayKey(today.getTime())) return 'Today';
  if (dayKey(ts) === dayKey(y.getTime())) return 'Yesterday';
  return d.toLocaleDateString(undefined, {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    ...(d.getFullYear() !== today.getFullYear() ? { year: 'numeric' } : {}),
  });
}

function clockOf(ts: number): string {
  return new Date(ts).toLocaleTimeString(undefined, {
    hour: '2-digit',
    minute: '2-digit',
  });
}

const media = (id: number, dl = false) => `${apiBase()}/gallery/files/${id}/content${dl ? '?download=1' : ''}`;
const thumb = (id: number) => `${apiBase()}/gallery/files/${id}/thumb`;
// Beni records the 720p preview without sound: the gateway adds the full recording's soundtrack (`audio` = its id)
const h264 = (id: number, audio?: number) => `${apiBase()}/gallery/files/${id}/h264${audio ? `?audio=${audio}` : ''}`;
const play = (id: number, audio?: number) => (audio ? `${apiBase()}/gallery/files/${id}/play?audio=${audio}` : media(id));

/** Can this browser play HEVC in MP4 (Safari, some Chromes)? Firefox can't: it gets the H.264 copy. */
function canHevc(): boolean {
  try {
    const v = document.createElement('video');
    return !!(v.canPlayType('video/mp4; codecs="hvc1.1.6.L93.B0"') || v.canPlayType('video/mp4; codecs="hvc1"'));
  } catch {
    return false;
  }
}

// ---- viewer ---------------------------------------------------------------------------------------

function Viewer({
  items,
  index,
  onIndex,
  onClose,
  onDeleted,
  mock,
}: {
  items: Rec[];
  index: number;
  onIndex: (i: number) => void;
  onClose: () => void;
  onDeleted: (sid: string) => void;
  mock: boolean;
}) {
  const r = items[index];
  const [useH264, setUseH264] = useState(() => !canHevc());
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [info, setInfo] = useState(false);
  const touch = useRef<number | null>(null);
  const [waiting, setWaiting] = useState(false); // the gateway is still adding the sound (first play only)
  useEffect(() => {
    setConfirming(false);
    setUseH264(!canHevc());
  }, [index]);
  const step = useCallback((d: number) => onIndex(Math.max(0, Math.min(items.length - 1, index + d))), [index, items.length, onIndex]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
      else if (e.key === 'ArrowLeft') step(-1);
      else if (e.key === 'ArrowRight') step(1);
    };
    window.addEventListener('keydown', onKey);
    document.body.style.overflow = 'hidden';
    return () => {
      window.removeEventListener('keydown', onKey);
      document.body.style.overflow = '';
    };
  }, [onClose, step]);
  if (!r) return null;
  const src = r.preview_id === null ? null : useH264 ? h264(r.preview_id, r.video?.id) : play(r.preview_id, r.video?.id);
  const addsSound = !!src && src.includes('audio=');
  const remove = async () => {
    setDeleting(true);
    try {
      const res = await gatewayFetch(`${apiBase()}/gallery/sessions/${encodeURIComponent(r.session_id)}?confirm=delete`, { method: 'DELETE' });
      const j = (await res.json().catch(() => ({}))) as { detail?: string };
      if (!res.ok) throw new Error(j.detail ?? `HTTP ${res.status}`);
      toast('ok', 'Deleted from Beni', `${dayLabel(r.started_at)}, ${clockOf(r.started_at)}`);
      onDeleted(r.session_id);
    } catch (e) {
      toast('error', 'Couldn’t delete that clip', (e as Error).message);
      playEarcon('error');
    }
    setDeleting(false);
    setConfirming(false);
  };
  return createPortal(
    <div className="viewer" role="dialog" aria-modal="true" aria-label={`Video from ${dayLabel(r.started_at)} at ${clockOf(r.started_at)}`}>
      <div className="viewer-top">
        <button type="button" className="viewer-btn" onClick={onClose} aria-label="Close">
          <Icon name="x" />
        </button>
        <div className="viewer-title">
          <strong>
            {dayLabel(r.started_at)}, {clockOf(r.started_at)}
          </strong>
          <span>
            {index + 1} of {items.length}
          </span>
        </div>
        <button type="button" className={`viewer-btn ${info ? 'on' : ''}`} onClick={() => setInfo(!info)} aria-pressed={info} aria-label="Details">
          <Icon name="info" />
        </button>
      </div>
      <div
        className="viewer-stage"
        onTouchStart={(e) => (touch.current = e.touches[0].clientX)}
        onTouchEnd={(e) => {
          if (touch.current === null) return;
          const dx = e.changedTouches[0].clientX - touch.current;
          touch.current = null;
          if (Math.abs(dx) > 60) step(dx < 0 ? 1 : -1);
        }}
      >
        <button type="button" className="viewer-nav prev" onClick={() => step(-1)} disabled={index === 0} aria-label="Previous video">
          <Icon name="chevronLeft" size={28} />
        </button>
        {mock || !src ? (
          <div className="viewer-placeholder" style={{ background: tileGradient(r.session_id) }}>
            <Icon name="play" size={48} />
            <span>{mock ? 'Preview plays here with a real Beni' : 'No preview for this clip'}</span>
          </div>
        ) : (
          <video
            key={src}
            className="viewer-video"
            src={src}
            onLoadStart={() => setWaiting(true)}
            onLoadedData={() => setWaiting(false)}
            poster={r.thumb_id !== null ? thumb(r.thumb_id) : undefined}
            controls
            autoPlay
            playsInline
            onError={() => {
              setWaiting(false);
              if (!useH264) setUseH264(true); // HEVC failed here after all: switch to the gateway's H.264 copy
            }}
          />
        )}
        <button type="button" className="viewer-nav next" onClick={() => step(1)} disabled={index >= items.length - 1} aria-label="Next video">
          <Icon name="chevronRight" size={28} />
        </button>
      </div>
      <div className="viewer-bar">
        <div className="viewer-meta">
          <span className="vchip">
            <Icon name="history" size={14} /> {fmtDur(r.duration_ms)}
          </span>
          {quality(r.video) && <span className="vchip">{quality(r.video)}</span>}
          {r.video && <span className="vchip">{formatBytes(r.video.file_size, 0)}</span>}
          {waiting && addsSound && (
            <span className="vchip soft" title="Beni records the preview without sound: the gateway adds the sound from the full recording, once">
              Adding sound…
            </span>
          )}
          {useH264 && (
            <span className="vchip soft" title="This browser can’t play HEVC: the gateway converts the preview to H.264 (the first play takes a moment)">
              H.264 copy
            </span>
          )}
        </div>
        <div className="viewer-actions">
          {r.video && (
            <a className="btn primary" href={media(r.video.id, true)} download>
              <Icon name="download" size={18} /> Download {quality(r.video) ?? 'original'}
            </a>
          )}
          {r.preview_id !== null && (
            <a className="btn" href={media(r.preview_id, true)} download>
              <Icon name="download" size={18} /> Preview
            </a>
          )}
          <span className="viewer-del">
            <button type="button" className="btn danger" aria-expanded={confirming} onClick={() => setConfirming(!confirming)}>
              <Icon name="trash" size={18} /> Delete
            </button>
            {confirming && (
              <span className="viewer-confirm" role="alertdialog" aria-label="Delete this video?">
                <span>Delete this video from Beni? It can’t be undone.</span>
                <span className="row" style={{ gap: 8 }}>
                  <button type="button" className="btn danger solid small" onClick={() => void remove()} disabled={deleting}>
                    {deleting ? 'Deleting…' : 'Delete'}
                  </button>
                  <button type="button" className="btn small" onClick={() => setConfirming(false)}>
                    Keep it
                  </button>
                </span>
              </span>
            )}
          </span>
        </div>
      </div>
      {info && (
        <div className="viewer-info" role="region" aria-label="Details">
          <KV
            items={[
              ['Recorded', formatTime(r.started_at)],
              ['Session', <code key="s">{r.session_id}</code>],
              ['Original', r.video ? `${r.video.file_name} · ${r.video.width}×${r.video.height} @ ${r.video.fps} fps · ${formatBytes(r.video.file_size, 1)}` : '—'],
              ...(r.files ?? [])
                .filter((f) => f.file_type !== 'video')
                .map(
                  (f) =>
                    [f.file_type === 'lrv' ? 'Preview' : f.file_type === 'thumbnail' ? 'Thumbnail' : f.file_type, `${f.file_name} · ${formatBytes(f.file_size, 1)}`] as [
                      string,
                      string,
                    ],
                ),
              ['Status', r.status],
            ]}
          />
        </div>
      )}
    </div>,
    document.body,
  );
}

/** A soft, deterministic gradient per clip (placeholder while the thumbnail loads, and in mock mode). */
function tileGradient(seed: string): string {
  let x = 2166136261; // FNV-1a: well-spread hues even for near-identical ids
  for (const c of seed) x = Math.imul(x ^ c.charCodeAt(0), 16777619) >>> 0;
  const h = x % 360;
  return `linear-gradient(135deg, hsl(${h} 55% 62%), hsl(${(h + 40) % 360} 60% 48%))`;
}

// ---- library --------------------------------------------------------------------------------------

function ClipCard({ r, i, onOpen, mock }: { r: Rec; i: number; onOpen: () => void; mock: boolean }) {
  const [loaded, setLoaded] = useState(false);
  return (
    <button
      type="button"
      className="clip"
      onClick={onOpen}
      style={{ animationDelay: `${Math.min(i, 12) * 35}ms` }}
      aria-label={`Play the video from ${clockOf(r.started_at)}, ${fmtDur(r.duration_ms)}`}
    >
      <span className="clip-thumb" style={{ background: tileGradient(r.session_id) }}>
        {r.thumb_id !== null && !mock && <img src={thumb(r.thumb_id)} alt="" loading="lazy" onLoad={() => setLoaded(true)} style={{ opacity: loaded ? 1 : 0 }} />}
        <span className="clip-play" aria-hidden>
          <Icon name="play" size={22} />
        </span>
        {quality(r.video) && <span className="clip-q">{quality(r.video)}</span>}
        <span className="clip-dur">{fmtDur(r.duration_ms)}</span>
      </span>
      <span className="clip-meta">
        <span className="clip-time">{clockOf(r.started_at)}</span>
        {r.video && <span className="clip-size">{formatBytes(r.video.file_size, 0)}</span>}
      </span>
    </button>
  );
}

function EmptyLibrary() {
  const rec = useRecording();
  const record = useCommand(CMD.record);
  return (
    <div className="gallery-empty">
      <BeniFace mood="awake" size={120} />
      <h3>No videos yet</h3>
      <p>Ask Beni to record something, or start a recording here.</p>
      <button
        type="button"
        className="btn primary big"
        disabled={record.noSchema}
        onClick={() =>
          record.run((f) => build.record(f, !rec.recording), {
            label: rec.recording ? 'Stop recording' : 'Start recording',
          })
        }
      >
        <Icon name={rec.recording ? 'stop' : 'record'} size={20} /> {rec.recording ? 'Stop recording' : 'Record a video'}
      </button>
    </div>
  );
}

function Library({ onStorage }: { onStorage: () => void }) {
  const mock = useApp((s) => s.mock);
  const ready = useApp((s) => s.link?.state === 'ready');
  const sto = useStorage();
  const [items, setItems] = useState<Rec[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [more, setMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [range, setRange] = useState<Range>('all');
  // the open clip by its session id, not its position: a new recording (or a reload of the first page)
  // shifts the list, which used to swap the video under the viewer or close it
  const [openId, setOpenId] = useState<string | null>(null);
  const load = useCallback(async (cur: string | null) => {
    setError(null);
    setLoading(true);
    try {
      const r = await gatewayFetch(`${apiBase()}/gallery/recordings?limit=30${cur ? `&cursor=${encodeURIComponent(cur)}` : ''}`, { cache: 'no-store' });
      const j = (await r.json()) as {
        items?: Rec[];
        next_cursor?: string;
        has_more?: boolean;
        detail?: string;
      };
      if (!r.ok) throw new Error(j.detail ?? `HTTP ${r.status}`);
      setItems((old) => (cur && old ? [...old, ...(j.items ?? [])] : (j.items ?? [])));
      setCursor(j.next_cursor ?? null);
      setMore(!!j.has_more);
    } catch (e) {
      setError((e as Error).message);
    }
    setLoading(false);
  }, []);
  useEffect(() => void load(null), [load]);
  // a finished recording shows up without a manual refresh
  const catalog = useStream(STREAM.media);
  useEffect(() => {
    if (catalog?.ts) void load(null);
  }, [catalog?.ts, load]);

  const shown = useMemo(() => {
    const now = Date.now();
    const list = [...(items ?? [])].sort((a, b) => b.started_at - a.started_at);
    if (range === 'today') return list.filter((r) => dayKey(r.started_at) === dayKey(now));
    if (range === 'week') return list.filter((r) => now - r.started_at < 7 * 86400000);
    return list;
  }, [items, range]);
  const openIndex = openId === null ? -1 : shown.findIndex((x) => x.session_id === openId);
  const groups = useMemo(() => {
    const out: {
      key: string;
      label: string;
      items: { r: Rec; i: number }[];
    }[] = [];
    shown.forEach((r, i) => {
      const k = dayKey(r.started_at);
      let g = out.find((x) => x.key === k);
      if (!g) out.push((g = { key: k, label: dayLabel(r.started_at), items: [] }));
      g.items.push({ r, i });
    });
    return out;
  }, [shown]);
  const total = (items ?? []).reduce((a, r) => a + (r.duration_ms || 0), 0);

  const empty = !!items && items.length === 0;
  return (
    <section className="gallery" aria-label="Videos">
      <div className="g-bar" role="toolbar" aria-label="Videos">
        <div className="seg g-range" role="radiogroup" aria-label="Show">
          {(
            [
              ['all', 'All'],
              ['today', 'Today'],
              ['week', 'Week'],
            ] as [Range, string][]
          ).map(([k, label]) => (
            <button key={k} type="button" role="radio" aria-checked={range === k} aria-label={k === 'week' ? 'This week' : label} className={`seg-btn ${range === k ? 'on' : ''}`} disabled={!items || empty} onClick={() => setRange(k)}>
              {label}
            </button>
          ))}
        </div>
        <span className="g-count" aria-live="polite">
          {items ? (items.length ? `${items.length}${more ? '+' : ''} clip${items.length === 1 ? '' : 's'} · ${totalDur(total)}` : 'Nothing yet') : loading ? 'Looking on Beni…' : ''}
        </span>
        <button type="button" className="g-sto" onClick={onStorage} title="Storage on Beni, and what’s behind the scenes">
          <Icon name="storage" size={16} /> {sto.free !== undefined ? formatBytes(sto.free, 0) : 'Storage'}
          <span className="g-sto-free">{sto.free !== undefined ? 'free' : ''}</span>
        </button>
        <button type="button" className="icon-btn filled" onClick={() => void load(null)} aria-label="Refresh" disabled={loading}>
          <Icon name="refresh" size={20} className={loading ? 'spin' : undefined} />
        </button>
      </div>

      {error ? (
        <div className="gallery-empty">
          <BeniFace mood="sleepy" size={96} />
          <h3>{ready ? 'Couldn’t read Beni’s videos' : 'Beni isn’t connected'}</h3>
          <p>{ready ? error : 'Its videos can be listed once it’s back.'}</p>
          <button type="button" className="btn" onClick={() => void load(null)} disabled={loading}>
            <Icon name="refresh" size={18} /> Try again
          </button>
        </div>
      ) : items === null ? (
        <div className="clips">
          {Array.from({ length: 8 }, (_, i) => (
            <span key={i} className="clip skeleton" />
          ))}
        </div>
      ) : empty ? (
        <EmptyLibrary />
      ) : (
        <>
          {groups.length === 0 && <p className="small dim">No videos in this range.</p>}
          {groups.map((g) => (
            <div key={g.key} className="day">
              <h3 className="day-title">
                {g.label} <span>{g.items.length}</span>
              </h3>
              <div className="clips">
                {g.items.map(({ r, i }) => (
                  <ClipCard key={r.session_id} r={r} i={i} mock={mock} onOpen={() => setOpenId(r.session_id)} />
                ))}
              </div>
            </div>
          ))}
          {more && (
            <button type="button" className="btn block" onClick={() => void load(cursor)} disabled={loading}>
              {loading ? 'Loading…' : 'Show older videos'}
            </button>
          )}
        </>
      )}

      {openIndex >= 0 && (
        <Viewer
          items={shown}
          index={openIndex}
          onIndex={(i) => setOpenId(shown[i]?.session_id ?? null)}
          onClose={() => setOpenId(null)}
          mock={mock}
          onDeleted={(sid) => {
            const k = shown.findIndex((x) => x.session_id === sid);
            const next = shown[k + 1] ?? shown[k - 1];
            setItems((old) => (old ?? []).filter((x) => x.session_id !== sid));
            setOpenId(next && next.session_id !== sid ? next.session_id : null);
          }}
        />
      )}
    </section>
  );
}

// ---- storage & behind the scenes ------------------------------------------------------------------

function StorageCard() {
  const sto = useStorage();
  const v = sto.stream?.value;
  const now = useNow(5000);
  const kib = (n?: number) => (n === undefined ? undefined : n * 1024); // Beni reports KiB
  const internalTotal = findNumber(v, [/^internal_?total/i]);
  const internalUsed = findNumber(v, [/^internal_?used/i]);
  const pct = sto.total ? ((sto.used ?? 0) / sto.total) * 100 : undefined;
  return (
    <Card title={sto.sd ? 'SD card' : 'Storage'} sub={sto.stream ? `Updated ${timeAgo(sto.stream.ts, now)}` : 'No storage status yet'}>
      <div className="storage-big">
        <span className="big-num">{sto.free !== undefined ? formatBytes(sto.free, 1) : '—'}</span>
        <span className="dim small">
          free
          {sto.total !== undefined ? ` of ${formatBytes(sto.total, 1)}` : ''}
        </span>
      </div>
      <Meter value={pct} label="Storage used" kind={pct !== undefined && pct > 90 ? 'danger' : pct !== undefined && pct > 75 ? 'warn' : 'ok'} />
      <div style={{ marginTop: 16 }}>
        <KV
          items={[
            ['Card', sto.present === undefined ? (findNumber(v, [/^sd_?status$/i]) ?? '—') : sto.present ? 'Present' : 'Not inserted'],
            ['Internal', internalTotal !== undefined ? `${formatBytes(kib(internalUsed), 1)} used of ${formatBytes(kib(internalTotal), 1)}` : '—'],
            ['Transfer speed', findNumber(v, [/transfer_?speed/i]) ?? '—'],
            ['File system', findNumber(v, [/fs_?type/i]) ?? '—'],
            ['USB mass storage', findNumber(v, [/msd_?active/i]) ? 'Active' : '—'],
          ]}
        />
      </div>
      <details className="details-plain">
        <summary>Raw storage status</summary>
        <JsonView value={v} />
      </details>
    </Card>
  );
}

function CatalogCard() {
  const s = useStream(STREAM.media);
  const hist = useApp((st) => st.streamHistory[STREAM.media]);
  const now = useNow(5000);
  const changes = (hist ?? []).slice(-10).reverse();
  return (
    <Card title="Media catalogue" sub={s?.value ? `Revision ${findNumber(s.value, [/^revision$/i]) ?? '—'} · ${s.count} change(s)` : 'Waiting for media/catalog_changed'}>
      {changes.length === 0 ? (
        <p className="small dim">No catalogue changes seen in this session. Recording a clip makes Beni publish one.</p>
      ) : (
        <ul className="list">
          {changes.map((c, i) => (
            <li key={`${c.ts}-${i}`} className="row" style={{ padding: '10px 0' }}>
              <Icon name="gallery" size={18} />
              <div className="grow small">
                Revision {String(findNumber(c.value, [/^revision$/i]) ?? '?')} · reason {String(findNumber(c.value, [/change_?reason/i]) ?? '?')} · storage{' '}
                {String(findNumber(c.value, [/storage_?kind/i]) ?? '?')}
              </div>
              <time className="xs faint" dateTime={new Date(c.ts).toISOString()} title={formatTime(c.ts)}>
                {timeAgo(c.ts, now)}
              </time>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function SnapshotsCard() {
  const hist = useApp((st) => st.streamHistory[STREAM.snapback]);
  const items = (hist ?? []).slice(-6).reverse();
  return (
    <Card title="Snapshots" sub="status/snapback/ready">
      {items.length === 0 ? (
        <p className="small dim">No snapshots announced yet.</p>
      ) : (
        <ul className="list">
          {items.map((c, i) => (
            <li key={`${c.ts}-${i}`} className="small" style={{ padding: '8px 0' }}>
              {formatTime(c.ts, false)} · <code>{JSON.stringify(c.value).slice(0, 80)}</code>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function StorageOps() {
  const c = useCommand(CMD.storageOp);
  const [op, setOp] = useState(1);
  return (
    <Card
      title="Storage operations"
      className="danger"
      sub="storage/op — 0/1 choose where recordings go; 2/3 FORMAT and erase everything on that medium. Always asks you to confirm."
    >
      <div className="row wrap">
        <label className="row small" style={{ gap: 8 }}>
          Operation
          <select className="input" value={op} onChange={(e) => setOp(Number(e.target.value))}>
            {STORAGE_OPS.map((o) => (
              <option key={o.id} value={o.id}>
                {o.id} · {o.label}
                {o.destructive ? ' (erases data)' : ''}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="btn danger"
          disabled={c.busy || c.missing || c.noSchema}
          onClick={() =>
            c.run((f) => ({ [f[0]?.name ?? 'operationType']: op }), {
              label: STORAGE_OPS.find((o) => o.id === op)?.label ?? `Storage operation ${op}`,
            })
          }
        >
          <Icon name="trash" size={18} /> Run
        </button>
      </div>
      <Outcome r={c.last} />
    </Card>
  );
}

export default function Gallery() {
  const [storage, setStorage] = useState(false);
  return (
    <div className="gallery-page">
      <Library onStorage={() => setStorage(true)} />
      {storage && (
        <Sheet title="Storage" onClose={() => setStorage(false)}>
          <div className="stack">
            <StorageCard />
            <h3 className="home-h">Behind the scenes</h3>
            <CatalogCard />
            <SnapshotsCard />
            <StorageOps />
          </div>
        </Sheet>
      )}
    </div>
  );
}
