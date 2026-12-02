// Tiny localStorage helpers (per-device preferences only; nothing here is security-relevant).

export function loadPref<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function savePref(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* quota / private mode */
  }
}

export type ThemeChoice = 'dark' | 'light' | 'system';

export function applyTheme(choice: ThemeChoice): void {
  const light = choice === 'light' || (choice === 'system' && matchMedia('(prefers-color-scheme: light)').matches);
  document.documentElement.dataset.theme = light ? 'light' : 'dark';
  try {
    localStorage.setItem('beni.theme', choice);
  } catch {
    /* ignore */
  }
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', getComputedStyle(document.documentElement).getPropertyValue('--bg').trim() || '#0b0d10');
}

export function currentTheme(): ThemeChoice {
  try {
    const t = localStorage.getItem('beni.theme');
    if (t === 'light' || t === 'dark' || t === 'system') return t;
  } catch {
    /* ignore */
  }
  return 'system';
}

/** Follow the device's light/dark switch live while the choice is 'system' (the default). */
export function watchSystemTheme(): void {
  try {
    matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => {
      if (currentTheme() === 'system') applyTheme('system');
    });
  } catch {
    /* old browsers: the choice still applies on the next load */
  }
}

export const DEFAULT_ACCENT = '#ff7a45';

/** Dark or white text on top of an accent colour, whichever has more contrast. */
export function inkFor(hex: string): string {
  const m = hex.replace('#', '').match(/.{2}/g);
  if (!m) return '#1a0b03';
  const [r, g, b] = m.map((x) => {
    const c = parseInt(x, 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  const L = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return (L + 0.05) / 0.05 > 1.05 / (L + 0.05) ? '#140a04' : '#ffffff';
}

export function applyAccent(hex: string | null): void {
  const root = document.documentElement;
  if (!hex || hex.toLowerCase() === DEFAULT_ACCENT) {
    root.style.removeProperty('--accent');
    root.style.removeProperty('--accent-ink');
    try {
      localStorage.removeItem('beni.accent');
    } catch {
      /* ignore */
    }
    return;
  }
  root.style.setProperty('--accent', hex);
  root.style.setProperty('--accent-ink', inkFor(hex));
  try {
    localStorage.setItem('beni.accent', hex);
  } catch {
    /* ignore */
  }
}

export function currentAccent(): string {
  try {
    return localStorage.getItem('beni.accent') ?? DEFAULT_ACCENT;
  } catch {
    return DEFAULT_ACCENT;
  }
}
