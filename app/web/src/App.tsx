import { useEffect } from 'react';
import { BrowserRouter, Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router';
import { BeniFace } from './components/BeniFace';
import { Icon, type IconName } from './components/Icon';
import { ConfirmDialog, Toasts } from './components/Overlays';
import { BarStatus } from './components/BarStatus';
import { PageBarSlot, usePageBar } from './components/PageBar';
import { SensePop } from './components/SensesCard';
import { startBrainPolling } from './lib/brain';
import { useBeniMood } from './lib/mood';
import Home from './screens/Home';
import Pilot from './screens/Pilot';
import Talk from './screens/Talk';
import Tracking from './screens/Tracking';
import Gallery from './screens/Gallery';
import Games from './screens/Games';
import NotFound from './screens/NotFound';
import SettingsIndex from './screens/settings/SettingsIndex';
import DeviceInfoPage from './screens/settings/DeviceInfoPage';
import ParametersPage from './screens/settings/ParametersPage';
import AudioPage from './screens/settings/AudioPage';
import AccessoriesPage from './screens/settings/AccessoriesPage';
import NetworkPage from './screens/settings/NetworkPage';
import FirmwarePage from './screens/settings/FirmwarePage';
import ManagePage from './screens/settings/ManagePage';
import AppPage from './screens/settings/AppPage';
import BrainSettingsPage from './screens/settings/BrainSettingsPage';
import DriveFeelPage from './screens/settings/DriveFeelPage';
import SensesPage from './screens/settings/SensesPage';
import DiagnosticsPage from './screens/settings/DiagnosticsPage';
import SettingsShell from './screens/settings/SettingsShell';
import { SET_GROUPS } from './screens/settings/nav';
import { driveSession } from './lib/driveSession';
import LinkPanel from './screens/lab/LinkPanel';
import MessageInspector from './screens/lab/MessageInspector';
import CommandConsole from './screens/lab/CommandConsole';
import StreamExplorer from './screens/lab/StreamExplorer';
import Dossier from './screens/lab/Dossier';
import Telemetry from './screens/lab/Telemetry';
import EventsLog from './screens/lab/EventsLog';

/** Five tabs, the same on every page (a docked bar on upright phones, a rail on iPads and sideways phones). Games is
 * reached from Home; the Lab lives in Settings ▸ Developer. Old /pilot and /tracking links redirect. */
const TABS: { to: string; label: string; icon: IconName; end?: boolean; also?: string }[] = [
  { to: '/', label: 'Home', icon: 'home', end: true },
  { to: '/talk', label: 'Talk', icon: 'chat' },
  { to: '/drive', label: 'Drive', icon: 'drive' },
  { to: '/gallery', label: 'Gallery', icon: 'gallery' },
  { to: '/settings', label: 'Settings', icon: 'settings', also: '/lab' },
];

const TITLES: [RegExp, string][] = [
  // every settings / developer page by its name in the settings list
  ...SET_GROUPS.flatMap((g) => g.items)
    .filter((it) => it.to.startsWith('/settings/') || it.to.startsWith('/lab/'))
    .map((it): [RegExp, string] => [new RegExp(`^${it.to}`), it.title]),
  [/^\/drive/, 'Drive'],
  [/^\/talk/, 'Talk'],
  [/^\/gallery/, 'Gallery'],
  [/^\/games/, 'Games'],
  [/^\/settings/, 'Settings'],
  [/^\/lab/, 'Developer'],
  [/^\/$/, 'Home'],
];

/** Where the back arrow goes from a nested page (null = top level, no back arrow). */
function parentOf(path: string): string | null {
  if (/^\/settings\/.+/.test(path) || path.startsWith('/lab')) return '/settings';
  if (path.startsWith('/drive/')) return '/drive';
  if (path.startsWith('/games')) return '/';
  return null;
}

/** The one page bar (every tab): Beni's face, the page's name, a status line (the page's, else Beni's mood) and
 *  the status chips, with the page's own few buttons just before them (components/PageBar.tsx). */
function TopBar() {
  const loc = useLocation();
  const nav = useNavigate();
  const mood = useBeniMood();
  const sub = usePageBar((s) => s.sub);
  const title = TITLES.find(([re]) => re.test(loc.pathname))?.[1] ?? 'Beni';
  const parent = parentOf(loc.pathname);
  return (
    <header className="topbar">
      {parent ? (
        <button type="button" className="icon-btn" aria-label="Back" onClick={() => nav(parent)}>
          <Icon name="chevronLeft" />
        </button>
      ) : null}
      <Link to="/" className="topbar-beni" aria-label={`Beni: ${mood.label}. Home`}>
        <span className="topbar-face">
          <BeniFace mood={mood.mood} size={44} recording={mood.recording} />
          <SensePop />
        </span>
        <span className="topbar-who">
          <span className="topbar-name">{title}</span>
          <span className={`topbar-mood ${sub ? '' : `mood-text-${mood.mood}`}`} aria-live="polite">
            {sub ?? mood.label}
          </span>
        </span>
      </Link>
      <div className="topbar-actions">
        <PageBarSlot />
        <BarStatus />
      </div>
    </header>
  );
}

function NavBar() {
  const loc = useLocation();
  const mood = useBeniMood();
  return (
    <nav className="navbar" aria-label="Main">
      <Link to="/" className="nav-face" aria-label={`Beni: ${mood.label}`}>
        <BeniFace mood={mood.mood} size={68} recording={mood.recording} />
        <span className={`nav-mood mood-text-${mood.mood}`}>{mood.label}</span>
      </Link>
      <div className="nav-tabs">
        {TABS.map((t) => (
          <NavLink key={t.to} to={t.to} end={t.end} className={({ isActive }) => `nav-tab ${isActive || (t.also && loc.pathname.startsWith(t.also)) ? 'active' : ''}`}>
            <span className="nav-icon">
              <Icon name={t.icon} size={24} />
            </span>
            <span className="nav-label">{t.label}</span>
          </NavLink>
        ))}
      </div>
    </nav>
  );
}

function Shell() {
  const loc = useLocation();
  useEffect(() => driveSession.start(), []);
  useEffect(() => startBrainPolling(), []); // Beni's face follows the brain everywhere
  const drive = loc.pathname === '/drive'; // one screen, no scrolling: the cockpit fills the space between the bars
  useEffect(() => {
    const t = TITLES.find(([re]) => re.test(loc.pathname))?.[1];
    document.title = t ? `${t} · Beni` : 'Beni';
  }, [loc.pathname]);
  return (
    <div className={`shell ${drive ? 'shell-drive' : ''}`}>
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <div className="atmos" aria-hidden />
      <TopBar />
      <main id="main" className={`main ${drive ? 'main-drive' : ''}`} tabIndex={-1} key={loc.pathname.split('/')[1] || 'home'}>
        <Outlet />
      </main>
      <NavBar />
      {/* Drive says everything in its bar messages: a toast there would cover the controls */}
      {!drive && <Toasts />}
      <ConfirmDialog />
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Shell />}>
          <Route index element={<Home />} />
          <Route path="talk" element={<Talk />} />
          <Route path="drive">
            <Route index element={<Pilot />} />
            <Route path="tracking" element={<Navigate to="/drive" replace />} />
          </Route>
          <Route path="pilot" element={<Navigate to="/drive" replace />} />
          <Route path="tracking" element={<Navigate to="/drive" replace />} />
          <Route path="gallery" element={<Gallery />} />
          <Route path="games" element={<Games />} />
          <Route element={<SettingsShell />}>
            <Route path="settings">
              <Route index element={<SettingsIndex />} />
              <Route path="device" element={<DeviceInfoPage />} />
              <Route path="parameters" element={<ParametersPage />} />
              <Route path="audio" element={<AudioPage />} />
              <Route path="accessories" element={<AccessoriesPage />} />
              <Route path="network" element={<NetworkPage />} />
              <Route path="firmware" element={<FirmwarePage />} />
              <Route path="manage" element={<ManagePage />} />
              <Route path="app" element={<AppPage />} />
              <Route path="brain" element={<BrainSettingsPage />} />
              <Route path="drive-feel" element={<DriveFeelPage />} />
              <Route path="senses" element={<SensesPage />} />
              <Route path="diagnostics" element={<DiagnosticsPage />} />
              <Route path="tracker" element={<Tracking />} />
            </Route>
            <Route path="lab">
              <Route index element={<Navigate to="link" replace />} />
              <Route path="link" element={<LinkPanel />} />
              <Route path="messages" element={<MessageInspector />} />
              <Route path="console" element={<CommandConsole />} />
              <Route path="streams" element={<StreamExplorer />} />
              <Route path="dossier" element={<Dossier />} />
              <Route path="telemetry" element={<Telemetry />} />
              <Route path="events" element={<EventsLog />} />
            </Route>
          </Route>
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
