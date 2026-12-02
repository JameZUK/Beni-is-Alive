import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './styles/theme.css';
import './styles/app.css';
import './styles/screens.css';
import './styles/companion.css';
import './styles/pages.css';
import './styles/drive.css';

async function start() {
  // Mock mode (npm run dev:mock / VITE_MOCK=1): swap fetch + WebSocket for in-browser fakes
  // before anything talks to the API. Statically false in normal builds, so the mock is dropped.
  if (import.meta.env.VITE_MOCK === '1') {
    const { installMock } = await import('./mock');
    installMock();
  }
  const { applyAccent, currentAccent, watchSystemTheme } = await import('./lib/prefs');
  watchSystemTheme();
  applyAccent(currentAccent()); // also sets a contrasting --accent-ink
  const { installAtRest } = await import('./lib/atRest');
  installAtRest(); // the face holds still when nobody's touching the app (battery: lib/atRest.ts)
  const { boot } = await import('./store');
  const { initPwa } = await import('./pwa');
  const { default: App } = await import('./App');
  initPwa();
  boot();
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

void start();
