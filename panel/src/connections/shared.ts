// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";

import type { ConnectionDetail } from "@/api/client";
import { CONNECTIONS_QUERY_KEY, connectionQueryKey } from "@/api/queries";
import { utcText } from "@/lib/time";

/** A saved credential in plain words (P13.28, R-21): encrypted, never shown again, only replaced (U-08). */
export const CREDENTIAL_SAVED_LINE =
  "Your key is saved and encrypted. For security it can't be shown again, only replaced.";

/**
 * When the data agents read was published, in the one UTC format (P24.01, J-18): operator text says
 * "Published 2026-12-21 14:05 UTC", never an internal generation number.
 */
export function publishedText(publishedAt: string | null): string {
  return publishedAt === null ? "Not published yet" : `Published ${utcText(publishedAt)}`;
}

/** The key's expiry, shown under "Key" (V-03, V-22, P24.22): never, the UTC time it expires, or that it has passed. */
export function expiryText(expiresAt: string | null, now: Date = new Date()): string {
  if (expiresAt === null) return "Never expires";
  const when = new Date(expiresAt);
  return when.getTime() <= now.getTime()
    ? `Expired on ${utcText(expiresAt)}`
    : `Expires on ${utcText(expiresAt)}`;
}

/** Keeps the connection's cached detail and the connection list in step after a change. */
export function useConnectionUpdate() {
  const queryClient = useQueryClient();
  return (detail: ConnectionDetail) => {
    queryClient.setQueryData(connectionQueryKey(detail.connection.connection_id), detail);
    void queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY, exact: true });
  };
}
