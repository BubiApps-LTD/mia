// SPDX-License-Identifier: AGPL-3.0-only

import type { SettingsState, SetupState } from "@/api/client";
import { keyState } from "@/settings/key-state";

/** A newest local backup older than this is late: the nightly backup missed at least one night. */
export const BACKUP_LATE_HOURS = 48;

/** The System & security card a system item links to (its section `id`, P24.61). */
export type SystemAnchor = "backups" | "encryption-key" | "two-factor";

/** One thing to check: its words and the card on System & security that answers it. */
export interface SystemItem {
  text: string;
  anchor: SystemAnchor;
}

/**
 * The system items Home names (P24.38) and System & security opens with (P24.61): read from Settings and
 * the setup state only (no doctor run), in the order of the System & security page. Empty when every
 * item is fine.
 */
export function systemItems(settings: SettingsState, setup: SetupState, now: number): SystemItem[] {
  const items: SystemItem[] = [];
  if (!settings.security.totp_enabled) {
    items.push({ text: "two-factor sign-in is off", anchor: "two-factor" });
  }
  if (keyState(setup, undefined)?.tone === "warn") {
    items.push({ text: "the encryption key has no confirmed copy", anchor: "encryption-key" });
  }
  const newest = settings.backups.files[0];
  if (newest === undefined) items.push({ text: "no local backup yet", anchor: "backups" });
  else if (now - Date.parse(newest.modified_at) > BACKUP_LATE_HOURS * 3_600_000) {
    items.push({ text: "the newest local backup is older than 2 days", anchor: "backups" });
  }
  return items;
}
