// SPDX-License-Identifier: AGPL-3.0-only

import { useEffect, useRef, useState } from "react";

// The panel's motion (P13.13, design-mobbin §1.8). Every class here is a Tailwind / tw-animate-css
// utility, so the timings live in one place. Under `prefers-reduced-motion: reduce` the global rule in
// `index.css` drops every transform and keeps a 100 ms opacity change only (the enter/exit keyframes
// read their scale and translate from variables that the rule pins to neutral values).

/** The "expo out" curve the design spec uses for dialogs, sheets and step changes. */
export const EASE_OUT = "ease-[cubic-bezier(0.16,1,0.3,1)]";

/** Overlay behind dialogs and sheets: fades in over 150 ms, out over 120 ms. */
export const OVERLAY_MOTION =
  "data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:duration-150 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:duration-120";

/** Dialog content: opacity 0→1 and scale 0.98→1 over 180 ms; the reverse over 120 ms on exit. */
export const DIALOG_MOTION = `${EASE_OUT} data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-98 data-[state=open]:duration-180 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-98 data-[state=closed]:duration-120`;

/** Sheet: slides in over 240 ms with the same curve, out over 180 ms (the side adds the direction). */
export const SHEET_MOTION = `${EASE_OUT} data-[state=open]:animate-in data-[state=open]:duration-240 data-[state=closed]:animate-out data-[state=closed]:duration-180`;

/** A status that just changed (Testing → Connected): the new badge cross-fades in over 150 ms. */
export const STATUS_SWAP_MOTION = "animate-in fade-in-0 duration-150";

/** The tile around a status that just changed: its border pulses once over 600 ms. */
export const STATUS_PULSE_CLASS = "motion-status-pulse";

/** The stepper's check mark draws in (stroke-dashoffset, 200 ms). */
export const CHECK_DRAW_CLASS = "motion-check-draw";

// Hover and press on buttons (120 ms ease-out, the 0.98 press on primary buttons only, `motion-safe:`)
// live in `theme/controls.ts`, which has no imports so the rendered-contrast e2e can draw with it.

export type Direction = "forward" | "back";

/** Step content cross-fades over 150 ms with an 8 px slide in the direction of travel. */
export function stepMotion(direction: Direction): string {
  const from = direction === "forward" ? "slide-in-from-right-2" : "slide-in-from-left-2";
  return `animate-in fade-in-0 ${from} duration-150 ${EASE_OUT}`;
}

/** Which way the wizard moved: Back (a lower step) slides the other way. */
export function useDirection(step: number): Direction {
  const [previous, setPrevious] = useState(step);
  const [direction, setDirection] = useState<Direction>("forward");
  if (previous !== step) {
    // React's "adjust state when a prop changes" pattern: no effect, no extra paint
    setPrevious(step);
    setDirection(step < previous ? "back" : "forward");
  }
  return direction;
}

/**
 * True for `ms` after `value` changes (never on the first render), so a status change can pulse once.
 */
export function useJustChanged(value: string, ms = 600): boolean {
  const first = useRef(value);
  const [changed, setChanged] = useState(false);
  useEffect(() => {
    if (first.current === value) return;
    first.current = value;
    setChanged(true);
    const timer = window.setTimeout(() => {
      setChanged(false);
    }, ms);
    return () => {
      window.clearTimeout(timer);
    };
  }, [value, ms]);
  return changed;
}
