"use client";

import React, { useEffect, useRef, useState, type ReactNode } from "react";
import { cssVars, useInView, useReducedMotion } from "./hooks";

/** Shared landing building blocks: split-word headings, section heads, count-up numbers. */

/** A heading whose words resolve from blur to sharp, one after another, when it scrolls in. */
export function Words({ text }: { text: string }) {
  const words = text.split(" ");
  return (
    <>
      {words.map((w, i) => (
        <React.Fragment key={`${w}-${i}`}>
          <span className="lp-w" style={cssVars({ "--i": i })}>{w}</span>
          {i < words.length - 1 ? " " : null}
        </React.Fragment>
      ))}
    </>
  );
}

export function SectionHead({ id, index, label, title, bgWord, children }: {
  id: string; index: string; label: string; title: string; bgWord: string; children?: ReactNode;
}) {
  return (
    <header className="lp-head">
      <span className="lp-bgword" aria-hidden="true">{bgWord}</span>
      <p className="lp-label" data-reveal><span>{index}</span><i aria-hidden="true" />{label}</p>
      <h2 id={id} className="lp-display lp-h2" data-reveal-words><Words text={title} /></h2>
      {children}
    </header>
  );
}

/**
 * A big number that counts up when it scrolls into view. "2.8 GB", "257 tok/s", "3 / 3" and "$0" all work: the
 * digits animate, the rest stays put. The final value is what the server renders and what a screen reader hears.
 */
export function CountUp({ value }: { value: string }) {
  const m = /^(\D*?)(\d+(?:\.\d+)?)(.*)$/.exec(value);
  const ref = useRef<HTMLSpanElement>(null);
  const inView = useInView(ref);
  const reduced = useReducedMotion();
  const target = m ? parseFloat(m[2]) : 0;
  const decimals = m && m[2].includes(".") ? m[2].split(".")[1].length : 0;
  const [shown, setShown] = useState<number | null>(null);
  const done = useRef(false);
  const raf = useRef(0);

  useEffect(() => {
    if (!m || !inView || done.current) return;
    done.current = true;
    if (reduced || target === 0) return;
    const t0 = performance.now();
    const step = (now: number) => {
      const t = Math.min(1, (now - t0) / 1300);
      const eased = 1 - Math.pow(1 - t, 3);
      setShown(t >= 1 ? null : target * eased);
      if (t < 1) raf.current = requestAnimationFrame(step);
    };
    setShown(0);
    raf.current = requestAnimationFrame(step);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inView, reduced, target]);

  useEffect(() => () => { cancelAnimationFrame(raf.current); done.current = false; }, []);

  if (!m) return <span>{value}</span>;
  const [, prefix, , suffix] = m;
  const digits = shown === null ? m[2] : shown.toFixed(decimals);
  const unit = /^\s*[A-Za-z]/.test(suffix);
  return (
    <span ref={ref} className="lp-count">
      <span className="lp-sr">{value}</span>
      <span aria-hidden="true">
        {prefix}{digits}
        {unit ? <span className="lp-unit">{suffix}</span> : suffix}
      </span>
    </span>
  );
}
