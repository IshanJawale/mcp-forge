"use client";

import React from "react";
import { WHY } from "./content";
import { cssVars } from "./hooks";
import { SectionHead } from "./ui";

export default function WhySection() {
  return (
    <section className="lp-section lp-why" aria-labelledby="why">
      <div className="lp-wrap">
        <SectionHead id="why" index="01" label={WHY.eyebrow} title={WHY.title} bgWord="WHY" />
        <ul className="lp-cards">
          {WHY.points.map((p, i) => (
            <li key={p.k} className="lp-card lp-frame" data-reveal style={cssVars({ "--d": i * 90 })}>
              <span className="lp-card-n lp-mono">{String(i + 1).padStart(2, "0")}</span>
              <h3 className="lp-card-k">{p.k}</h3>
              <p className="lp-card-v">{p.v}</p>
            </li>
          ))}
        </ul>
        <div className="lp-questions" data-reveal>
          <h3 className="lp-mono lp-sub">Research questions</h3>
          <ol>
            {WHY.questions.map((q) => {
              const [tag, ...rest] = q.split(" · ");
              return (
                <li key={tag}>
                  <span className="lp-mono lp-q-tag">{tag}</span>
                  <span className="lp-q-text">{rest.join(" · ")}</span>
                </li>
              );
            })}
          </ol>
        </div>
      </div>
    </section>
  );
}
