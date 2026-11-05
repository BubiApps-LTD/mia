// SPDX-License-Identifier: AGPL-3.0-only

import type { SourceCard } from "@/api/client";

import { PROVIDER_MARKS, type ProviderId } from "./provider-marks";

/**
 * The catalog's category chips in the glossary's words (docs/panel/panel.md#source-cards; P13.20, V-29).
 * "Code" holds the GitHub tile, which leads to the Repositories tab instead of a provider dialog.
 */
export const CARD_CATEGORIES: readonly { id: SourceCard["category"] | "code"; label: string }[] = [
  { id: "revenue", label: "Revenue" },
  { id: "store", label: "Stores" },
  { id: "ads", label: "Ads" },
  { id: "ad_revenue", label: "Ad monetization" },
  { id: "analytics", label: "Analytics" },
  { id: "mmp", label: "Attribution" },
  { id: "code", label: "Code" },
];

export function categoryLabel(category: SourceCard["category"] | "code"): string {
  return CARD_CATEGORIES.find((c) => c.id === category)?.label ?? category;
}

/** The legend's words for the two connection levels (ADR-0021; U-22). */
export const LEVEL_TEXT = {
  account: { name: "Shared", legend: "Shared: connect once, assign to the projects you choose" },
  project: { name: "Project-only", legend: "Project-only: a key for this project alone" },
} as const;

/**
 * One line under a tile's name where the name alone does not tell two sources apart (V-17): the two
 * Firebase sources read the same events through different routes.
 */
export const TILE_SUBLINES: Readonly<Partial<Record<string, string>>> = {
  ga4: "Events and audiences via the GA4 API",
  bigquery_bridge: "Needs the BigQuery export",
};

/** A token is called out as expiring this many days ahead. */
export const EXPIRY_WARNING_DAYS = 30;

export type TileTone = "success" | "warning" | "destructive";

/** What a tile says about a source's saved connections; `null` when none is connected yet. */
export interface TileState {
  tone: TileTone;
  text: string;
}

/** The connections of a card that have a credential saved: the ones that make it "connected". */
export function connectedOf(card: SourceCard): SourceCard["connections"] {
  return card.connections.filter((c) => c.credential_set);
}

/** What `connectionsState` reads of a connection: its status and when its credential stops working. */
export interface HealthInput {
  status: string;
  expires_at: string | null;
}

/**
 * The state of a set of connected connections: a rejected credential needs attention, an expired
 * token says so, one expiring within 30 days says in how many days, else "Connected"; `null` for none.
 * Status is never colour alone: the callers show an icon and these words.
 */
export function connectionsState(
  connected: readonly HealthInput[],
  now: Date = new Date(),
): TileState | null {
  if (connected.length === 0) return null;
  if (connected.some((c) => c.status === "auth_error")) {
    return { tone: "destructive", text: "Needs attention" };
  }
  const expiries = connected
    .map((c) => (c.expires_at === null ? null : new Date(c.expires_at).getTime()))
    .filter((t): t is number => t !== null)
    .sort((a, b) => a - b);
  const first = expiries[0];
  if (first !== undefined) {
    const days = Math.ceil((first - now.getTime()) / 86_400_000);
    if (days <= 0) return { tone: "destructive", text: "Expired" };
    if (days <= EXPIRY_WARNING_DAYS) {
      // still connected: the tile's icon and screen-reader text say so; the visible words stay short
      return { tone: "warning", text: `Expires in ${String(days)} ${days === 1 ? "day" : "days"}` };
    }
  }
  return { tone: "success", text: "Connected" };
}

/** The tile's state from the card's own connected connections (`connectionsState`). */
export function tileState(card: SourceCard, now: Date = new Date()): TileState | null {
  return connectionsState(connectedOf(card), now);
}

export function isProviderId(source: string): source is ProviderId {
  return source in PROVIDER_MARKS;
}

/** Search: the source's name, its id or its category, case-insensitive. */
export function matchesSearch(card: SourceCard, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (q === "") return true;
  return [card.display_name, card.source.replaceAll("_", " "), categoryLabel(card.category)].some(
    (text) => text.toLowerCase().includes(q),
  );
}
