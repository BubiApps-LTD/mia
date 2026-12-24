// SPDX-License-Identifier: AGPL-3.0-only

// Class strings of the shared form controls (P13.01, ADR-0035). Control boundaries are 2 px in the
// `input` token: a 1 px border renders below 3:1 at fractional display scales (DPR 1.1, 1.25),
// a 2 px one holds the token value (docs/research/panel-ux-2026-11/followup/rendered-contrast.md §2).
// The fill is the card surface. This module has no imports, so the rendered-contrast e2e
// (e2e/contrast-rendered.spec.ts) draws its specimen with exactly these strings.

export const FOCUS_RING_CLASS =
  "focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

export const CONTROL_BOUNDARY_CLASS = "border-2 border-input bg-card";

export const INPUT_CLASS = `flex h-9 w-full min-w-0 rounded-md ${CONTROL_BOUNDARY_CLASS} px-3 py-1 text-sm ${FOCUS_RING_CLASS} placeholder:text-muted-foreground file:border-0 file:bg-transparent file:text-sm file:font-medium disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive`;

export const TEXTAREA_CLASS = `flex field-sizing-content min-h-16 w-full rounded-md ${CONTROL_BOUNDARY_CLASS} px-3 py-2 text-sm ${FOCUS_RING_CLASS} placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive`;

export const SELECT_CLASS = `flex h-9 w-full rounded-md ${CONTROL_BOUNDARY_CLASS} px-3 py-1 text-sm ${FOCUS_RING_CLASS}`;

// The switch track: the same 2 px boundary while off, the primary fill when on. Its thumb is drawn
// in the boundary colour while off, so the state is never carried by the fill alone.
export const SWITCH_CLASS = `peer inline-flex h-5 w-9 shrink-0 items-center rounded-full ${CONTROL_BOUNDARY_CLASS} transition-colors ${FOCUS_RING_CLASS} disabled:cursor-not-allowed disabled:opacity-50 data-[state=checked]:border-primary data-[state=checked]:bg-primary`;

// P24.67 (ADR-0057): a filter chip (Approvals kinds, source categories, Data layers). At rest it is the
// control boundary; pressed it is a neutral fill with a 2 px foreground edge, never the primary fill,
// which belongs to primary actions.
export const FILTER_CHIP_CLASS = CONTROL_BOUNDARY_CLASS;
export const FILTER_CHIP_PRESSED_CLASS =
  "border-2 border-foreground bg-secondary text-secondary-foreground";

export const BUTTON_BASE_CLASS = `inline-flex shrink-0 items-center justify-center gap-2 rounded-md text-sm font-medium whitespace-nowrap transition-[color,background-color,border-color,scale] duration-120 ease-out ${FOCUS_RING_CLASS} disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4`;

export const BUTTON_VARIANT_CLASSES = {
  // The press scale is on primary buttons only, never under reduced motion (P13.13). P24.01 (J-13):
  // disabled, the primary button draws its own lower-contrast pair at full opacity, with no hover or
  // press; every variant hovers only while enabled, and a disabled button shows the not-allowed cursor.
  default:
    "bg-primary text-primary-foreground not-disabled:hover:bg-primary/90 not-disabled:motion-safe:active:scale-[0.98] disabled:bg-primary-disabled disabled:text-primary-disabled-foreground disabled:opacity-100",
  // R-17: the solid pair, deep red with white text in both themes (never the dark theme's light red)
  destructive:
    "bg-destructive-solid text-destructive-solid-foreground not-disabled:hover:bg-destructive-solid/90",
  outline: `${CONTROL_BOUNDARY_CLASS} not-disabled:hover:bg-accent not-disabled:hover:text-accent-foreground`,
  secondary: "bg-secondary text-secondary-foreground not-disabled:hover:bg-secondary/80",
  ghost: "not-disabled:hover:bg-accent not-disabled:hover:text-accent-foreground",
  link: "text-primary underline-offset-4 not-disabled:hover:underline",
} as const;

export const BUTTON_SIZE_CLASSES = {
  default: "h-9 px-4 py-2 has-[>svg]:px-3",
  xs: "h-6 gap-1 px-2 text-xs has-[>svg]:px-1.5 [&_svg:not([class*='size-'])]:size-3",
  sm: "h-8 gap-1.5 px-3 has-[>svg]:px-2.5",
  lg: "h-10 px-6 has-[>svg]:px-4",
  icon: "size-9",
  "icon-xs": "size-6 [&_svg:not([class*='size-'])]:size-3",
  "icon-sm": "size-8",
  "icon-lg": "size-10",
} as const;
