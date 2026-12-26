// SPDX-License-Identifier: AGPL-3.0-only

import type {
  ConnectionSummary,
  OutboundSource,
  SourceCard,
  SyncInfo,
  UnassignedList,
  WarehousePublish,
} from "@/api/client";
import { aheadText, ageText, localTitle, utcDay } from "@/lib/time";
import { connectionsState, LEVEL_TEXT } from "@/sources/shared";

/**
 * How a connection's status reads: one icon kind and words, never colour alone (P13.25, R-13: one
 * status model for every screen). The credential state (no credential, needs sign-in, key not tested,
 * rejected, expiring) comes first; an accepted key then reads its data state (P13.18): Key verified →
 * First sync queued → Syncing → Data available, or Sync failed while a data feed's newest scheduled or
 * manual pull failed (P13.25, P11.54), Retrying while every failed feed's own pull runs or waits again,
 * or "Waits for a property to be assigned" while nothing of a bound-part source is assigned (P11.51).
 * There is no bare "Connected".
 */
export type HealthKind =
  | "demo"
  | "failed"
  | "retrying"
  | "binding"
  | "data"
  | "unpublished"
  | "syncing"
  | "queued"
  | "verified"
  | "needs_sign_in"
  | "attention"
  | "expiring"
  | "untested"
  | "no_credential"
  | "off";

/** Every status word of the one model, in the order a source moves through them (docs/panel/panel.md). */
/** The id prefix of a built-in connection (`mia.state.builtin`, P14.06). */
export const BUILTIN_PREFIX = "builtin-";

export const STATUS_WORDS = {
  needs_sign_in: "Needs sign-in",
  untested: "Key not tested",
  verified: "Key verified",
  queued: "First sync queued",
  syncing: "Syncing",
  data: "Data available",
  unpublished: "Synced, not yet published",
  failed: "Sync failed",
  retrying: "Retrying",
  demo: "Demo data",
  off: "Off",
} as const;

/** The classified reason of a failed publish (P11.32) in words. */
export const PUBLISH_REASON_TEXT: Readonly<
  Record<NonNullable<WarehousePublish["reason"]>, string>
> = {
  open_file_limit: "too many open files",
  disk_full: "the disk is full",
  model_error: "a warehouse model failed",
  other: "the warehouse rebuild failed",
};

/** Why Test is off before an OAuth sign-in (P13.31): the page and the provider dialog say the same. */
export function testBlockedText(source: string): string {
  return `Sign in with ${signInProvider(source)} first: Test checks the signed-in account.`;
}

/** The newest successful pull among the data feed rows (ISO 8601 UTC), `null` before the first one. */
export function newestFeedSync(
  streams: readonly { last_success_at: string | null }[],
): string | null {
  let newest: string | null = null;
  for (const s of streams) {
    if (s.last_success_at === null) continue;
    if (newest === null || Date.parse(s.last_success_at) > Date.parse(newest)) {
      newest = s.last_success_at;
    }
  }
  return newest;
}

/** The provider an OAuth-user source signs in with ("Sign in with Google"). */
export function signInProvider(source: string): string {
  return SIGN_IN_PROVIDERS[source] ?? "Google";
}

const SIGN_IN_PROVIDERS: Readonly<Record<string, string>> = { tiktok_ads: "TikTok" };

export interface Health {
  kind: HealthKind;
  text: string;
}

export type HealthInput = Pick<
  ConnectionSummary,
  "status" | "expires_at" | "credential_set" | "sync" | "needs_sign_in" | "demo"
> &
  Partial<Pick<ConnectionSummary, "connection_id">>;

/**
 * A connection's status for the Connections list and the detail header (P13.10, P13.18). It follows
 * the catalog tile's rule (`connectionsState`: a rejected key needs attention, an expired token says
 * so, one expiring within 30 days says in how many days) and adds the states a tile never shows: no
 * credential saved yet (or "Disconnected" after Disconnect deleted it, P13.19), a saved credential that has not passed a test (`untested`), and for an accepted
 * key its data state (`dataState`).
 */
