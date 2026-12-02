// Shared drive-stick response shaping: a small centre deadzone + an expo curve on the magnitude so small
// inputs stay gentle (fine control) and only near full deflection do you get full speed. Used by the on-screen
// Joystick, the phone-tilt drive, and the gamepad, so all drive inputs feel the same. The strength (`expo`) is
// a per-device preference set in Settings › Drive feel (1 = direct/linear .. 3 = gentle).
import { loadPref } from './prefs';

export const STICK_EXPO_KEY = 'beni.drive.stickExpo';
const DEADZONE = 0.06;

export function stickExpo(): number {
  return loadPref(STICK_EXPO_KEY, 1.8);
}

/** Shape a 2D vector (x, y) — deadzone + expo on the magnitude, direction preserved. */
export function shapeVec(x: number, y: number, expo: number, deadzone = DEADZONE): [number, number] {
  const m = Math.hypot(x, y);
  if (m <= deadzone) return [0, 0];
  const t = Math.min(1, (m - deadzone) / (1 - deadzone));
  const s = Math.pow(t, expo) / m;
  return [x * s, y * s];
}

export type DriveAxes = { forward: number; turn: number; pan?: number; pitch?: number; roll?: number };

/** Apply the drive-feel curve to a drive-axes object: forward/turn as one stick, pan/pitch a touch gentler. */
export function shapeDriveAxes(a: DriveAxes, expo: number = stickExpo()): DriveAxes {
  const [turn, forward] = shapeVec(a.turn, a.forward, expo);
  const out: DriveAxes = { ...a, forward, turn };
  if (typeof a.pan === 'number' && typeof a.pitch === 'number') {
    const [pan, pitch] = shapeVec(a.pan, a.pitch, Math.min(3.2, expo + 0.8));
    out.pan = pan;
    out.pitch = pitch;
  }
  return out;
}
