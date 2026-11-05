// SPDX-License-Identifier: AGPL-3.0-only

import type { ConnectionSummary, SyncInfo, UnassignedList } from "@/api/client";
import { formatUtc } from "@/connections/shared";
import { connectionsState, LEVEL_TEXT } from "@/sources/shared";

/**
 * How a connection's status reads: one icon kind and words, never colour alone. The credential state
 * (no credential, not tested, rejected, expiring) comes first; an accepted key then reads its data state
 * (P13.18): Key verified → First sync queued / running → Data available. There is no bare "Connected".
 */
export type HealthKind =
  "data" | "syncing" | "verified" | "attention" | "expiring" | "untested" | "no_credential";

export interface Health {
  kind: HealthKind;
  text: string;
}

export type HealthInput = Pick<
  ConnectionSummary,
  "status" | "expires_at" | "credential_set" | "sync"
>;

/**
 * A connection's status for the Connections list and the detail header (P13.10, P13.18). It follows
 * the catalog tile's rule (`connectionsState`: a rejected key needs attention, an expired token says
 * so, one expiring within 30 days says in how many days) and adds the states a tile never shows: no
 * credential saved yet (or "Disconnected" after Disconnect deleted it, P13.19), a saved credential that has not passed a test (`untested`), and for an accepted
 * key its data state (`dataState`).
 */
export function connectionHealth(c: HealthInput, now: Date = new Date()): Health {
  if (c.status === "disconnected" && !c.credential_set) {
    return { kind: "no_credential", text: "Disconnected" };
  }
  if (!c.credential_set) return { kind: "no_credential", text: "No credential" };
  const state = connectionsState([c], now);
  if (state === null) return { kind: "no_credential", text: "No credential" };
  if (state.tone === "destructive") return { kind: "attention", text: state.text };
  if (state.tone === "warning") return { kind: "expiring", text: state.text };
  if (c.status === "untested") return { kind: "untested", text: "Not tested" };
  return dataState(c.sync);
}

/**
 * The key's state where the data state is not at hand (the provider dialog's Manage view, P13.19,
 * V-22): words with a badge tone, never the raw status ("active").
 */
export function keyState(
  c: Pick<ConnectionSummary, "status" | "expires_at" | "credential_set">,
  now: Date = new Date(),
): { text: string; tone: "success" | "warning" | "destructive" | "muted" } {
  if (!c.credential_set) {
    return { text: c.status === "disconnected" ? "Disconnected" : "No credential", tone: "muted" };
  }
  const state = connectionsState([c], now);
  if (state !== null && state.tone !== "success") return { text: state.text, tone: state.tone };
  if (c.status === "untested") return { text: "Not tested", tone: "muted" };
  return { text: "Key verified", tone: "success" };
}

/** The data state of an accepted key: data arrived, a first sync is queued or running, or neither yet. */
export function dataState(sync: SyncInfo): Health {
  if (sync.has_data) return { kind: "data", text: "Data available" };
  if (sync.activity === "running") return { kind: "syncing", text: "First sync running" };
  if (sync.activity === "queued") return { kind: "syncing", text: "First sync queued" };
  return { kind: "verified", text: "Key verified" };
}

/** A line of text with the exact UTC time for its title (hover), when it names a time. */
export interface TimedText {
  text: string;
  title?: string;
}

/**
 * When the next scheduled sync runs, in the reader's local time ("3:20 PM", or "Nov 7, 3:20 PM" when
 * not today) with how far off it is ("in about 20 min"); the title holds the UTC time. A moment that
 * has passed reads "any moment now": the scheduler queues it on its next tick.
 */
