// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";

import type { ConnectionDetail } from "@/api/client";
import { CONNECTIONS_QUERY_KEY, connectionQueryKey } from "@/api/queries";

/** A saved credential in plain words (P13.28, R-21): encrypted, never shown again, only replaced (U-08). */
export const CREDENTIAL_SAVED_LINE =
  "Your key is saved and encrypted. For security it can't be shown again, only replaced.";

/** "2026-12-01T00:00:00Z" -> "2026-12-01 00:00 UTC": the exact time, kept for hover titles (U-55). */
export function formatUtc(value: string): string {
  return `${value.slice(0, 10)} ${value.slice(11, 16)} UTC`;
}

/**
 * When the data agents read was published, in the one UTC format (P24.01, J-18): operator text says
 * "Published 2026-12-21 14:05 UTC", never an internal generation number.
 */
export function publishedText(publishedAt: string | null): string {
  return publishedAt === null ? "Not published yet" : `Published ${formatUtc(publishedAt)}`;
}

/**
 * A moment as the reader's local time (U-55, P13.23): "Nov 5, 4:50 AM" in the current year,
 * "Nov 5, 2025, 4:50 AM" otherwise. The exact UTC time goes in the hover title (`formatUtc`).
 */
export function formatDateTime(value: string, now: Date = new Date()): string {
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) return value;
  return when.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    ...(when.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
    hour: "numeric",
    minute: "2-digit",
  });
}

/** The key's expiry, shown under "Key" (V-03, V-22): never, the date it expires, or that it has passed. */
export function expiryText(expiresAt: string | null, now: Date = new Date()): string {
  if (expiresAt === null) return "Never expires";
  const when = new Date(expiresAt);
  return when.getTime() <= now.getTime()
    ? `Expired on ${formatDateTime(expiresAt, now)}`
    : `Expires on ${formatDateTime(expiresAt, now)}`;
}

/** Keeps the connection's cached detail and the connection list in step after a change. */
export function useConnectionUpdate() {
  const queryClient = useQueryClient();
  return (detail: ConnectionDetail) => {
    queryClient.setQueryData(connectionQueryKey(detail.connection.connection_id), detail);
    void queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY, exact: true });
  };
}