export function connectionHealth(c: HealthInput, now: Date = new Date()): Health {
  // P13.27 (R-04): the demo data set's connections have data but no credential and never sync
  if (c.demo) return { kind: "demo", text: STATUS_WORDS.demo };
  // P14.06: a built-in source (ECB rates) has no credential and is always on
  if (c.connection_id?.startsWith(BUILTIN_PREFIX) === true) return builtinHealth(c.sync);
  if (c.status === "disconnected" && !c.credential_set) {
    return { kind: "no_credential", text: "Disconnected" };
  }
  if (!c.credential_set) return { kind: "no_credential", text: "No credential" };
  const state = connectionsState([c], now);
  if (state === null) return { kind: "no_credential", text: "No credential" };
  if (state.tone === "destructive") return { kind: "attention", text: state.text };
  if (state.tone === "warning") return { kind: "expiring", text: state.text };
  if (c.needs_sign_in) return { kind: "needs_sign_in", text: STATUS_WORDS.needs_sign_in };
  if (c.status === "untested") return { kind: "untested", text: STATUS_WORDS.untested };
  return dataState(c.sync);
}

/**
 * The built-in ECB exchange rates (P14.06): no credential and always on, so their tile reads the
 * connection's data state only. A held feed (the egress host unreachable, say) needs attention.
 */
export function builtinHealth(sync: SyncInfo): Health {
  if (sync.feeds_attention > 0) return { kind: "attention", text: "Needs attention" };
  const state = dataState(sync);
  // P24.96: it holds no key, so "Key verified" (nothing synced, queued or scheduled) is an idle built-in
  // source: off while only demo data is here or before the first real source (P24.85), never Fresh
  return state.kind === "verified" ? { kind: "off", text: STATUS_WORDS.off } : state;
}

/**
 * The key's state where the data state is not at hand (the provider dialog's Manage view, P13.19,
 * V-22): words with a badge tone, never the raw status ("active").
 */
export function keyState(
  c: Pick<ConnectionSummary, "status" | "expires_at" | "credential_set" | "needs_sign_in">,
  now: Date = new Date(),
): Health {
  if (!c.credential_set) {
    return {
      kind: "no_credential",
      text: c.status === "disconnected" ? "Disconnected" : "No credential",
    };
  }
  const state = connectionsState([c], now);
  if (state?.tone === "destructive") return { kind: "attention", text: state.text };
  if (state?.tone === "warning") return { kind: "expiring", text: state.text };
  if (c.needs_sign_in) return { kind: "needs_sign_in", text: STATUS_WORDS.needs_sign_in };
  if (c.status === "untested") return { kind: "untested", text: STATUS_WORDS.untested };
  return { kind: "verified", text: STATUS_WORDS.verified };
}

/**
 * The data state of an accepted key (P11.54 order): a data feed's newest scheduled or manual pull failed
 * ("Sync failed", P13.25; "Retrying" while every failed feed's own pull is queued or running again),
 * nothing is assigned yet (P11.51), the first sync (queued, running, not yet published), data arrived,
 * or none of these yet ("Key verified": nothing promises a start). A backfill or gap-fill part never
 * changes it, and another feed's job never hides a failure. Feeds a permanent error holds (P11.39) add
 * "· 1 feed needs attention" to the words.
 */
export function dataState(sync: SyncInfo): Health {
  const state = baseDataState(sync);
  const held = sync.feeds_attention;
  // `> 0` also reads a summary without the count (an older server) as none
  if (!(held > 0) || state.kind === "binding") return state;
  return {
    kind: state.kind,
    text: `${state.text} · ${String(held)} ${held === 1 ? "feed needs" : "feeds need"} attention`,
  };
}

