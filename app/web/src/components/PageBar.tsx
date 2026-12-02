// The page bar is ONE bar for every tab (App.tsx TopBar): Beni's face, the page's name, a status line under it,
// and the status chips. A page fills only two slots, never a header of its own:
//   - `sub`: its status line (Talk: listening; Drive: folded / driving); otherwise Beni's mood is shown;
//   - children: a few buttons of its own, placed just before the status chips.
// `own` names bar chips the page shows itself (Drive has its own Sit/STOP and puts Beni's alerts in its messages).
import { useCallback, useEffect, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { create } from 'zustand';

type Own = { stop?: boolean; alerts?: boolean };

export const usePageBar = create<{ sub: string | null; own: Own; slot: HTMLElement | null }>(() => ({ sub: null, own: {}, slot: null }));

export function PageBar({ sub, own, children }: { sub?: string | null; own?: Own; children?: ReactNode }) {
  const slot = usePageBar((s) => s.slot);
  const stop = !!own?.stop;
  const alerts = !!own?.alerts;
  useEffect(() => usePageBar.setState({ sub: sub ?? null }), [sub]);
  useEffect(() => usePageBar.setState({ own: { stop, alerts } }), [stop, alerts]);
  useEffect(() => () => usePageBar.setState({ sub: null, own: {} }), []);
  return slot && children ? createPortal(children, slot) : null;
}

/** Where pages' own bar buttons go (inside TopBar). */
export function PageBarSlot() {
  const ref = useCallback((el: HTMLDivElement | null) => usePageBar.setState({ slot: el }), []);
  return <div className="topbar-page" ref={ref} />;
}
