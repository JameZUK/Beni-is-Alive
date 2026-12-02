// Chat-style scrolling: an element that fills the space down to the tab bar, and a scroll area that sticks to
// its bottom while new content arrives (including content that grows later: photos loading, live steps), unless
// the person has scrolled up to read; then a "new messages" button brings them back.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';

/** Give `ref` the height from its top to just above the bottom tab bar (or the screen bottom). */
export function useFillHeight(ref: RefObject<HTMLElement | null>, gap = 12): void {
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const fit = () => {
      const vh = window.visualViewport?.height ?? window.innerHeight;
      const top = el.getBoundingClientRect().top;
      const nav = document.querySelector('.navbar') as HTMLElement | null;
      const r = nav?.getBoundingClientRect();
      const bottomBar = r && r.top > vh / 2 && r.width > r.height ? Math.max(0, vh - r.top) : 0; // 0 when an on-screen keyboard hides it
      el.style.height = `${Math.max(320, Math.floor(vh - top - bottomBar - gap))}px`;
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(document.body);
    window.addEventListener('resize', fit);
    window.visualViewport?.addEventListener('resize', fit);
    return () => {
      ro.disconnect();
      window.removeEventListener('resize', fit);
      window.visualViewport?.removeEventListener('resize', fit);
    };
  }, [ref, gap]);
}

/** Stick `scroller` to the bottom while `content` grows, unless scrolled up. */
export function useStickToBottom(scroller: RefObject<HTMLElement | null>, content: RefObject<HTMLElement | null>) {
  const stuck = useRef(true);
  const [away, setAway] = useState(false);
  const [unseen, setUnseen] = useState(false);
  const toBottom = useCallback(
    (smooth = false) => {
      const el = scroller.current;
      if (!el) return;
      stuck.current = true;
      setAway(false);
      setUnseen(false);
      el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
    },
    [scroller],
  );
  useEffect(() => {
    const el = scroller.current;
    const inner = content.current;
    if (!el || !inner) return;
    const onScroll = () => {
      const gap = el.scrollHeight - el.scrollTop - el.clientHeight;
      const at = gap < 64;
      stuck.current = at;
      setAway(!at);
      if (at) setUnseen(false);
    };
    const ro = new ResizeObserver(() => {
      if (stuck.current) el.scrollTop = el.scrollHeight;
      else setUnseen(true);
    });
    ro.observe(inner);
    el.addEventListener('scroll', onScroll, { passive: true });
    el.scrollTop = el.scrollHeight;
    return () => {
      ro.disconnect();
      el.removeEventListener('scroll', onScroll);
    };
  }, [scroller, content]);
  return { away, unseen, toBottom };
}
