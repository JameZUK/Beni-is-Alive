// Drive, in the same frame as every tab (design/beni-mock "All five tabs", approved 2026-11-23): the app's page bar
// (Beni's drive state as its status line, the drive's messages behind its message chip) and the app's tab bar or
// rail. Inside: the live picture as a card, the tools as a chip row under it, then the tiles (Tricks, Record, Speak,
// Mute), Sit + Stand up, and the two sticks with the gear. A tool takes the picture's place (the picture drops to a
// picture-in-picture; tap it to come back), except on a sideways iPad where it docks on the right. The controls
// sit in fixed places whatever the state (Stand up / STOP / Resume is one button). Four layouts:
//   upright phone / iPad   picture / tool chips / tiles / Sit + Stand up / sticks with the gear between them
//   sideways phone         Stand up, Sit, drive stick | picture + tool chips | tiles, gear, camera stick
//   sideways iPad          picture, chips and controls on the left, the open tool docked on the right
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { CamStick, DriveStick, GearPicker, MuteQuick, PrimaryButton, QuickBtn, RecordQuick, SitButton, TalkQuick, TricksPopover, useDriveCtl, useRecordToggle, type DriveCtl } from '../components/drive/DriveControls';
import { orientationOf } from '../components/drive/CameraTools';
import { LiveView, useTargets } from '../components/drive/LiveView';
import { DriveMsgChip, useDriveMessages, useDriveSub, useNavStatus } from '../components/drive/StatusStrip';
import { TOOL_TABS, ToolPanel, type ToolTab } from '../components/drive/ToolPanel';
import { Icon } from '../components/Icon';
import { PageBar } from '../components/PageBar';
import { useFollowCtl } from '../components/TrackHud';
import { useRecording } from '../hooks';
import { driveSession } from '../lib/driveSession';
import { loadPref, savePref } from '../lib/prefs';
import { useApp } from '../store';

type Layout = 'phone-land' | 'phone-port' | 'tab-land' | 'tab-port';

