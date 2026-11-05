// SPDX-License-Identifier: AGPL-3.0-only

import { parseStep, type StepNumber } from "@/setup/steps";

/**
 * "Finish later" (P11.18): the owner leaves an unfinished wizard for the panel without signing out. The
 * step they left is remembered for this browser session, so the Projects page stays open (instead of
 * sending them back to the wizard) and its checklist offers "Continue setup" back to that step. Going
 * back into the wizard forgets it; the next "Finish later" remembers the step again.
 */
const FINISH_LATER_SESSION_KEY = "mia.setup.finish-later";

/** Where storage is blocked, the choice holds for this page view only. */
let inMemory: StepNumber | null = null;

/** Remember the step the owner left with "Finish later". */
export function finishSetupLater(step: StepNumber): void {
  try {
    window.sessionStorage.setItem(FINISH_LATER_SESSION_KEY, String(step));
  } catch {
    inMemory = step;
  }
}

/** The step the owner left with "Finish later" in this browser session, or null. */
export function finishLaterStep(): StepNumber | null {
  try {
    return parseStep(window.sessionStorage.getItem(FINISH_LATER_SESSION_KEY)) ?? null;
  } catch {
    return inMemory;
  }
}

/** The owner is back in the wizard: the home page sends an unfinished setup there again. */
export function forgetFinishLater(): void {
  inMemory = null;
  try {
    window.sessionStorage.removeItem(FINISH_LATER_SESSION_KEY);
  } catch {
    // storage blocked: only the in-memory choice existed
  }
}