function baseDataState(sync: SyncInfo): Health {
  if (syncFailed(sync)) {
    return sync.feeds_retrying >= sync.feeds_failed
      ? { kind: "retrying", text: STATUS_WORDS.retrying }
      : { kind: "failed", text: STATUS_WORDS.failed };
  }
  // P11.51: nothing of the connection is bound, so nothing is scheduled until a part is assigned
  if (sync.waiting_for === "binding") return { kind: "binding", text: bindingText(sync) };
  if (sync.has_data) return { kind: "data", text: STATUS_WORDS.data };
  // P11.50: pulled, but the warehouse has not published it, so agents do not see it yet
  if (sync.awaiting_publish) return { kind: "unpublished", text: STATUS_WORDS.unpublished };
  if (sync.activity === "running") return { kind: "syncing", text: STATUS_WORDS.syncing };
  if (sync.activity === "queued" || sync.next_run_at !== null) {
    return { kind: "queued", text: STATUS_WORDS.queued };
  }
  return { kind: "verified", text: STATUS_WORDS.verified };
}

/**
 * "Waits for a property to be assigned" (P11.51, the panel glossary's word for a binding): the source
 * pulls only the parts assigned to a project (a GA4 property, a RevenueCat project) and none of this
 * connection is; the page's Assign action fixes it.
 */
export function bindingText(sync: Pick<SyncInfo, "waiting_part">): string {
  return `Waits for a ${sync.waiting_part ?? "part"} to be assigned`;
}

/**
 * A data feed's newest scheduled or manual pull failed (P11.54): whatever else of the connection runs,
 * a backfill chunk included, the failure stands until that feed's own pull succeeds.
 */
export function syncFailed(sync: SyncInfo): boolean {
  return sync.feeds_failed > 0;
}

/** The incremental lane's activity (P11.37): scheduled and manual pulls only, never a backfill chunk. */
export function incrementalActivity(sync: SyncInfo): SyncInfo["activity"] {
  return sync.incremental?.activity ?? sync.activity;
}

/** The next scheduled pull (P11.54: "Next sync" is a time, never "Syncing now"). */
export function nextScheduled(sync: SyncInfo): string | null {
  return sync.incremental?.next_run_at ?? sync.next_run_at;
}

/**
 * The history import's progress (P11.54, from P11.37's history lane): "Importing history: 120 of 400
 * parts (30%)", with "· 3 parts failed" when some failed; `null` once nothing is left to import. Queue
 * counts only, never a metric (U-01).
 */
export function historyLine(sync: SyncInfo): string | null {
  const h = sync.history;
  if (h === undefined || h.pending <= 0) return null;
  const total = h.done + h.failed + h.pending;
  const percent = Math.floor((h.done / total) * 100);
  const failed =
    h.failed > 0 ? ` · ${String(h.failed)} ${h.failed === 1 ? "part" : "parts"} failed` : "";
  return `Importing history: ${String(h.done)} of ${String(total)} parts (${String(percent)}%)${failed}`;
}

/** A demo connection's Sync line (P13.27). */
export const DEMO_NO_SYNC = "Sample data, never syncs";

/**
 * A demo connection of a source MIA cannot connect for real in this version (Meta Ads, TikTok Ads, P24.55):
 * its Sync line and its catalog tile say so instead of a bare "Demo data".
 */
export const DEMO_ONLY_TEXT = "Demo data only: not available in this version";

/** P24.85: the built-in ECB pull is off while only the demo's data is here. */
export const BUILTIN_DEMO_TEXT =
  "Built in · off while only demo data is here: the demo uses its own sample rates";
/** P24.85: the built-in ECB pull waits for the install's first real source. */
export const BUILTIN_NO_SOURCE_TEXT = "Built in · starts when you connect your first source";
/** P24.55: a start without MIA's scheduler adds no built-in connection. */
export const BUILTIN_NOT_ADDED_TEXT = "Built in · starts with MIA's scheduler";

/**
 * Why a built-in source is off, from its Outbound calls row (`off_reason`, the same reason `settings_get`
 * serves the agent); `null` when it is on or the reason is not a built-in one. The Connections Sync cell
 * and the catalog's ECB tile both say this.
 */
export function builtinOffText(reason: OutboundSource["off_reason"] | undefined): string | null {
  if (reason === "demo") return BUILTIN_DEMO_TEXT;
  if (reason === "no_source_yet") return BUILTIN_NO_SOURCE_TEXT;
  if (reason === "not_added") return BUILTIN_NOT_ADDED_TEXT;
  return null;
}

