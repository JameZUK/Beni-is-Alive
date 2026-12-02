// Service-worker registration (production builds only) and the install prompt.
import { useEffect, useState } from 'react';
import { toast, useApp } from '../store';
import { driveSession } from '../lib/driveSession';

interface BeforeInstallPromptEvent extends Event {
  prompt(): Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

let deferred: BeforeInstallPromptEvent | undefined;
const listeners = new Set<() => void>();
const notify = () => listeners.forEach((l) => l());

export function initPwa(): void {
  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferred = e as BeforeInstallPromptEvent;
    notify();
  });
  window.addEventListener('appinstalled', () => {
    deferred = undefined;
    notify();
    toast('ok', 'Beni Local installed');
  });

  if (!import.meta.env.PROD || !('serviceWorker' in navigator)) return;
  if (!window.isSecureContext) {
    console.info('Service worker skipped: not a secure context (needs HTTPS or localhost).');
    return;
  }
  const register = async () => {
    try {
      const reg = await navigator.serviceWorker.register(`${import.meta.env.BASE_URL}sw.js`, { scope: import.meta.env.BASE_URL });
      let asked = false; // the update is being applied: reload when the new worker takes over
      const offerUpdate = (w: ServiceWorker) => {
        const apply = () => {
          asked = true;
          useApp.setState({ swUpdate: undefined });
          w.postMessage({ type: 'SKIP_WAITING' }); // -> the new worker activates -> controllerchange -> reload
        };
        // The manual "Update" button stays available for an immediate update.
        useApp.setState({ swUpdate: apply });
        // Otherwise apply it automatically, but never mid-drive: a reload would drop the drive session while
        // Beni is standing. Safe = Beni isn't standing/being driven; also take the chance when the app is hidden.
        const autoApply = () => {
          if (asked) return;
          if (driveSession.standing && document.visibilityState === 'visible') return; // busy: try again later
          clearInterval(timer);
          document.removeEventListener('visibilitychange', onVisibility);
          apply();
        };
        const onVisibility = () => autoApply();
        const timer = setInterval(autoApply, 8000);
        document.addEventListener('visibilitychange', onVisibility);
        autoApply(); // try now (idle at update time = reload straight away)
      };
      if (reg.waiting && navigator.serviceWorker.controller) offerUpdate(reg.waiting);
      reg.addEventListener('updatefound', () => {
        const w = reg.installing;
        if (!w) return;
        w.addEventListener('statechange', () => {
          if (w.state === 'installed' && navigator.serviceWorker.controller) offerUpdate(w);
        });
      });
      // Reload only when an updated worker takes over, not on the very first install (claim()).
      const hadController = !!navigator.serviceWorker.controller;
      let reloading = false;
      navigator.serviceWorker.addEventListener('controllerchange', () => {
        if (reloading || !(hadController || asked)) return;
        reloading = true;
        location.reload();
      });
      // Check for a new version now and then (the app is often left open), and whenever the app comes back to
      // the foreground — on a phone the WebView just resumes without reloading, so without this a fresh deploy
      // would go unnoticed until the 30-min tick. A found update still only applies when Beni isn't being driven.
      const check = () => reg.update().catch(() => undefined);
      setInterval(check, 5 * 60 * 1000);
      document.addEventListener('visibilitychange', () => document.visibilityState === 'visible' && check());
      void check();
    } catch (e) {
      console.warn('Service worker registration failed', e);
    }
  };
  // main.tsx loads this module asynchronously, so `load` may already have fired.
  if (document.readyState === 'complete') void register();
  else window.addEventListener('load', () => void register(), { once: true });
}

export function isStandalone(): boolean {
  return (
    window.matchMedia?.('(display-mode: standalone)').matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true
  );
}

export function isIos(): boolean {
  return /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}

/** `install` is set when the browser offered an install prompt. */
export function useInstallPrompt(): { canInstall: boolean; install: () => Promise<void>; standalone: boolean; iosHint: boolean } {
  const [, force] = useState(0);
  useEffect(() => {
    const l = () => force((n) => n + 1);
    listeners.add(l);
    return () => {
      listeners.delete(l);
    };
  }, []);
  const standalone = isStandalone();
  return {
    canInstall: !!deferred && !standalone,
    standalone,
    iosHint: !standalone && !deferred && isIos(),
    install: async () => {
      if (!deferred) return;
      await deferred.prompt();
      await deferred.userChoice.catch(() => undefined);
      deferred = undefined;
      notify();
    },
  };
}
