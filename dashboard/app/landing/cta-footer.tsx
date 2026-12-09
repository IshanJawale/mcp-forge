"use client";

import React from "react";
import Link from "next/link";
import { CTA } from "./content";
import { Words } from "./ui";

export function CtaSection() {
  return (
    <section className="lp-section lp-cta" aria-labelledby="cta">
      <span className="lp-bgword lp-bgword--cta" aria-hidden="true">FORGE</span>
      <div className="lp-wrap">
        <p className="lp-label" data-reveal><span>04</span><i aria-hidden="true" />Try it</p>
        <h2 id="cta" className="lp-display lp-cta-title" data-reveal-words><Words text={CTA.title} /></h2>
        <p className="lp-cta-body" data-reveal>{CTA.body}</p>
        <div className="lp-cta-actions" data-reveal>
          <Link className="lp-pill lp-pill--lg" href={CTA.primary.href}>{CTA.primary.label}<span aria-hidden="true">→</span></Link>
          {/* Plain anchor: the plant is a separate surface and may not exist in this build, so no prefetch. */}
          <a className="lp-pill lp-pill--ghost lp-pill--lg" href={CTA.secondary.href}>{CTA.secondary.label}<span aria-hidden="true">→</span></a>
        </div>
      </div>
    </section>
  );
}

export function Footer() {
  return (
    <footer className="lp-footer">
      <div className="lp-wrap lp-footer-in lp-mono">
        <span className="lp-footer-mark lp-display">FORGE</span>
        <span>AIP-2 · Plaksha University</span>
        <span>Local models only · zero API spend</span>
      </div>
    </footer>
  );
}