export function nextRunText(at: string, now: Date = new Date()): TimedText {
  const when = new Date(at);
  const ahead = when.getTime() - now.getTime();
  const title = formatUtc(at);
  if (ahead <= MINUTE) return { text: "any moment now", title };
  const sameDay = when.toDateString() === now.toDateString();
  const clock = when.toLocaleString(undefined, {
    ...(sameDay ? {} : { month: "short", day: "numeric" }),
    hour: "numeric",
    minute: "2-digit",
  });
  const relative =
    ahead < HOUR
      ? `in about ${String(Math.ceil(ahead / MINUTE))} min`
      : ahead < DAY
        ? `in about ${String(Math.round(ahead / HOUR))} h`
        : `in about ${String(Math.round(ahead / DAY))} ${Math.round(ahead / DAY) === 1 ? "day" : "days"}`;
  return { text: `${clock} (${relative})`, title };
}

/** "Oct 30, 2026" for a source date ("2026-10-30"): the newest day the warehouse covers. */
export function dayText(day: string): string {
  const [year, month, date] = day.slice(0, 10).split("-");
  const name = MONTHS[Number(month) - 1] ?? month ?? "";
  return `${name} ${String(Number(date))}, ${year ?? ""}`;
}

/**
 * The one sync line shown wherever a connection appears (P13.18, V-01), or `null` when the credential
 * itself is the problem (no credential, not tested, rejected, expired): the status badge says that.
 *
 * - waiting: "Waiting for first sync · starts 3:20 PM (in about 20 min)" (no time while none is set);
 * - queued: "First sync queued";
 * - running: "Syncing… 1 of 2 data feeds";
 * - data: "Data through Oct 30, 2026 · last sync 12 min ago · next sync 3:20 PM (in about 3 h)", or
 *   "· syncing now" while a sync runs.
 */
export function syncLine(
  c: HealthInput & Pick<ConnectionSummary, "last_sync_at">,
  now: Date = new Date(),
): TimedText | null {
  const health = connectionHealth(c, now);
  if (!["data", "syncing", "verified", "expiring"].includes(health.kind)) return null;
  const { sync } = c;
  const next = sync.next_run_at === null ? null : nextRunText(sync.next_run_at, now);
  if (!sync.has_data) {
    if (sync.activity === "running") {
      return {
        text: `Syncing… ${String(sync.feeds_done)} of ${String(sync.feeds_total)} data ${sync.feeds_total === 1 ? "feed" : "feeds"}`,
      };
    }
    if (sync.activity === "queued") return { text: "First sync queued" };
    return next === null
      ? { text: "Waiting for first sync" }
      : { text: `Waiting for first sync · starts ${next.text}`, ...withTitle(next.title) };
  }
  const parts: string[] = [];
  if (sync.covered_through !== null) parts.push(`Data through ${dayText(sync.covered_through)}`);
  if (c.last_sync_at !== null) parts.push(`last sync ${lastSyncText(c.last_sync_at, now)}`);
  if (sync.activity === "running") parts.push("syncing now");
  else if (sync.activity === "queued") parts.push("sync queued");
  else if (next !== null) parts.push(`next sync ${next.text}`);
  const text = parts.join(" · ");
  const title = sync.activity === "idle" && next !== null ? next.title : undefined;
  return {
    text: text.charAt(0).toUpperCase() + text.slice(1),
    ...withTitle(title),
  };
}

/**
 * The Done step's sync sentence (P13.18): from the connection's own state, never a promise the
 * scheduler has not made. The start time is the reader's local time.
 */
export function firstSyncText(sync: SyncInfo | undefined, now: Date = new Date()): string {
  if (sync === undefined) return "Checking when the first sync starts…";
  if (sync.has_data) return "Its data is available.";
  if (sync.activity === "running") return "The first sync is running.";
  if (sync.activity === "queued") return "The first sync is queued and starts shortly.";
  if (sync.next_run_at === null) {
    return "It waits for its first sync; use Sync now to start it.";
  }
  return `The first sync starts at ${nextRunText(sync.next_run_at, now).text}.`;
}

function withTitle(title: string | undefined): { title?: string } {
  return title === undefined ? {} : { title };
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