function useViewport() {
  const [vp, setVp] = useState(() => ({ w: window.innerWidth, h: window.innerHeight }));
  useEffect(() => {
    const f = () => setVp({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener('resize', f);
    window.addEventListener('orientationchange', f);
    return () => {
      window.removeEventListener('resize', f);
      window.removeEventListener('orientationchange', f);
    };
  }, []);
  return vp;
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, Math.round(v)));

function layoutOf(w: number, h: number): Layout {
  if (w > h) return h < 600 ? 'phone-land' : 'tab-land';
  return w < 600 ? 'phone-port' : 'tab-port';
}

/** Stick size from the space Drive actually has (between the bars, beside the rail). Upright: two sticks and the
 *  gear across the width, and the fixed rows (chips, tiles, Sit + Stand up) leave the picture at least ~150 px. */
function stickFor(layout: Layout, cw: number, ch: number): number {
  switch (layout) {
    case 'phone-port':
      return clamp(Math.min((cw - 32 - 72) / 2, ch - 350), 96, 168);
    case 'tab-port':
      return clamp(Math.min(cw * 0.24, ch - 560), 140, 210);
    case 'phone-land':
      return clamp(Math.min(ch - 166, cw * 0.2), 96, 160);
    case 'tab-land':
      return clamp(ch * 0.26, 140, 210);
  }
}

/** The size of Drive's own box (it sits between the page bar and the tab bar, or beside the rail). */
function useBox(ref: React.RefObject<HTMLElement | null>) {
  const [box, setBox] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const fit = () => setBox({ w: el.clientWidth, h: el.clientHeight });
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return box;
}

const TAB_IDS = TOOL_TABS.map((t) => t.id);
const hasMouse = () => typeof matchMedia === 'function' && matchMedia('(hover: hover) and (pointer: fine)').matches;

/** The keyboard: W A S D drive (Shift = full speed), arrows move the head, Space = STOP, Enter = Resume, hold Enter
 *  2 s = Stand up, R = record, 1–8 = open / close a tool, Esc closes. Only while this page drives (STOP always).
 *  Ignored while typing, and while an on-screen stick has focus (it reads the arrows itself). */
function useDriveKeys(c: DriveCtl, on: { tab: (t: ToolTab) => void; esc: () => void; record: () => void }) {
  const ref = useRef({ c, on });
  ref.current = { c, on };
  useEffect(() => {
    const held = new Set<string>();
    let standTimer: ReturnType<typeof setTimeout> | undefined;
    const skip = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return true;
      const t = e.target as HTMLElement | null;
      return !!t?.closest?.('input, textarea, select, [contenteditable="true"], .joystick');
    };
    const drive = (shift: boolean) => {
      const sp = shift ? 1 : 0.6;
      const f = (held.has('KeyW') ? 1 : 0) - (held.has('KeyS') ? 1 : 0);
      const t = (held.has('KeyD') ? 1 : 0) - (held.has('KeyA') ? 1 : 0);
      driveSession.setAxes({ forward: f * sp, turn: t * sp });
    };
    const look = () => {
      const p = (held.has('ArrowRight') ? 1 : 0) - (held.has('ArrowLeft') ? 1 : 0);
      const q = (held.has('ArrowUp') ? 1 : 0) - (held.has('ArrowDown') ? 1 : 0);
      driveSession.setAxes({ pan: p * 0.7, pitch: q * 0.7 });
    };
    const DRIVE = ['KeyW', 'KeyA', 'KeyS', 'KeyD'];
    const LOOK = ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'];
    const down = (e: KeyboardEvent) => {
      if (skip(e)) return;
      const { c, on } = ref.current;
      if (DRIVE.includes(e.code) || LOOK.includes(e.code)) {
        if (!c.canDrive) return;
        e.preventDefault();
        held.add(e.code);
        if (DRIVE.includes(e.code)) drive(e.shiftKey);
        else look();
        return;
      }
      if (e.code === 'Space') {
        if (!c.armed) return;
        e.preventDefault();
        if (!e.repeat) void c.stop();
        return;
      }
      if (e.repeat) return;
      const onButton = !!(e.target as HTMLElement | null)?.closest?.('button, a, [role="tab"], [role="radio"]');
      if (e.key === 'Enter' && !onButton) {
        if (c.paused) void c.resume();
        else if (!c.standing && c.ready) standTimer = setTimeout(() => void ref.current.c.stand(), 2000);
        return;
      }
      if (e.key === 'Escape') return on.esc();
      if (e.key === 'r' || e.key === 'R') return on.record();
      const n = Number(e.key);
      if (n >= 1 && n <= TAB_IDS.length) on.tab(TAB_IDS[n - 1]);
    };
    const up = (e: KeyboardEvent) => {
      if (e.key === 'Enter') clearTimeout(standTimer);
      if (e.code.startsWith('Shift') && [...held].some((k) => DRIVE.includes(k))) drive(false);
      if (!held.delete(e.code)) return;
      if (DRIVE.includes(e.code)) drive(e.shiftKey);
      else look();
    };
    const blur = () => {
      held.clear();
      clearTimeout(standTimer);
    };
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    window.addEventListener('blur', blur);
    return () => {
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
      window.removeEventListener('blur', blur);
      clearTimeout(standTimer);
    };
  }, []);
}

function fullscreenToggle() {
  return async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else {
        await document.documentElement.requestFullscreen();
        const o = screen.orientation as ScreenOrientation & { lock?: (o: string) => Promise<void> };
        await o.lock?.('landscape').catch(() => undefined);
      }
    } catch {
      /* not supported (iPhone Safari) */
    }
  };
}

