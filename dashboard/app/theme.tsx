"use client";

import React, { useEffect, useState } from "react";

/**
 * Light / dark theme for the FORGE surfaces (landing page and Mission Control). The choice lives on
 * <html data-theme="light|dark">, is remembered per browser and defaults to the system setting. The FactorySim plant
 * app (:3200) keeps its own fixed look and ignores it: theme tokens (theme.css) are only read under `.forge`.
 */
export type Theme = "light" | "dark";
const KEY = "forge-theme";

/** Runs before paint (inlined in the root layout) so the page never flashes the wrong theme. */
export const themeScript = `(function(){try{var t=localStorage.getItem("${KEY}");if(t!=="light"&&t!=="dark")t=matchMedia("(prefers-color-scheme: light)").matches?"light":"dark";document.documentElement.dataset.theme=t;}catch(e){document.documentElement.dataset.theme="dark";}})();`;

function read(): Theme {
  if (typeof document === "undefined") return "dark";
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

export function setTheme(t: Theme) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem(KEY, t); } catch { /* private mode: the choice lasts this page only */ }
}

/** The current theme; follows changes made anywhere (the toggle, another component). */
export function useTheme(): Theme {
  const [theme, set] = useState<Theme>("dark");
  useEffect(() => {
    set(read());
    const mo = new MutationObserver(() => set(read()));
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => mo.disconnect();
  }, []);
  return theme;
}

export function ThemeToggle({ className = "" }: { className?: string }) {
  const theme = useTheme();
  const next: Theme = theme === "dark" ? "light" : "dark";
  return (
    <button type="button" className={`forge-theme-toggle ${className}`} onClick={() => setTheme(next)}
            aria-label={`Switch to ${next} theme`} title={`Switch to ${next} theme`}>
      <span aria-hidden="true" className="forge-theme-icon">{theme === "dark" ? "☀" : "☾"}</span>
      <span className="forge-theme-label">{theme === "dark" ? "Light" : "Dark"}</span>
    </button>
  );
}
