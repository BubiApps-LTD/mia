// SPDX-License-Identifier: AGPL-3.0-only

import type { ConnectionSummary, UnassignedList } from "@/api/client";
import { connectionsState, LEVEL_TEXT } from "@/sources/shared";

/** How a connection's status reads: one icon kind and words, never colour alone. */
export type HealthKind = "connected" | "attention" | "expiring" | "untested" | "no_credential";

export interface Health {
  kind: HealthKind;
  text: string;
}

/**
 * A connection's status for the Connections list and the detail header (P13.10). It follows the
 * catalog tile's rule (`connectionsState`: a rejected key needs attention, an expired token says so,
 * one expiring within 30 days says in how many days) and adds the two states a tile never shows: no
 * credential saved yet, and a saved credential that has not passed a test (`untested`).
 */
export function connectionHealth(
  c: Pick<ConnectionSummary, "status" | "expires_at" | "credential_set">,
  now: Date = new Date(),
): Health {
  if (!c.credential_set) return { kind: "no_credential", text: "No credential" };
  const state = connectionsState([c], now);
  if (state === null) return { kind: "no_credential", text: "No credential" };
  if (state.tone === "destructive") return { kind: "attention", text: state.text };
  if (state.tone === "warning") return { kind: "expiring", text: state.text };
  if (c.status === "untested") return { kind: "untested", text: "Not tested" };
  return { kind: "connected", text: "Connected" };
}

/** The kind badge: Shared (connect once, assign to projects) or Project-only (ADR-0021 words of P13.07). */
export function kindText(level: ConnectionSummary["level"]): string {
  return LEVEL_TEXT[level].name;
}

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const;

/**
 * "Last sync": "Never" before the first successful pull, relative under 7 days ("Just now",
 * "12 min ago", "3 h ago", "2 days ago"), else the UTC date ("Oct 2, 2026"). The exact UTC time goes
 * in the element's title (`formatUtc`).
 */
export function lastSyncText(at: string | null, now: Date = new Date()): string {
  if (at === null) return "Never";
  const when = new Date(at);
  const age = now.getTime() - when.getTime();
  if (age < MINUTE) return "Just now";
  if (age < HOUR) return `${String(Math.floor(age / MINUTE))} min ago`;
  if (age < DAY) return `${String(Math.floor(age / HOUR))} h ago`;
  if (age < 7 * DAY) {
    const days = Math.floor(age / DAY);
    return `${String(days)} ${days === 1 ? "day" : "days"} ago`;
  }
  const month = MONTHS[when.getUTCMonth()] ?? "";
  return `${month} ${String(when.getUTCDate())}, ${String(when.getUTCFullYear())}`;
}

/** How many items of the published warehouse wait for a project (the Unassigned lists). */
export function unassignedCount(list: UnassignedList | undefined): number {
  if (list === undefined) return 0;
  return list.campaigns.length + list.store_apps.length + list.ad_units.length;
}
