// SPDX-License-Identifier: AGPL-3.0-only

import type { ConnectionSummary, HistoryCounts, StreamInfo } from "@/api/client";
import { signInProvider } from "@/connections/state";
import { zoneText } from "@/lib/time";

/**
 * How the connection page names and describes a data feed (P13.19, V-03): human words, never the
 * connector's snake_case stream name, and no line for a setting that is zero.
 */

/** Words a feed name keeps in their own spelling, or spells out (P13.28, R-26: no half-internal "perf"). */
const WORDS: Record<string, string> = {
  adgroup: "ad group",
  adgroups: "ad groups",
  adsets: "ad sets",
  agg: "aggregated",
  api: "API",
  cv: "CV",
  ga4: "GA4",
  iap: "IAP",
  id: "ID",
  ids: "IDs",
  ios: "iOS",
  perf: "performance",
  skad: "SKAdNetwork",
  skan: "SKAdNetwork",
  sku: "SKU",
  skus: "SKUs",
  url: "URL",
};

/** Feeds whose stream name says too little on its own (R-26): the SKAdNetwork postback feeds. */
const NAMES: Record<string, string> = {
  skan_daily: "SKAdNetwork postbacks (daily)",
  skad_daily: "SKAdNetwork postbacks (daily)",
  sk_ad_network_daily: "SKAdNetwork postbacks (daily)",
  skan_ad_network_daily: "SKAdNetwork postbacks by network (daily)",
  skan_apple_daily: "SKAdNetwork postbacks from Apple (daily)",
};

/** A trailing period word becomes a bracket: "asset_perf_daily" → "Asset performance (daily)". */
const PERIODS = new Set(["hourly", "daily", "weekly", "monthly"]);

/**
 * "customer_attributes" → "Customer attributes", "asset_perf_daily" → "Asset performance (daily)",
 * "skan_daily" → "SKAdNetwork postbacks (daily)".
 */
export function feedName(stream: string): string {
  const named = NAMES[stream.toLowerCase()];
  if (named !== undefined) return named;
  const words = stream
    .split(/[_\s]+/)
    .filter((w) => w !== "")
    .map((w) => WORDS[w.toLowerCase()] ?? w.toLowerCase());
  const last = words.at(-1);
  const period = words.length > 1 && last !== undefined && PERIODS.has(last) ? words.pop() : null;
  const first = words[0];
  if (first === undefined) return stream;
  // a word with its own spelling (iOS, GA4, SKAdNetwork) keeps it; a plain word gets a capital
  words[0] = first === first.toLowerCase() ? first.charAt(0).toUpperCase() + first.slice(1) : first;
  return period === null || period === undefined
    ? words.join(" ")
    : `${words.join(" ")} (${period})`;
}

const UNIT_SECONDS = { m: 60, h: 3600, d: 86400 } as const;

/** "6h" → seconds; `null` for a value the API never sends. */
export function everySeconds(every: string): number | null {
  const match = /^(\d+)([mhd])$/.exec(every);
  if (match === null) return null;
  return Number(match[1]) * UNIT_SECONDS[match[2] as keyof typeof UNIT_SECONDS];
}

/** "1h" → "Hourly", "6h" → "Every 6 hours", "1d" → "Daily", "30m" → "Every 30 minutes". */
export function scheduleText(every: string): string {
  const match = /^(\d+)([mhd])$/.exec(every);
  if (match === null) return `Every ${every}`;
  const n = Number(match[1]);
  const unit = match[2];
  if (unit === "m") return n === 1 ? "Every minute" : `Every ${String(n)} minutes`;
  if (unit === "h") {
    if (n === 1) return "Hourly";
    return n % 24 === 0 ? scheduleText(`${String(n / 24)}d`) : `Every ${String(n)} hours`;
  }
  if (n === 1) return "Daily";
  return n === 7 ? "Weekly" : `Every ${String(n)} days`;
}

/**
 * The schedules a feed can take of its own (P11.57, ADR-0038): the common ones at or above its freshness
 * floor `min_every`, plus a saved override. Following "Sync every" is a separate choice.
 */
const COMMON = ["1h", "3h", "6h", "12h", "1d", "7d"] as const;

