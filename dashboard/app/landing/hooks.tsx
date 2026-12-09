"use client";

import { useEffect, useSyncExternalStore, useState, type CSSProperties, type RefObject } from "react";

/** Small client hooks shared by the landing page sections. */

const REDUCED = "(prefers-reduced-motion: reduce)";

function subscribeReduced(cb: () => void) {
  const mq = window.matchMedia(REDUCED);
  mq.addEventListener("change", cb);
  return () => mq.removeEventListener("change", cb);
}

/** True when the visitor asked for less motion; the server renders `false` and the client corrects it. */
export function useReducedMotion(): boolean {
  return useSyncExternalStore(subscribeReduced, () => window.matchMedia(REDUCED).matches, () => false);
}

/** Inline CSS custom properties (`--i`, `--d`, `--w`) without fighting the CSSProperties type. */
export function cssVars(vars: Record<string, string | number>): CSSProperties {
  return vars as unknown as CSSProperties;
}

export const clamp01 = (v: number) => Math.max(0, Math.min(1, v));

/**
 * Reveal-on-enter: arms the root (`lp-js`, so the page stays readable without JS) and adds `is-in` to every
 * `[data-reveal]` / `[data-reveal-words]` element the first time it scrolls into view.
 */
export function useReveal(root: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const el = root.current;
    if (!el) return;
    el.classList.add("lp-js");
    const items = Array.from(el.querySelectorAll<HTMLElement>("[data-reveal], [data-reveal-words]"));
    if (!("IntersectionObserver" in window)) {
      items.forEach((i) => i.classList.add("is-in"));
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (!e.isIntersecting) continue;
          e.target.classList.add("is-in");
          io.unobserve(e.target);
        }
      },
      { threshold: 0.08, rootMargin: "0px 0px -6% 0px" },
    );
    items.forEach((i) => { if (!i.classList.contains("is-in")) io.observe(i); });
    return () => io.disconnect();
  }, [root]);
}

/** Whether an element is currently in the viewport (live, not once). */
export function useInView(ref: RefObject<HTMLElement | null>, rootMargin = "0px"): boolean {
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || !("IntersectionObserver" in window)) { setInView(true); return; }
    const io = new IntersectionObserver(([e]) => setInView(e.isIntersecting), { rootMargin, threshold: 0.2 });
    io.observe(el);
    return () => io.disconnect();
  }, [ref, rootMargin]);
  return inView;
}