/**
 * Why a connection has no next sync, or `null` when it has one or a sync is under way (P13.25, R-02):
 * "Waits for Google sign-in", "Paused" (every data feed off), "Waits for a working key"…, never a bare
 * "Not scheduled". A built-in connection with no next run says why from its Outbound calls row
 * (`builtinReason`, P24.85).
 */
export function noSyncReason(
  c: HealthInput &
    Pick<ConnectionSummary, "source"> &
    Partial<Pick<ConnectionSummary, "available_in_this_version">>,
  now: Date = new Date(),
  builtinReason: OutboundSource["off_reason"] = null,
): string | null {
  if (c.demo) return c.available_in_this_version === false ? DEMO_ONLY_TEXT : DEMO_NO_SYNC;
  if (c.sync.activity !== "idle" || c.sync.next_run_at !== null) return null;
  if (c.connection_id?.startsWith(BUILTIN_PREFIX) === true) {
    const off = builtinOffText(builtinReason);
    if (off !== null) return off;
  }
  const health = connectionHealth(c, now);
  switch (health.kind) {
    case "no_credential":
      return "Waits for a saved key";
    case "needs_sign_in":
      return `Waits for ${signInProvider(c.source)} sign-in`;
    case "untested":
      return "Waits for a key test";
    case "attention":
      return "Waits for a working key";
    case "binding":
      return health.text;
    default:
      break;
  }
  if (c.sync.feeds_total === 0) return "Paused: every data feed is off";
  return "Not planned yet; use Sync now";
}

// a problem first (the one the owner must fix), then the furthest data state
const HEALTH_RANK: Readonly<Record<HealthKind, number>> = {
  attention: 0,
  expiring: 1,
  needs_sign_in: 2,
  untested: 3,
  failed: 4,
  retrying: 5,
  binding: 6,
  data: 7,
  unpublished: 8,
  demo: 9,
  syncing: 10,
  queued: 11,
  verified: 12,
  off: 13,
  no_credential: 14,
};

/**
 * The state of several connections of one source (a catalog tile, a project's source row): the one
 * that needs the owner first, else the furthest data state; `null` for none.
 */
export function combinedHealth(
  list: readonly HealthInput[],
  now: Date = new Date(),
): Health | null {
  const [first] = list
    .map((c) => connectionHealth(c, now))
    .sort((a, b) => HEALTH_RANK[a.kind] - HEALTH_RANK[b.kind]);
  return first ?? null;
}

/**
 * A catalog tile's state (P13.25, R-02): the same words as everywhere else, never "Connected". With
 * the connections' summaries at hand it reads their data state; without them (still loading) the
 * card's own fields say the key state. `null` while the source has no saved credential.
 */
export function cardHealth(
  card: SourceCard,
  summaries: readonly ConnectionSummary[] | undefined,
  now: Date = new Date(),
): Health | null {
  const byId = new Map((summaries ?? []).map((c) => [c.connection_id, c]));
  const connected = card.connections.filter(
    (c) => c.credential_set || byId.get(c.connection_id)?.demo === true,
  );
  if (connected.length === 0) return null;
  const full = connected.map((c) => byId.get(c.connection_id));
  if (full.every((c) => c !== undefined)) return combinedHealth(full, now);
  const [first] = connected
    .map((c) => keyState(c, now))
    .sort((a, b) => HEALTH_RANK[a.kind] - HEALTH_RANK[b.kind]);
  return first ?? null;
}

/** A line of text with a hover title (the reader's own time, P24.22), when it names a time. */
export interface TimedText {
  text: string;
  title?: string;
}

/**
 * When the next scheduled sync runs (P24.22): the UTC time with how far off it is
 * ("2026-12-23 12:48 UTC (in about 48 min)"); the title holds the reader's own time. A moment that has
 * passed reads "any moment now": the scheduler queues it on its next tick.
 */
export function nextRunText(at: string, now: Date = new Date()): TimedText {
  return { text: aheadText(at, now), title: localTitle(at) };
}

