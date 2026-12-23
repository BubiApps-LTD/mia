// SPDX-License-Identifier: AGPL-3.0-only

import type { DoctorCheck, SetupState } from "@/api/client";
import { visibleText } from "@/lib/visible-text";

/**
 * The encryption key's backup state (P24.09; shared in P24.38 by System & security, Backups and Home's
 * System line): broken when the doctor's key check fails, else from the setup state's `master_key`.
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
      word: "Not backed up",
      cause:
        "MIA made this key and no copy off this server is confirmed. Without it, a restore can't open your saved credentials.",
    };
  }
  return { tone: "ok" as const, word: "Backed up", cause: null, at: key.downloaded_at };
}
