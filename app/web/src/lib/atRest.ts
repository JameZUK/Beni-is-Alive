// The Beni face's animations (blink, breathe, the sleepy "z", talking...) never end, and an animated inline SVG is
// repainted on the main thread every frame: on the phone that kept ~2 cores busy on an idle page (live
// 2026-11-23, OnePlus 9 Pro, 120 Hz). So after REST_MS without a touch or key the face holds still
// (html.at-rest, styles/pages.css), and moves again on the next touch or when Beni's mood changes.
const REST_MS = 20000;
let timer: ReturnType<typeof setTimeout> | undefined;

/** Something happened worth watching: let the face move (again) for another REST_MS. */
export function nudge(): void {
  const html = document.documentElement;
  html.classList.remove('at-rest');
  clearTimeout(timer);
  timer = setTimeout(() => html.classList.add('at-rest'), REST_MS);
}

export function installAtRest(): void {
  for (const e of ['pointerdown', 'keydown', 'wheel', 'touchstart']) addEventListener(e, nudge, { passive: true, capture: true });
  nudge();
}