/**
 * The planned run is due now or within a minute (P13.31): the scheduler queues it on its next tick, so
 * the panel says "in a moment" instead of a clock time that has passed.
 */
export function startsSoon(at: string, now: Date = new Date()): boolean {
  return new Date(at).getTime() - now.getTime() <= MINUTE;
}

/**
 * The one sync line shown wherever a connection appears (P13.18, V-01), or `null` when the credential
 * itself is the problem (no credential, not tested, rejected, expired): the status badge says that.
 *
 * - needs sign-in: "Syncs after Google sign-in";
 * - first sync planned: "Starts 2026-12-23 15:20 UTC (in about 20 min)"; queued: "Starts in a moment" (the badge
 *   says "First sync queued", R-25); none planned: "Waiting for first sync" or "Paused…";
 * - running: "Syncing… 1 of 2 data feeds";
 * - data: "Data through 2026-10-30 · last sync 12 min ago · next sync 2026-12-23 15:20 UTC (in about 3 h)", or
 *   "· syncing now" while a sync runs.
 */
export function syncLine(
  c: HealthInput & Pick<ConnectionSummary, "last_sync_at" | "source">,
  now: Date = new Date(),
): TimedText | null {
  const health = connectionHealth(c, now);
  if (health.kind === "needs_sign_in") {
    return { text: `Syncs after ${signInProvider(c.source)} sign-in` };
  }
  if (
    ![
      "failed",
      "retrying",
      "data",
      "unpublished",
      "syncing",
      "queued",
      "verified",
      "expiring",
    ].includes(health.kind)
  ) {
    return null;
  }
  const { sync } = c;
  const next = sync.next_run_at === null ? null : nextRunText(sync.next_run_at, now);
  // P11.50: a pull that finished but is not published yet is past the first sync too
  const pulled = sync.has_data || sync.awaiting_publish;
  if (!pulled && syncFailed(sync)) {
    // P13.25: the badge says "Sync failed"; the line says how much failed and when MIA tries again
    const failed = `First sync failed for ${String(sync.feeds_failed)} of ${String(sync.feeds_total)} data ${sync.feeds_total === 1 ? "feed" : "feeds"}`;
    if (sync.activity === "queued") return { text: `${failed} · retry queued` };
    if (next !== null) {
      return { text: `${failed} · next try ${next.text}`, ...withTitle(next.title) };
    }
    return { text: failed };
  }
  if (!pulled) {
    if (sync.activity === "running") {
      return {
        text: `Syncing… ${String(sync.feeds_done)} of ${String(sync.feeds_total)} data ${sync.feeds_total === 1 ? "feed" : "feeds"}`,
      };
    }
    // R-25: the badge already says "First sync queued"; the line adds only when it starts
    if (sync.activity === "queued") return { text: "Starts in a moment" };
    if (sync.next_run_at !== null && startsSoon(sync.next_run_at, now)) {
      return { text: "Starts in a moment", ...withTitle(next?.title) };
    }
    if (next !== null) return { text: `Starts ${next.text}`, ...withTitle(next.title) };
    return {
      text: sync.feeds_total === 0 ? "Paused: every data feed is off" : "Waiting for first sync",
    };
  }
  // P11.54: past the first sync the line follows the incremental lane only; a backfill chunk that
  // starts or stops never changes it ("Importing history" is its own line on the connection page)
  const lane = incrementalActivity(sync);
  const scheduled = nextScheduled(sync);
  const upcoming = scheduled === null ? null : nextRunText(scheduled, now);
  const last = sync.incremental?.last_success_at ?? c.last_sync_at;
  const parts: string[] = [];
  if (sync.covered_through !== null) parts.push(`Data through ${utcDay(sync.covered_through)}`);
  if (last !== null) parts.push(`last sync ${ageText(last, now)}`);
  if (syncFailed(sync)) {
    parts.push(
      `${String(sync.feeds_failed)} data ${sync.feeds_failed === 1 ? "feed" : "feeds"} failed`,
    );
  }
  if (lane === "running") parts.push("syncing now");
  else if (lane === "queued") parts.push("sync queued");
  else if (upcoming !== null) parts.push(`next sync ${upcoming.text}`);
  const text = parts.join(" · ");
  const title = lane === "idle" && upcoming !== null ? upcoming.title : undefined;
  return {
    text: text.charAt(0).toUpperCase() + text.slice(1),
    ...withTitle(title),
  };
}

