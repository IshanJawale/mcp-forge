"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import type { Theme } from "../theme";
import type { LineStageProps } from "./line-stage";
import { BEATS, beatAt } from "./story";
import { HERO, STORY } from "./content";
import { clamp01, cssVars, useReducedMotion } from "./hooks";

/** The 3D stage is client-only and heavy (three.js): load it after first paint. */
const LineStage = dynamic<LineStageProps>(() => import("./line-stage"), { ssr: false });

/** Seconds after which the loading indicator gives up (e.g. no WebGL) rather than spinning forever. */
const LOAD_GIVE_UP_MS = 25000;

/**
 * The pinned story: a tall section whose sticky stage holds the 3D line full-bleed. Scroll position through the
 * section is `progress` (0..1); story.ts maps it to the active beat, and line-stage.tsx maps it to camera, fault
 * scenario and blueprint reveal. The visible text mirrors the beat; a visually hidden list carries all of it.
 */
export default function StorySection({ theme }: { theme: Theme }) {
  const sectionRef = useRef<HTMLElement>(null);
  const [progress, setProgress] = useState(0);
  const [loadPct, setLoadPct] = useState(0);
  const [ready, setReady] = useState(false);
  const [gaveUp, setGaveUp] = useState(false);
  const reduced = useReducedMotion();

  useEffect(() => {
    let raf = 0;
    const measure = () => {
      raf = 0;
      const el = sectionRef.current;
      if (!el) return;
      const r = el.getBoundingClientRect();
      const total = r.height - window.innerHeight;
      setProgress(total > 0 ? clamp01(-r.top / total) : 0);
    };
    const onScroll = () => { if (!raf) raf = requestAnimationFrame(measure); };
    measure();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
      if (raf) cancelAnimationFrame(raf);
    };
  }, []);

  useEffect(() => {
    if (ready) return;
    const t = window.setTimeout(() => setGaveUp(true), LOAD_GIVE_UP_MS);
    return () => window.clearTimeout(t);
  }, [ready]);

  const onLoadProgress = useCallback((pct: number) => setLoadPct(Math.max(0, Math.min(100, Math.round(pct)))), []);
  const onReady = useCallback(() => setReady(true), []);

  const { beat, index, local } = beatAt(progress);
  const text = STORY[beat.id];

  const jumpTo = (i: number) => {
    const el = sectionRef.current;
    if (!el) return;
    const total = el.offsetHeight - window.innerHeight;
    const top = el.getBoundingClientRect().top + window.scrollY;
    const b = BEATS[i];
    const p = i === 0 ? 0 : b.from + (b.to - b.from) * 0.5;
    window.scrollTo({ top: top + p * total, behavior: reduced ? "auto" : "smooth" });
  };

  // The hero fades and lifts over the first slice of the scroll; with reduced motion it simply swaps.
  const heroFade = reduced ? (index === 0 ? 1 : 0) : clamp01(1 - (progress - 0.05) / 0.075);
  const heroStyle: React.CSSProperties = reduced
    ? { opacity: heroFade }
    : { opacity: heroFade, transform: `translate3d(0, ${(-progress * 160).toFixed(1)}px, 0)`, filter: `blur(${((1 - heroFade) * 10).toFixed(1)}px)` };
  const drift = reduced ? 0 : (0.5 - local) * 5;

  return (
    <section ref={sectionRef} className="lp-story" aria-label="The story: FactorySim, a plant and the agent that forges its tools">
      <span id="problem" className="lp-anchor" aria-hidden="true" />
      <div className="lp-stage">
        <div className="lp-stage-3d" aria-hidden="true">
          <LineStage progress={progress} theme={theme} onLoadProgress={onLoadProgress} onReady={onReady} />
        </div>
        <div className="lp-scrim" aria-hidden="true" />
        <div className="lp-scrim lp-scrim--hero" aria-hidden="true" style={{ opacity: heroFade }} />

        {/* Hero beat */}
        <div className="lp-hero" style={heroStyle} data-active={index === 0}>
          <p className="lp-mono lp-hero-kicker">{HERO.kicker}</p>
          <h1 className="lp-display lp-hero-title">{HERO.title}</h1>
          <div className="lp-hero-row">
            <p className="lp-hero-line">{HERO.line}</p>
            <p className="lp-hero-sub">{HERO.sub}</p>
          </div>
          <p className="lp-mono lp-hero-cap" aria-hidden="true">
            <span>{STORY.hero.eyebrow}</span> {STORY.hero.title}
          </p>
          <a className="lp-cue lp-mono" href="#problem" aria-label="Scroll to the story" tabIndex={index === 0 ? 0 : -1}>
            <span>Scroll</span><i aria-hidden="true" />
          </a>
        </div>

        {/* Beats 1..5 */}
        {index > 0 && (
          <div className="lp-ov" aria-hidden="true">
            <div className="lp-panel lp-frame" key={`p-${beat.id}`}>
              <p className="lp-mono lp-panel-eyebrow"><span>{text.index}</span><i />{text.eyebrow}</p>
              <p className="lp-display lp-panel-title">{text.title}</p>
              <p className="lp-panel-body">{text.body}</p>
              <span className="lp-panel-bar" style={cssVars({ "--local": local.toFixed(3) })} />
            </div>
            {text.big && (
              <div className="lp-big-wrap" style={{ transform: `translate3d(${drift.toFixed(2)}vw, 0, 0)` }}>
                <p className="lp-display lp-big" key={`b-${beat.id}`}>{text.big}</p>
              </div>
            )}
          </div>
        )}

        {/* Progress rail */}
        <nav className="lp-rail" aria-label="Story progress">
          {BEATS.map((b, i) => (
            <button key={b.id} type="button" className={i === index ? "is-active" : ""} onClick={() => jumpTo(i)}
                    aria-label={`${STORY[b.id].index}: ${STORY[b.id].eyebrow}`} aria-current={i === index ? "step" : undefined}>
              <span className="lp-tick-n lp-mono">{STORY[b.id].index}</span>
              <span className="lp-tick" />
            </button>
          ))}
        </nav>

        {!ready && !gaveUp && (
          <div className="lp-load lp-mono" role="status">
            <span>Loading 3D line {loadPct > 0 ? `${loadPct}%` : ""}</span>
            <i><b style={{ width: `${loadPct}%` }} /></i>
          </div>
        )}
      </div>

      <div className="lp-sr">
        {BEATS.map((b) => (
          <article key={b.id}>
            <h2>{STORY[b.id].title}</h2>
            <p>{STORY[b.id].eyebrow}. {STORY[b.id].body}</p>
          </article>
        ))}
      </div>
    </section>
  );
}
