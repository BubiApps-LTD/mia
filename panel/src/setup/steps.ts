// SPDX-License-Identifier: AGPL-3.0-only

import type { AuthStatus, SetupState } from "@/api/client";

/** The nine steps of the first-launch wizard (docs/panel/panel.md#setup-wizard-first-launch). */
export const STEPS = [
  "Welcome",
  "Admin password",
  "Master key",
  "Demo or source",
  "First project",
  "Sources",
  "GitHub",
  "Connect your agent",
  "Done",
] as const;

export type StepNumber = 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9;

/** Steps 5-7 build the first project; in demo mode the demo data brings its own projects and sources. */
export const PROJECT_STEPS: readonly StepNumber[] = [5, 6, 7];

/** Source categories in the order the wizard asks for them. */
export const SOURCE_CATEGORIES = [
  "Revenue",
  "Store",
  "Ads",
  "Analytics",
  "Ad revenue",
  "MMP",
] as const;

/** Where the wizard resumes after a reload, from what the server knows. */
export function resumeStep(auth: AuthStatus, setup: SetupState | null): StepNumber {
  if (auth.setup_required || setup === null) return 1;
  if (setup.completed) return 9;
  if (setup.mode === null) return 3;
  if (setup.mode === "demo") return setup.demo.status === "done" ? 8 : 4;
  return setup.project_id === null ? 5 : 6;
}