/**
 * The Done step's sync sentence (P13.18): from the connection's own state, never a promise the
 * scheduler has not made. The start time reads in UTC (P24.22).
 */
export function firstSyncText(sync: SyncInfo | undefined, now: Date = new Date()): string {
  if (sync === undefined) return "Checking when the first sync starts…";
  if (!sync.has_data && !sync.awaiting_publish && syncFailed(sync)) {
    return "The first sync failed: open the connection to see why, or use Sync now to try again.";
  }
  if (sync.has_data) return "Its data is available.";
  if (sync.awaiting_publish) return "Its data has synced and is not published to agents yet.";
  if (sync.activity === "running") return "The first sync is running.";
  if (sync.activity === "queued") return "The first sync is queued and starts in a moment.";
  if (sync.next_run_at === null) {
    return "No first sync is planned yet: use Sync now to start it.";
  }
  // P13.31 (R-06): a key that just passed its test has its first sync planned for now
  if (startsSoon(sync.next_run_at, now)) return "The first sync starts in a moment.";
  return `The first sync starts at ${nextRunText(sync.next_run_at, now).text}.`;
}

/**
 * A source's first-sync line on Projects, Overview and Done (P13.25, R-06): "First sync at 2:00 PM
 * (in about 20 min)", "First sync starts in a moment", "First sync running", "First sync failed", or
 * `null` once it has data or when the credential is the problem.
 */
export function firstSyncLine(
  c: HealthInput & Pick<ConnectionSummary, "display_name" | "source">,
  now: Date = new Date(),
): string | null {
  const health = connectionHealth(c, now);
  if (health.kind === "needs_sign_in") return `Syncs after ${signInProvider(c.source)} sign-in`;
  if (health.kind === "failed") {
    return c.sync.has_data || c.sync.awaiting_publish ? null : "First sync failed";
  }
  if (!["queued", "syncing", "verified"].includes(health.kind)) return null;
  if (c.sync.activity === "running") return "First sync running";
  if (c.sync.activity === "queued") return "First sync starts in a moment";
  if (c.sync.next_run_at !== null) {
    return startsSoon(c.sync.next_run_at, now)
      ? "First sync starts in a moment"
      : `First sync at ${nextRunText(c.sync.next_run_at, now).text}`;
  }
  return `Waiting for ${c.display_name}'s first sync`;
}

function withTitle(title: string | undefined): { title?: string } {
  return title === undefined ? {} : { title };
}

/** The kind badge: Shared (connect once, assign to projects) or Project-only (ADR-0021 words of P13.07). */
export function kindText(level: ConnectionSummary["level"]): string {
  return LEVEL_TEXT[level].name;
}

const MINUTE = 60_000;

/**
 * The projects a connection serves (P13.25, R-03): a project-only connection belongs to its owner
 * project even without a binding; "Not assigned" only for a shared connection no project uses yet.
 */
export function connectionProjects(
  connection: Pick<ConnectionSummary, "level" | "owner_project_id" | "projects">,
  projectNames: ReadonlyMap<string, string>,
): { project_id: string; name: string }[] {
  const listed = connection.projects.map((p) => ({ project_id: p.project_id, name: p.name }));
  const owner = connection.owner_project_id;
  if (
    connection.level === "project" &&
    owner !== null &&
    !listed.some((p) => p.project_id === owner)
  ) {
    return [{ project_id: owner, name: projectNames.get(owner) ?? "Its project" }, ...listed];
  }
  return listed;
}

/** How many items of the published warehouse wait for a project (the Unassigned lists). */
export function unassignedCount(list: UnassignedList | undefined): number {
  if (list === undefined) return 0;
  return list.campaigns.length + list.store_apps.length + list.ad_units.length;
}
