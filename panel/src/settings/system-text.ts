// SPDX-License-Identifier: AGPL-3.0-only

import { visibleText } from "@/lib/visible-text";

// The System & security page's words (P24.09): operator text names no session, token or other internal ID.

/** The backup and restore guide (docs/operations/backup-restore.md). */
export const BACKUP_GUIDE_URL =
  "https://github.com/BubiApps-LTD/mia/blob/main/docs/operations/backup-restore.md";

/** Who changed the write master switch, in words: the panel's session and the agent's token never show. */
export function actorWords(actor: string): string {
  if (actor.startsWith("panel:")) return "You, in the panel";
  if (actor.startsWith("mcp:")) return "An agent (MCP token)";
  if (actor.startsWith("oauth:")) return "An agent (OAuth client)";
  if (actor === "cli") return "The mia command";
  if (actor === "system") return "MIA";
  return visibleText(actor);
}
