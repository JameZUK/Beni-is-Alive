// Settings and the developer Lab as one place. On iPad and wider (768 px+) it is a split view: every section in a
// list on the left, the chosen page on the right (like the iPad's own Settings). On phones the list is the Settings
// home and a page opens on its own, with the top bar's back arrow.
import { useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router';
import { api } from '../../api';
import { Icon } from '../../components/Icon';
import { Spinner } from '../../components/ui';
import { downloadBlob } from '../../lib/download';
import { nativeShell } from '../../lib/native';
import { toast } from '../../store';
import { SET_GROUPS, type SetItem } from './nav';

/** GET /api/debug/bundle: logs, recent messages, link stats, config (secrets stripped). */
export function DebugBundleButton({ className = 'set-nav-item' }: { className?: string }) {
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      className={className}
      disabled={busy}
      title="Logs, recent messages, link stats and config (secrets stripped), for a bug report"
      onClick={async () => {
        setBusy(true);
        try {
          const { blob, filename } = await api.debugBundle();
          downloadBlob(blob, filename);
          toast('ok', 'Debug bundle downloaded', filename);
        } catch (e) {
          toast('error', 'Debug bundle failed', (e as Error).message);
        } finally {
          setBusy(false);
        }
      }}
    >
      <span className="set-ic">{busy ? <Spinner size={16} /> : <Icon name="download" size={18} />}</span>
      <span className="set-nav-t">Debug bundle</span>
    </button>
  );
}

/** An entry that opens the Android app's own screen; nothing at all in a browser. */
export function NativeItem({ item, className, withSub = false }: { item: SetItem; className: string; withSub?: boolean }) {
  const shell = nativeShell();
  if (!shell) return null;
  return (
    <button type="button" className={className} title={`${item.title}: ${item.sub}`} aria-label={item.title} onClick={() => (item.native === 'onboarding' ? shell.openOnboarding() : shell.openSettings())}>
      <span className="set-ic">
        <Icon name={item.icon} size={withSub ? 20 : 18} />
      </span>
      {withSub ? (
        <span className="set-item-text">
          <span className="set-item-t">{item.title}</span>
          <span className="set-item-s">{item.sub}</span>
        </span>
      ) : (
        <span className="set-nav-t">{item.title}</span>
      )}
    </button>
  );
}

function SettingsNav() {
  return (
    <nav className="set-nav" aria-label="Settings sections">
      {SET_GROUPS.map((g) => (
        <div key={g.title} className="set-nav-group">
          <div className="set-nav-gt">{g.title}</div>
          {g.items.map((it) =>
            it.native ? (
              <NativeItem key={it.to} item={it} className="set-nav-item" />
            ) : (
              <NavLink key={it.to} to={it.to} title={`${it.title}: ${it.sub}`} aria-label={it.title} className={({ isActive }) => `set-nav-item ${isActive ? 'active' : ''} ${it.danger ? 'danger' : ''}`}>
                <span className="set-ic">
                  <Icon name={it.icon} size={18} />
                </span>
                <span className="set-nav-t">{it.title}</span>
              </NavLink>
            ),
          )}
          {g.title === 'Developer' && <DebugBundleButton />}
        </div>
      ))}
    </nav>
  );
}

// the developer tools need the width: their list shrinks to icons (the names show on hover)
const TOOL_PAGES = /^\/(lab\/|settings\/(tracker|parameters))/;

export default function SettingsShell() {
  const loc = useLocation();
  const home = loc.pathname === '/settings' || loc.pathname === '/settings/';
  const tools = TOOL_PAGES.test(loc.pathname);
  return (
    <div className={`set-split ${home ? 'at-home' : 'at-page'} ${tools ? 'icons-only' : ''}`}>
      <SettingsNav />
      <div className="set-pane">
        <Outlet />
      </div>
    </div>
  );
}
