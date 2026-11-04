// SPDX-License-Identifier: AGPL-3.0-only

import type { AuthStatus, SetupState } from "@/api/client";

/**
 * The nine steps of the first-launch wizard (docs/panel/panel.md#setup-wizard-first-launch). Since P13.06 the
 * first project comes before the demo-or-source choice.
 */
export const STEPS = [
  "Welcome",
  "Admin password",
  "Encryption key",
  "First project",
  "Demo or your data",
  "Sources",
  "GitHub",
  "Connect your agent",
  "Done",
] as const;

export type StepNumber = 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9;

/** The grouped vertical stepper (ADR-0035, graft from direction A). */
export const STEP_GROUPS: readonly { label: string; steps: readonly StepNumber[] }[] = [
  { label: "Set up your server", steps: [1, 2, 3] },
  { label: "Add your first project", steps: [4, 5, 6, 7] },
  { label: "Connect your agent", steps: [8, 9] },
];

/** Steps 6-7 connect the project's sources; in demo mode the demo data brings its own projects and sources. */
export const DEMO_SKIPPED_STEPS: readonly StepNumber[] = [6, 7];

/** A `?step=` value from the URL, or undefined when it is not a step number. */
export function parseStep(value: unknown): StepNumber | undefined {
  const n = typeof value === "number" ? value : typeof value === "string" ? Number(value) : NaN;
  return Number.isInteger(n) && n >= 1 && n <= STEPS.length ? (n as StepNumber) : undefined;
}

/** The furthest step the server's progress allows; the wizard resumes here after a reload. */
export function resumeStep(auth: AuthStatus, setup: SetupState | null): StepNumber {
  if (auth.setup_required || setup === null) return 1;
  if (setup.completed) return 9;
  if (setup.project_id === null) {
    // an install that chose demo mode before P13.06 has demo projects but no first project of its own
    if (setup.mode === "demo") return setup.demo.status === "done" ? 8 : 5;
    return setup.master_key.downloadable ? 3 : 4;
  }
  if (setup.mode === null) return 5;
  if (setup.mode === "demo") return setup.demo.status === "done" ? 8 : 5;
  return 6;
}

/** The step Back goes to: none on step 1, and demo mode skips the source steps. */
export function previousStep(step: StepNumber, demo: boolean): StepNumber | null {
  if (step === 1) return null;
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
    return furthest >= 8 ? 8 : (Math.min(furthest, 5) as StepNumber);
  return requested;
}