export default function Pilot() {
  const c = useDriveCtl();
  const { boxes, fresh } = useTargets();
  const follow = useFollowCtl(boxes, fresh);
  const nav = useNavStatus();
  const msgs = useDriveMessages(c, follow, nav);
  const sub = useDriveSub(c);
  const rec = useRecordToggle();
  const recInfo = useRecording();
  const device = useApp((s) => s.device);
  const mode = device?.capabilities?.video_modes?.find((m) => m.id === recInfo.modeId);
  const vertical = mode ? orientationOf(mode) === 'vertical' : false;

  const { w, h } = useViewport();
  const layout = layoutOf(w, h);
  const ref = useRef<HTMLDivElement>(null);
  const box = useBox(ref);
  const stick = box.w ? stickFor(layout, box.w, box.h) : 132;
  // closed by default; Home's Follow me / Sounds tiles open Drive on a tool by setting this pref
  const [tool, setTool] = useState<ToolTab | null>(() => {
    const t = loadPref<string>('beni.drive.tool', '');
    return (TAB_IDS as string[]).includes(t) ? (t as ToolTab) : null;
  });
  useEffect(() => savePref('beni.drive.tool', tool ?? ''), [tool]);
  const [last, setLast] = useState<ToolTab>(tool ?? 'drive'); // the panel keeps its tab while closed
  const [grid, setGrid] = useState(() => loadPref('beni.pilot.grid', false));
  useEffect(() => savePref('beni.pilot.grid', grid), [grid]);
  const [tricks, setTricks] = useState(false);
  const [fsOk] = useState(() => !!document.fullscreenEnabled && !matchMedia('(display-mode: fullscreen)').matches);
  const [keys] = useState(hasMouse);

  const pick = (t: ToolTab) => {
    setTricks(false);
    setLast(t);
    setTool((cur) => (cur === t ? null : t));
  };
  const close = () => setTool(null);
  useDriveKeys(c, {
    tab: pick,
    esc: () => {
      setTricks(false);
      setTool(null);
    },
    record: rec.toggle,
  });
  // the page itself never scrolls under the controls
  useEffect(() => {
    document.documentElement.classList.add('drive-open');
    return () => document.documentElement.classList.remove('drive-open');
  }, []);
  // the old drive panel kept the session engaged (idle frames) while it was mounted: so does Drive
  useEffect(() => driveSession.engage(), []);

  const upright = layout === 'phone-port' || layout === 'tab-port';
  const dock = layout === 'tab-land';
  const pip = !!tool && !dock; // the open tool has the picture's place; the picture is a picture-in-picture
  const busyTool = (t: ToolTab) => (t === 'follow' && (c.following || c.watching)) || (t === 'map' && !!nav?.active);
  const sideways = layout === 'phone-land';
  const fs = fullscreenToggle();
  const tiles = (
    <div className="d-tiles">
      <QuickBtn icon="star" label="Tricks" className="d-tricks-toggle" on={tricks} aria={tricks ? 'Close tricks' : 'Tricks'} onClick={() => setTricks(!tricks)} />
      <RecordQuick />
      <TalkQuick />
      <MuteQuick c={c} />
    </div>
  );
  const primary = <PrimaryButton c={c} keys={keys && layout !== 'phone-port'} />;

  return (
    <div ref={ref} className={`drive l-${layout} ${tool ? 'tool-open' : ''}`} style={{ ['--stick' as string]: `${stick}px` }}>
      <PageBar sub={sub} own={{ stop: true, alerts: true }}>
        <DriveMsgChip msgs={msgs} />
      </PageBar>

      <div className="d-stage">
        <div className={`d-video ${pip ? 'pip' : ''}`}>
          <LiveView vertical={vertical} grid={grid} ctl={follow} hud="min" />
          {fsOk && !pip && (
            <button type="button" className="d-vbtn" aria-label="Full screen" title="Full screen" onClick={() => void fs()}>
              <Icon name="expand" size={20} />
            </button>
          )}
          {pip && <button type="button" className="d-pip-hit" aria-label="Show the camera big" title="Show the camera big" onClick={close} />}
        </div>
        {!dock && <ToolPanel tab={tool ?? last} variant="stage" shown={!!tool} onClose={close} c={c} follow={follow} grid={grid} setGrid={setGrid} />}
      </div>

      <div className="d-toolchips" role="toolbar" aria-label="Drive tools">
        {TOOL_TABS.map((t, i) => (
          <button key={t.id} type="button" className={`chip d-toolchip ${busyTool(t.id) ? 'busy' : ''}`} aria-pressed={tool === t.id} aria-controls="drive-tool" title={`${t.title}${keys ? ` (${i + 1})` : ''}`} onClick={() => pick(t.id)}>
            <Icon name={t.icon} size={17} />
            <span>{t.label}</span>
          </button>
        ))}
      </div>

      {sideways ? (
        <>
          <div className="d-col d-col-l">
            {primary}
            <SitButton c={c} />
            <DriveStick c={c} size={stick} />
          </div>
          <div className="d-col d-col-r">
            {tiles}
            <GearPicker c={c} />
            <CamStick c={c} size={stick} />
          </div>
        </>
      ) : (
        <>
          {tiles}
          <div className="d-sitstand">
            <SitButton c={c} />
            {primary}
          </div>
          <div className="d-deck">
            <DriveStick c={c} size={stick} />
            <GearPicker c={c} vertical={upright} />
            <CamStick c={c} size={stick} />
          </div>
        </>
      )}

      {dock && <ToolPanel tab={tool ?? last} variant="dock" shown={!!tool} onClose={close} c={c} follow={follow} grid={grid} setGrid={setGrid} />}

      {tricks && <TricksPopover c={c} onClose={() => setTricks(false)} />}
    </div>
  );
}
