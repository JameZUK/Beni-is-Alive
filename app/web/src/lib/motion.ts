// Phone motion for driving and games: tilt (DeviceOrientation) and acceleration / rotation rate (DeviceMotion).
// Tilt-to-drive works like the official app's "IMU tilt control": tip the phone forward to drive, sideways to
// turn, with a dead zone, a max angle and an expo curve, relative to a zero the person sets ("Set level").
// iOS asks for permission once, from a tap.

export interface Orientation {
  /** front-back tilt, deg (+ = top edge lifted towards you; tipping it away is negative), screen frame */
  pitch: number;
  /** left-right tilt, deg (+ = tipped right) */
  roll: number;
  /** compass-ish heading, deg (may be null on some browsers) */
  yaw: number | null;
}

export interface MotionSample {
  acc: [number, number, number]; // g
  gyro: [number, number, number]; // deg/s
  att: [number, number, number]; // [roll, pitch, yaw] deg
}

type PermissionReq = { requestPermission?: () => Promise<'granted' | 'denied'> };

export function motionSupported(): boolean {
  return typeof window !== 'undefined' && 'DeviceOrientationEvent' in window;
}

/** iOS 13+: must be called from a user gesture. Elsewhere it resolves true. */
export async function requestMotionPermission(): Promise<boolean> {
  try {
    const o = (window as unknown as { DeviceOrientationEvent?: PermissionReq }).DeviceOrientationEvent;
    const m = (window as unknown as { DeviceMotionEvent?: PermissionReq }).DeviceMotionEvent;
    if (o?.requestPermission && (await o.requestPermission()) !== 'granted') return false;
    if (m?.requestPermission && (await m.requestPermission()) !== 'granted') return false;
    return true;
  } catch {
    return false;
  }
}

function screenAngle(): number {
  const a = (screen.orientation?.angle ?? (window as unknown as { orientation?: number }).orientation ?? 0) as number;
  return ((a % 360) + 360) % 360;
}

/** beta/gamma are device-relative: turn them into the screen's frame (landscape swaps and flips them). */
export function toScreen(beta: number, gamma: number): { pitch: number; roll: number } {
  switch (screenAngle()) {
    case 90:
      return { pitch: -gamma, roll: beta };
    case 270:
      return { pitch: gamma, roll: -beta };
    case 180:
      return { pitch: -beta, roll: -gamma };
    default:
      return { pitch: beta, roll: gamma };
  }
}

export function watchOrientation(cb: (o: Orientation) => void): () => void {
  const h = (e: DeviceOrientationEvent) => {
    if (e.beta == null || e.gamma == null) return;
    const s = toScreen(e.beta, e.gamma);
    cb({ pitch: s.pitch, roll: s.roll, yaw: e.alpha ?? null });
  };
  window.addEventListener('deviceorientation', h);
  return () => window.removeEventListener('deviceorientation', h);
}

/** Acceleration in g and rotation rate in deg/s, plus the attitude, for the games (game/player_input). */
export function watchMotion(cb: (m: MotionSample) => void): () => void {
  let att: [number, number, number] = [0, 0, 0];
  const ho = (e: DeviceOrientationEvent) => {
    if (e.beta == null || e.gamma == null) return;
    const s = toScreen(e.beta, e.gamma);
    att = [s.roll, s.pitch, e.alpha ?? 0];
  };
  const hm = (e: DeviceMotionEvent) => {
    const a = e.accelerationIncludingGravity;
    const r = e.rotationRate;
    const g = 9.80665;
    cb({
      acc: [(a?.x ?? 0) / g, (a?.y ?? 0) / g, (a?.z ?? 0) / g],
      gyro: [r?.beta ?? 0, r?.gamma ?? 0, r?.alpha ?? 0],
      att,
    });
  };
  window.addEventListener('deviceorientation', ho);
  window.addEventListener('devicemotion', hm);
  return () => {
    window.removeEventListener('deviceorientation', ho);
    window.removeEventListener('devicemotion', hm);
  };
}

/** One tilt axis to a stick value: dead zone, full deflection at maxDeg, expo curve (1 = linear). */
export function shapeAxis(deg: number, deadDeg = 4, maxDeg = 35, expo = 1.6): number {
  const a = Math.abs(deg);
  if (a <= deadDeg) return 0;
  const u = Math.min(1, (a - deadDeg) / (maxDeg - deadDeg));
  return Math.sign(deg) * u ** expo;
}

/** Tilt relative to the zero → drive axes: tip forward (top edge away) = forward, tip right = turn right. */
export function tiltToAxes(o: Orientation, zero: { pitch: number; roll: number }, maxDeg = 35): { forward: number; turn: number } {
  return { forward: shapeAxis(-(o.pitch - zero.pitch), 4, maxDeg), turn: shapeAxis(o.roll - zero.roll, 4, maxDeg) };
}
