// SPDX-License-Identifier: AGPL-3.0-only

import type { ConnectionSummary } from "@/api/client";

// The history import controls' copy and visibility rule (P11.55), shared by the controls and their tests.

export const HISTORY_PAUSED_TEXT =
  "History import paused. New data still syncs; the import continues where it stopped when you resume it.";

export function historyDepthHint(max: number): string {
  return `How many days back MIA imports history, from 1 to ${String(max)}. A lower depth skips the older parts that are still waiting; data already imported stays.`;
}

export function historyDepthRangeError(max: number): string {
  return `Choose a whole number of days from 1 to ${String(max)}.`;
}

/** Whether the connection page shows the history import controls (P11.55). */
export function showsHistoryControls(c: ConnectionSummary): boolean {
  return c.history_depth_max > 0 || c.history_paused || (c.sync.history?.pending ?? 0) > 0;
}
