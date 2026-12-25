// SPDX-License-Identifier: AGPL-3.0-only

import type { McpTokenInfo } from "@/api/client";

/** A token permission (`mia.mcp.tokens.SCOPES`). */
export type Permission = McpTokenInfo["scopes"][number];

/** The permissions a `/agents?permissions=` link may preselect (P24.79); `admin` never is. */
export const REQUESTABLE_PERMISSIONS: readonly Permission[] = [
  "read",
  "sync",
  "propose",
  "memory",
  "configure",
  "secrets",
];

/**
 * The `permissions` search parameter of `/agents` (P24.79): a comma list of scope ids. Unknown ids and
 * `admin` are dropped; the link grants nothing, the human still presses Create token. Kept apart from
 * `clients.ts` so the router (entry chunk) does not load the Agents page's helpers.
 */
export function requestedPermissions(value: unknown): Permission[] {
  // the router writes a validated list back to the URL as JSON, so a reload reads an array
  const parts =
    typeof value === "string"
      ? value.split(",")
      : Array.isArray(value)
        ? value.filter((v): v is string => typeof v === "string")
        : [];
  const asked = new Set(parts.map((v) => v.trim()));
  return REQUESTABLE_PERMISSIONS.filter((p) => asked.has(p));
}
