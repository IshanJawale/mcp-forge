"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ThemeToggle, useTheme } from "../theme";
import "./landing.css";
import { useReveal } from "./hooks";
import StorySection from "./story-section";
import WhySection from "./why-section";
import ArchitectureSection from "./architecture-section";
import ResultsSection from "./results-section";
import { CtaSection, Footer } from "./cta-footer";

const LINKS = [
  { href: "#problem", label: "Problem" },
  { href: "#architecture", label: "Architecture" },
  { href: "#results", label: "Results" },
];

function Nav() {
  const [scrolled, setScrolled] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 24);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <header className={`lp-nav${scrolled || open ? " is-scrolled" : ""}`}>
      <div className="lp-nav-in">
        <a className="lp-wordmark lp-display" href="#top" aria-label="FORGE, back to top">FORGE</a>
        <nav className="lp-nav-links lp-mono" aria-label="Sections">
          {LINKS.map((l) => <a key={l.href} href={l.href}>{l.label}</a>)}
        </nav>
        <div className="lp-nav-actions">
          <ThemeToggle />
          <Link className="lp-pill" href="/mission">Mission Control<span aria-hidden="true">→</span></Link>
          <button type="button" className="lp-menu-btn lp-mono" aria-expanded={open} aria-controls="lp-menu"
                  onClick={() => setOpen((o) => !o)}>
            {open ? "Close" : "Menu"}
          </button>
        </div>
      </div>
      <nav id="lp-menu" className="lp-menu lp-mono" aria-label="Sections" hidden={!open}>
        {LINKS.map((l) => <a key={l.href} href={l.href} onClick={() => setOpen(false)}>{l.label}</a>)}
      </nav>
    </header>
  );
}

/** The FORGE landing page: fixed hairline grid, pinned 3D story, why, architecture, results, call to action. */
export default function LandingPage({ fontClass }: { fontClass: string }) {
  const theme = useTheme();
  const rootRef = useRef<HTMLDivElement>(null);
  useReveal(rootRef);

  return (
    <div ref={rootRef} className={`forge ${fontClass} lp-root`}>
      <a className="lp-skip lp-mono" href="#why">Skip to content</a>
      <div className="lp-grid" aria-hidden="true">
        <div className="lp-grid-in"><i /><i /><i /><i /></div>
        <b className="lp-grid-h lp-grid-h--top" />
        <b className="lp-grid-h lp-grid-h--bottom" />
      </div>
      <Nav />
      <main id="top" className="lp-main">
        <StorySection theme={theme} />
        <WhySection />
        <ArchitectureSection />
        <ResultsSection />
        <CtaSection />
      </main>
      <Footer />
    </div>
  );
}
