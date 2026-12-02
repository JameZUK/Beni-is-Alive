// App-wide drive session (one per page). It used to live inside the Pilot drive panel, so opening the
// Tracking tab unmounted it: that e-stopped Beni and stopped the keep-alive, and Beni folded ~10 s later
// (user report 2026-11-17). Now the session survives route changes:
//  - keep-alive (`engage`) every 1 s while a control screen is open OR this page owns a standing Beni;
//  - stick input at 30 Hz while armed and owned by this page (centred when no stick is mounted, which
//    also keeps the gateway's dead-man and auto-fold satisfied);
//  - e-stop only when the PAGE is hidden or closed, never on navigation.
import { useSyncExternalStore } from 'react';
import { api, gateway, type DriveStatus } from '../api';

export const CLIENT_ID = `pwa-${Math.random().toString(36).slice(2, 10)}`;
const SEND_HZ = 30;

type Axes = { forward: number; turn: number; pan: number; pitch: number; roll: number };
const ZERO: Axes = { forward: 0, turn: 0, pan: 0, pitch: 0, roll: 0 };
/** How the camera stick turns the head. 'spring': the stick sets the head angle and it springs back to centre
 *  on release (ch2 is an absolute head angle, re_work/media/fw/MOTION.md §5.1). 'hold': the stick moves the head
 *  and it stays where you leave it (the angle is kept here and sent as the gateway's `head` axis). */
export type HeadMode = 'spring' | 'hold';
const HEAD_RATE = 140; // deg/s at full stick in 'hold' (x|x|: fine control near the centre)
const HEAD_MAX = 135;
const HEAD_MODE_KEY = 'beni.headMode';
function loadHeadMode(): HeadMode {
  try {
    return localStorage.getItem(HEAD_MODE_KEY) === 'hold' ? 'hold' : 'spring';
  } catch {
    return 'spring';
  }
}

class DriveSession {
  status: DriveStatus | null = null;
  error: string | null = null;
  private axes: Axes = { ...ZERO };
  headMode: HeadMode = loadHeadMode();
  /** The held head angle in 'hold' mode, deg, + = right. */
  headDeg = 0;
  private engaged = 0; // mounted control surfaces that want idle frames
  private listeners = new Set<() => void>();
  private started = false;
  private snapshot = { status: null as DriveStatus | null, error: null as string | null };

  get mine(): boolean {
    return this.status?.owner === CLIENT_ID;
  }
  get standing(): boolean {
    return this.status?.state === 'armed' || this.status?.state === 'paused';
  }

  start(): void {
    if (this.started) return;
    this.started = true;
    gateway.retain('drive');
    gateway.onFrame((f) => {
      if (f.type === 'drive') this.set(f.data);
      else if (f.type === 'drive_error') this.fail(f.data.error);
    });
    void this.refresh();
    // keep-alive + status refresh (1 s)
    setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      if (this.engaged > 0 || (this.mine && this.standing)) gateway.drive({ engage: true });
      if (this.standing || this.engaged > 0) void this.refresh();
    }, 1000);
    // stick input (30 Hz) only from the owning page
    setInterval(() => {
      if (this.status?.state === 'armed' && this.mine && document.visibilityState === 'visible') {
        if (this.headMode === 'hold') {
          const x = this.axes.pan;
          this.headDeg = Math.max(-HEAD_MAX, Math.min(HEAD_MAX, this.headDeg + (HEAD_RATE * x * Math.abs(x)) / SEND_HZ));
          const { forward, turn, pitch, roll } = this.axes;
          gateway.drive({ client: CLIENT_ID, axes: { forward, turn, pitch, roll, head: this.headDeg / 180 } });
        } else {
          gateway.drive({ client: CLIENT_ID, axes: { ...this.axes } });
        }
      }
    }, 1000 / SEND_HZ);
    const halt = () => {
      this.centre(); // whatever was held (a key, a pad) must not come back on Resume
      if (this.mine && this.standing) void api.driveEstop().catch(() => undefined);
    };
    document.addEventListener('visibilitychange', () => document.visibilityState !== 'visible' && halt());
    window.addEventListener('pagehide', halt);
    window.addEventListener('blur', () => this.centre()); // a key held while focus left never gets its keyup
    gateway.onStatus((w) => {
      if (w.phase !== 'open') this.centre(); // no socket: nothing reaches Beni, and nothing stale later
    });
  }

  private set(s: DriveStatus | null) {
    // centred whenever Beni isn't armed, and on (re)arming: input from before a STOP or a fold is never
    // replayed when it stands up again
    if (s?.state !== 'armed' || this.status?.state !== 'armed') this.centre();
    this.status = s;
    if (!(s?.state === 'armed' || s?.state === 'paused')) this.headDeg = 0; // folded: the head is centred again
    this.snapshot = { status: s, error: this.error };
    this.listeners.forEach((l) => l());
  }
  private fail(e: string | null) {
    this.error = e;
    this.snapshot = { status: this.status, error: e };
    this.listeners.forEach((l) => l());
  }

  async refresh(): Promise<void> {
    try {
      this.set(await api.drive());
    } catch {
      /* gateway unreachable: keep the last status */
    }
  }

  /** Wrap an action: clears the error, stores the new status, records a failure message. */
  async act(fn: () => Promise<DriveStatus>): Promise<void> {
    this.fail(null);
    try {
      this.set(await fn());
    } catch (e) {
      this.fail((e as Error).message);
    }
  }

  setAxes(partial: Partial<Axes>): void {
    this.axes = { ...this.axes, ...partial };
  }
  /** The stick axes being sent right now (for the telemetry readout). */
  get axesNow(): Axes {
    return { ...this.axes };
  }
  centre(): void {
    this.axes = { ...ZERO };
  }
  setHeadMode(m: HeadMode): void {
    this.headMode = m;
    this.headDeg = 0;
    try {
      localStorage.setItem(HEAD_MODE_KEY, m);
    } catch {
      /* private mode: just for this session */
    }
  }
  centreHead(): void {
    this.headDeg = 0;
  }

  /** A control surface is mounted: keep idle frames flowing. Returns the release function. */
  engage(): () => void {
    this.engaged += 1;
    gateway.drive({ engage: true });
    return () => {
      this.engaged = Math.max(0, this.engaged - 1);
      this.centre(); // its sticks are gone: centred (Beni holds position, stays standing)
    };
  }

  subscribe = (l: () => void) => {
    this.listeners.add(l);
    return () => this.listeners.delete(l);
  };
  getSnapshot = () => this.snapshot;
}

export const driveSession = new DriveSession();

export function useDriveSession() {
  return useSyncExternalStore(driveSession.subscribe, driveSession.getSnapshot);
}
