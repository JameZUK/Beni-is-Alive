// The Android app's native shell (android/…/MainActivity.kt) exposes window.BeniNative to the gateway's pages:
// its own settings (gateway address, home Wi-Fi, Beni's hotspot) and the Beni set-up. Absent in a browser.
interface BeniNative {
  openSettings(): void;
  openOnboarding(): void;
  /** put Beni back on the home Wi-Fi with this phone (newer app versions only) */
  reconnectBeni?(): void;
  /** away mode: the gateway running on this phone, over Beni's own hotspot (newer app versions only) */
  startAway?(): void;
  /** the same, with the gateway's simulator instead of a real Beni */
  startDemo?(): void;
  /** back to the home gateway */
  stopAway?(): void;
  /** JSON: AwayInfo */
  awayInfo?(): string;
}

/** What the Android app says about away mode (no secrets). */
export interface AwayInfo {
  /** Beni's pairing and hotspot are saved on this phone */
  ready?: boolean;
  /** a Claude key is saved for the brain away from home */
  claudeKey?: boolean;
  /** this page is served by the gateway on this phone */
  active?: boolean;
  mode?: 'live' | 'sim' | null;
}

/** Away mode's controls, when this is the Android app and it has them. */
export function awayMode(): { info: AwayInfo; start: () => void; demo: () => void; stop: () => void } | undefined {
  const n = nativeShell();
  if (!n?.awayInfo || !n.startAway || !n.startDemo || !n.stopAway) return undefined;
  let info: AwayInfo = {};
  try {
    info = JSON.parse(n.awayInfo()) as AwayInfo;
  } catch {
    /* an older or confused shell: treat as not ready */
  }
  return { info, start: () => n.startAway!(), demo: () => n.startDemo!(), stop: () => n.stopAway!() };
}

/** This page comes from the gateway running on this phone (away mode or its demo). */
export const onPhoneGateway = () => location.origin === 'http://127.0.0.1:8770';

export function nativeShell(): BeniNative | undefined {
  const n = (window as unknown as { BeniNative?: BeniNative }).BeniNative;
  return n && typeof n.openSettings === 'function' ? n : undefined;
}

/** "Reconnect Beni with this phone", when this is the Android app and it can. */
export function phoneReconnect(): (() => void) | undefined {
  const n = nativeShell();
  return n?.reconnectBeni ? () => n.reconnectBeni!() : undefined;
}

export interface ReconnectState {
  busy: boolean;
  name?: string;
  left_s?: number;
}