export function scheduleOptions(stream: Pick<StreamInfo, "every" | "min_every">): string[] {
  const floor = everySeconds(stream.min_every) ?? 0;
  const seen = new Map<number, string>();
  for (const every of [stream.min_every, ...COMMON, stream.every]) {
    const seconds = everySeconds(every);
    if (seconds === null || seconds < floor || seen.has(seconds)) continue;
    seen.set(seconds, every);
  }
  return [...seen.entries()].sort((a, b) => a[0] - b[0]).map(([, every]) => every);
}

/** "Sync every" bounds (ADR-0038): whole hours from 1 to 24. */
export const SYNC_EVERY_MIN_HOURS = 1;
export const SYNC_EVERY_MAX_HOURS = 24;

/** "3h" → 3, "1d" → 24; `null` for a value that is not whole hours. */
export function syncEveryHours(every: string): number | null {
  const seconds = everySeconds(every);
  return seconds === null || seconds % 3600 !== 0 ? null : seconds / 3600;
}

/** "3h" → "3 hours", "1h" → "1 hour", "1d" → "24 hours": "Sync every" in a sentence. */
export function hoursText(every: string): string {
  const hours = syncEveryHours(every);
  if (hours === null) return scheduleText(every).toLowerCase();
  return hours === 1 ? "1 hour" : `${String(hours)} hours`;
}

/**
 * A feed's effective schedule and why (P11.57, ADR-0038): "Every 3 hours" following "Sync every", longer
 * because of the feed's freshness floor, its own setting, or once a day after the source publishes it.
 */
export function intervalText(
  stream: Pick<
    StreamInfo,
    "effective_every" | "interval_reason" | "min_every" | "publication_time" | "publication_tz"
  >,
  syncEvery: string,
  now: Date = new Date(),
): { schedule: string; reason: string } {
  const time = stream.publication_time ?? null;
  const after =
    time === null ? "" : ` after ${time} ${zoneText(stream.publication_tz ?? "UTC", now)}`;
  const schedule = `${scheduleText(stream.effective_every)}${after}`;
  switch (stream.interval_reason) {
    case "override":
      return { schedule, reason: "Set for this feed" };
    case "publication":
      return {
        schedule,
        reason: `Sync every is ${hoursText(syncEvery)}, but the source publishes this feed once a day`,
      };
    case "freshness_floor":
      return {
        schedule,
        reason: `Sync every is ${hoursText(syncEvery)}, but MIA pulls this feed at most ${scheduleText(stream.min_every).toLowerCase()}`,
      };
    case "sync_every":
      return { schedule, reason: "Follows Sync every" };
  }
}

/** The history a feed imports on its first sync; `null` when it imports none (the line is hidden). */
export function historyText(stream: StreamInfo): string | null {
  if (stream.backfill_depth_days <= 0) return null;
  const kept =
    stream.retention_window_days === null
      ? ""
      : `; the source keeps ${String(stream.retention_window_days)} days`;
  return `Imports the last ${String(stream.backfill_depth_days)} days on first sync${kept}`;
}

/** The recent days a feed reads again on every sync; `null` when it reads none again (hidden). */
export function refreshText(stream: StreamInfo): string | null {
  if (stream.restatement_days <= 0) return null;
  const days = stream.restatement_days;
  return `Reads the last ${String(days)} ${days === 1 ? "day" : "days"} again on every sync, because the source still corrects them`;
}

/**
 * A data feed row: P11.39 fills a held feed's `reason` and `hint` (a permanent error, "Grant 'View
 * financial data' in Play Console"); until the API carries them they are absent.
 */
export type FeedRow = StreamInfo & { reason?: string | null; hint?: string | null };

/** What a demo connection's feeds and sync read (P24.32): sample data, never a sync. */
export const DEMO_FEED_TEXT = "Sample data, never syncs";

/** Why a demo connection's sync settings are off (P24.32). */
export const DEMO_SETTINGS_TEXT = "Sample data never syncs, so these settings do nothing.";

/**
 * A feed's state in the table (P13.25, R-05; P11.54): the same words and the same rule as the header,
 * per feed. Off, waits for the sign-in, needs attention (with the reason), failed or retrying (from the
 * feed's `health`: its newest scheduled or manual pull, never a backfill part and never a window of
 * recent errors), syncing now, not scheduled (P11.52), importing its history, queued, waiting for its
 * first sync, or synced (a demo feed: "Sample data, never syncs", P24.32); plus "History import: N parts failed" when history parts failed, and the
 * feed's open sync errors (P24.31).
 */
