// SPDX-License-Identifier: AGPL-3.0-only

import type { SettingsState, SetupState } from "@/api/client";
import { keyState } from "@/settings/key-state";

/** A newest local backup older than this is late: the nightly backup missed at least one night. */
export const BACKUP_LATE_HOURS = 48;

/**
 * The system items Home names (P24.38): read from Settings and the setup state only (no doctor run), in
 * the order of the System & security page. Empty when every item is fine.
 */
export function systemItems(settings: SettingsState, setup: SetupState, now: number): string[] {
  const items: string[] = [];
  if (!settings.security.totp_enabled) items.push("two-factor sign-in is off");
  if (keyState(setup, undefined)?.tone === "warn") {
    items.push("the encryption key has no confirmed copy");
  }
  const newest = settings.backups.files[0];
  if (newest === undefined) items.push("no local backup yet");
  else if (now - Date.parse(newest.modified_at) > BACKUP_LATE_HOURS * 3_600_000) {
    items.push("the newest local backup is older than 2 days");
  }
  return items;
}
