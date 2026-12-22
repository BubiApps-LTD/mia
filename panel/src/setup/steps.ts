// SPDX-License-Identifier: AGPL-3.0-only

import type { AuthStatus, SetupState } from "@/api/client";

/**
 * The nine steps of the first-launch wizard (docs/panel/panel.md#setup-wizard-first-launch). Since P13.22
 * the demo-or-your-apps choice comes right after the encryption key (V-13): demo data goes straight to
 * the agent step and creates no project of the owner's; "Set up my apps" goes on to the first project.
 */
export const STEPS = [
  "Welcome",
  "Admin password",
  "Encryption key",
  "Demo or your apps",
  "First project",
  "Sources",
  "GitHub",
  "Connect your agent",
  "Done",
] as const;

export type StepNumber = 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9;

/** A step's page heading where it differs from its short name in the stepper. */
export const STEP_HEADINGS: Partial<Record<StepNumber, string>> = {
  4: "How do you want to start?",
};

/** The page heading of the two-factor sub-step of step 2 (U-16). */
export const TOTP_HEADING = "Secure your account";

/** The grouped vertical stepper (ADR-0035, graft from direction A). */
export const STEP_GROUPS: readonly { label: string; steps: readonly StepNumber[] }[] = [
  { label: "Set up your server", steps: [1, 2, 3] },
  { label: "Add your data", steps: [4, 5, 6, 7] },
  { label: "Connect your agent", steps: [8, 9] },
];

/** Steps 5-7 set up the owner's own project; in demo mode the demo data brings its own projects and sources. */
export const DEMO_SKIPPED_STEPS: readonly StepNumber[] = [5, 6, 7];

/** Done's question before any data exists: a health check of what is connected (P13.27, R-23). */
export const HEALTH_QUESTION = "What's connected in MIA and how fresh is the data?";
/** Done's question once data exists on the connect path: the question the founder came for (R-23); the demo
 * path shows its starter questions instead (P22.08). */
export const FOUNDER_QUESTION =
  "Using MIA, compare ad spend with revenue after refunds per campaign for the last 30 days.";

/** A `?step=` value from the URL, or undefined when it is not a step number. */
export function parseStep(value: unknown): StepNumber | undefined {
  const n = typeof value === "number" ? value : typeof value === "string" ? Number(value) : NaN;
  return Number.isInteger(n) && n >= 1 && n <= STEPS.length ? (n as StepNumber) : undefined;
}

/** The furthest step the server's progress allows; the wizard resumes here after a reload. */
export function resumeStep(auth: AuthStatus, setup: SetupState | null): StepNumber {
  if (auth.setup_required || setup === null) return 1;
  if (setup.completed) return 9;
  if (setup.mode === "demo") return setup.demo.status === "done" ? 8 : 4;
  if (setup.mode === "connect") return setup.project_id === null ? 5 : 6;
  // no choice yet; an install from before P13.22 may already have its first project
  if (setup.project_id !== null) return 4;
  return setup.master_key.downloadable ? 3 : 4;
}

/** The step Back goes to: none on step 1 or on Done (P13.27, R-23), and demo mode skips the source steps. */
export function previousStep(step: StepNumber, demo: boolean): StepNumber | null {
  if (step === 1 || step === 9) return null;
  let previous = (step - 1) as StepNumber;
  while (demo && DEMO_SKIPPED_STEPS.includes(previous)) previous = (previous - 1) as StepNumber;
  return previous;
}

/** The step shown for a requested one: never past the furthest allowed step, never a skipped one. */
export function shownStep(
  requested: StepNumber | undefined,
  furthest: StepNumber,
  demo: boolean,
): StepNumber {
  if (requested === undefined || requested > furthest) return furthest;
  if (demo && DEMO_SKIPPED_STEPS.includes(requested))
    return furthest >= 8 ? 8 : (Math.min(furthest, 4) as StepNumber);
  return requested;
}

const MONTH_NAMES = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const;

/** `2026-12-20` as "20 Dec 2026"; the date is a UTC day, so no time zone shifts it. */
function utcDay(iso: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (match === null) return null;
  const [, year, month, day] = match;
  const name = MONTH_NAMES[Number(month) - 1];
  return name === undefined ? null : `${String(Number(day))} ${name} ${year ?? ""}`;
}

/**
 * The dates the demo covers (P20.06), as the wizard's step 4, Done and the Data page show them:
 * "Demo data: 21 Dec 2025 – 20 Dec 2026 (UTC)"; null before the first demo load fixed the window.
 */
export function demoWindowLabel(
  demo: { window_start?: string | null; window_end?: string | null } | undefined,
): string | null {
  if (demo?.window_start == null || demo.window_end == null) return null;
  const start = utcDay(demo.window_start);
  const end = utcDay(demo.window_end);
  return start === null || end === null ? null : `Demo data: ${start} – ${end} (UTC)`;
}