export function feedStatus(
  stream: FeedRow,
  connection?: Pick<ConnectionSummary, "needs_sign_in" | "source"> &
    Partial<Pick<ConnectionSummary, "demo">>,
  history?: HistoryCounts,
  errors?: readonly FeedError[],
): string {
  if (!stream.enabled) return "Off";
  // P24.32: a demo feed runs on sample data and never syncs
  if (connection?.demo === true) return DEMO_FEED_TEXT;
  if (connection?.needs_sign_in === true)
    return `Waits for ${signInProvider(connection.source)} sign-in`;
  const parts = [feedState(stream)];
  const failed = history?.failed ?? 0;
  if (failed > 0) {
    parts.push(`History import: ${String(failed)} ${failed === 1 ? "part" : "parts"} failed`);
  }
  const open = openErrorsText(errors ?? []);
  if (open !== null) parts.push(open);
  return parts.join(" · ");
}

/** The part of a feed's sync error the status needs: its kind of pull and whether it is resolved. */
export type FeedError = { kind: string; resolved_at: string | null };

/**
 * P24.31 (INDIE-10): the feed's open sync errors after its state, "1 open sync error (Missing-day
 * refill)" or "2 open sync errors". The state itself stays the feed's own newest pull, so a synced feed
 * never reads "Failed" because a refill or history part failed.
 */
function openErrorsText(errors: readonly FeedError[]): string | null {
  const open = errors.filter((e) => e.resolved_at === null);
  const [first] = open;
  if (first === undefined) return null;
  if (open.length === 1) return `1 open sync error (${pullKindText(first.kind)})`;
  return `${String(open.length)} open sync errors`;
}

function feedState(stream: FeedRow): string {
  switch (stream.health) {
    case "needs_attention":
      return stream.reason == null || stream.reason === ""
        ? "Needs attention"
        : `Needs attention: ${stream.reason}`;
    case "failed":
      return "Sync failed";
    case "retrying":
      return "Retrying";
    default:
      break;
  }
  if (stream.activity === "running") return "Syncing…";
  // P11.52: a feed that cannot have data for this connection is never scheduled; say why
  if (stream.not_scheduled != null) return `Not scheduled: ${stream.not_scheduled}`;
  const b = stream.backfill;
  if (b.pending > 0) {
    return `Importing history (${String(b.done)} of ${String(b.total)} parts)`;
  }
  if (stream.activity === "queued") {
    return stream.last_success_at === null ? "First sync queued" : "Sync queued";
  }
  if (stream.last_success_at === null) return "Waiting for first sync";
  return "Synced";
}

/** How to fix a feed a permanent error holds (P11.39), shown under its state; `null` otherwise. */
export function feedHint(stream: FeedRow): string | null {
  if (!stream.enabled || stream.health !== "needs_attention") return null;
  return stream.hint == null || stream.hint === "" ? null : stream.hint;
}

/** What kind of pull failed, in words (the job kinds of the scheduler). */
export function pullKindText(kind: string): string {
  switch (kind) {
    case "backfill":
      return "History import";
    case "gap_fill":
      return "Missing-day refill";
    case "pull":
      return "Scheduled sync";
    default:
      return feedName(kind);
  }
}

/** A feed's name inside a sentence: "customers", "SKAN postbacks". */
function feedWords(stream: string): string {
  const name = feedName(stream);
  const first = stream.split(/[_\s]+/).find((w) => w !== "") ?? "";
  return WORDS[first.toLowerCase()] === undefined
    ? name.charAt(0).toLowerCase() + name.slice(1)
    : name;
}

/**
 * The inline result of a passed "Test and save" (P13.22, V-33): "Key works · reads customers,
 * subscriptions and products" from the connection's turned-on feeds; just "Key works" without them.
 */
export function keyWorksText(streams: readonly Pick<StreamInfo, "name" | "enabled">[]): string {
  const names = streams.filter((s) => s.enabled).map((s) => feedWords(s.name));
  const last = names.at(-1);
  if (last === undefined) return "Key works";
  const list = names.length === 1 ? last : `${names.slice(0, -1).join(", ")} and ${last}`;
  return `Key works · reads ${list}`;
}
