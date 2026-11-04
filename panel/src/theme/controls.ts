// SPDX-License-Identifier: AGPL-3.0-only

// Class strings of the shared form controls (P13.01, ADR-0035). Control boundaries are 2 px in the
// `input` token: a 1 px border renders below 3:1 at fractional display scales (DPR 1.1, 1.25),
// a 2 px one holds the token value (docs/research/panel-ux-2026-11/followup/rendered-contrast.md §2).
// The fill is the card surface. This module has no imports, so the rendered-contrast e2e
// (e2e/contrast-rendered.spec.ts) draws its specimen with exactly these strings.

export const FOCUS_RING_CLASS =
  "focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

export const CONTROL_BOUNDARY_CLASS = "border-2 border-input bg-card";

export const INPUT_CLASS = `flex h-9 w-full rounded-md ${CONTROL_BOUNDARY_CLASS} px-3 py-1 text-sm ${FOCUS_RING_CLASS} disabled:opacity-50`;

export const SELECT_CLASS = `flex h-9 w-full rounded-md ${CONTROL_BOUNDARY_CLASS} px-3 py-1 text-sm ${FOCUS_RING_CLASS}`;

export const BUTTON_BASE_CLASS = `inline-flex items-center justify-center gap-2 rounded-md text-sm font-medium whitespace-nowrap transition-colors ${FOCUS_RING_CLASS} disabled:pointer-events-none disabled:opacity-50`;

export const BUTTON_VARIANT_CLASSES = {
  default: "bg-primary text-primary-foreground hover:bg-primary/90",
  outline: `${CONTROL_BOUNDARY_CLASS} hover:bg-accent hover:text-accent-foreground`,
  ghost: "hover:bg-accent hover:text-accent-foreground",
} as const;

export const BUTTON_SIZE_CLASSES = {
  default: "h-9 px-4 py-2",
  sm: "h-8 px-3",
  lg: "h-10 px-6",
} as const;
