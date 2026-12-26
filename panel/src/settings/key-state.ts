// SPDX-License-Identifier: AGPL-3.0-only

import type { DoctorCheck, SetupState } from "@/api/client";
import { visibleText } from "@/lib/visible-text";

/**
 * The encryption key's backup state (P24.09; shared in P24.38 by System & security, Backups and Home's
 * System line): broken when the doctor's key check fails, else from the setup state's `master_key`.
 * The words (P24.61) say only what MIA knows: whether you confirmed a copy, never that it is backed up.
 * Null while the setup state has not loaded (or failed); the caller then says nothing about the copy.
 */
export function keyState(setup: SetupState | undefined, check: DoctorCheck | undefined) {
  if (check?.status === "fail") {
    return {
      tone: "fail" as const,
      word: "Cannot open credentials",
      cause: visibleText(check.detail),
    };
  }
  if (setup === undefined) return null;
  const key = setup.master_key;
  if (!key.generated) {
    return {
      tone: "ok" as const,
      word: "Supplied by you",
      cause: "You gave MIA this key; keep your copy somewhere safe.",
    };
  }
  if (key.downloaded_at === null) {
    return {
      tone: "warn" as const,
      word: "No copy confirmed",
      cause:
        "MIA made this key and no copy off this server is confirmed. Without it, a restore can't open your saved credentials.",
    };
  }
  // P24.61 (OPS-07): MIA knows only that you confirmed a copy, not where it is; the caller prints the time
  return { tone: "ok" as const, word: "Copy confirmed by you", cause: null, at: key.downloaded_at };
}
