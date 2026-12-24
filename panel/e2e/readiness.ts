// SPDX-License-Identifier: AGPL-3.0-only

// The readiness rewrite of the capture harness (P13.24, P13.25 R-05): the reads of a tested connection
// show the chosen data readiness in the header and in every data feed row together, so a capture never
// shows "Data available" over feeds that still wait for their first sync. Pure, so a unit test checks it.

export type Readiness = "queued" | "running" | "available";

export const MINUTE = 60_000;

/** What the faked provider side has seen and what the readiness captures show. */
export interface Fake {
  /** connections whose (faked) test passed; their reads show the status the test gave */
  tested: Set<string>;
  /** the source of each connection the walk created */
  sources: Map<string, string>;
  /** the data readiness the reads of tested connections show; `null` leaves them as the backend says */
  readiness: Readiness | null;
  /**
   * The names the faked discovery reported, by `connection_id/selector_type/selector_value` (P13.31): the
   * backend never saw that discovery, so the reads show them where the backend would (bindings, accounts).
   */
  names?: Map<string, string>;
  /**
   * P15.06: the sync errors a tested connection's detail shows (open and resolved ones) for the sync errors
   * capture; `undefined` or `null` leaves them as the readiness or the backend says.
   */
  errors?: Json[] | null;
}

/** The key of a reported name in `Fake.names`. */
export function nameKey(connectionId: string, selectorType: string, selectorValue: string): string {
  return `${connectionId}/${selectorType}/${selectorValue}`;
}

/**
 * P13.31: the next run of the "available" captures is the earliest due feed: RevenueCat's hourly feed
 * synced 12 minutes ago runs again in 48, so the header never names a later time than a feed's next run.
 */
export const NEXT_RUN_MINUTES = 48;

type Json = Record<string, unknown>;

export function syncOf(readiness: Readiness, sync: Json, clock: Date): Json {
  const total = Math.max(2, Number(sync["feeds_total"] ?? 0));
  if (readiness === "queued") {
    return { ...sync, activity: "queued", has_data: false, feeds_done: 0, covered_through: null };
  }
  // P24.31: a feed that syncs or synced no longer waits for a part to be assigned
  const working = { ...sync, waiting_for: null, waiting_part: null };
  if (readiness === "running") {
    return {
      ...working,
      activity: "running",
      has_data: false,
      feeds_total: total,
      feeds_done: 1,
      feeds_failed: 0,
      feeds_retrying: 0,
      feeds_attention: 0,
      covered_through: null,
    };
  }
  return {
    ...working,
    activity: "idle",
    has_data: true,
    feeds_total: total,
    feeds_done: total,
    feeds_failed: 0,
    feeds_retrying: 0,
    feeds_attention: 0,
    covered_through: "2026-11-04",
    next_run_at: new Date(clock.getTime() + NEXT_RUN_MINUTES * MINUTE).toISOString(),
    can_sync_now: true,
  };
}

const NO_BACKFILL = { total: 0, done: 0, failed: 0, pending: 0 };

/**
 * The data feed rows of a connection's detail for a readiness: queued, every feed on waits in the queue;
 * running, the first feed is done (the header's "1 of N"), the second runs, the rest wait; available,
 * every feed on synced 12 minutes ago. Feeds that are off stay off. P24.57: a feed MIA never schedules
 * (`not_scheduled`) has no sync of its own, so it keeps `last_success_at` null in every readiness.
 */
export function streamsOf(readiness: Readiness, streams: readonly Json[], clock: Date): Json[] {
  const synced = new Date(clock.getTime() - 12 * MINUTE).toISOString();
  let on = 0;
  return streams.map((stream) => {
    if (stream["enabled"] !== true) return stream;
    if (stream["not_scheduled"] != null) return { ...stream, last_success_at: null };
    const index = on++;
    const base = { ...stream, backfill: NO_BACKFILL };
    if (readiness === "available") return { ...base, activity: "idle", last_success_at: synced };
    if (readiness === "queued") return { ...base, activity: "queued", last_success_at: null };
    if (index === 0) return { ...base, activity: "idle", last_success_at: synced };
    return { ...base, activity: index === 1 ? "running" : "queued", last_success_at: null };
  });
}

/** The most runs `connection_get` lists (backend `recent_runs`). */
const RUNS_LIMIT = 10;

/**
 * P24.31 (INDIE-07, OPS-01): the recent runs of an "available" connection, so a capture never shows
 * "No runs yet" beside a recent sync and an open error: one done pull per feed that is on, 12 minutes
 * ago, and one failed run per open sync error at its failure time; newest first, at most 10.
 * P24.56: as the backend's `recent_runs`, the newest 10 runs plus every open error's failed run that is
 * not among them, so a failure older than 10 done runs stays listed.
 * P24.57: a feed MIA never schedules gets no run, and a done run reports a row count as the backend's
 * runs do since P24.18 (a fixed, made-up count per feed).
 */
export function runsOf(streams: readonly Json[], errors: unknown, clock: Date): Json[] {
  const synced = new Date(clock.getTime() - 12 * MINUTE).toISOString();
  const failed = (Array.isArray(errors) ? (errors as Json[]) : [])
    .filter((e) => e["resolved_at"] == null && typeof e["failed_at"] === "string")
    .map((e) => ({
      stream: e["stream"],
      kind: e["kind"] ?? "pull",
      status: "failed",
      started_at: e["failed_at"],
      finished_at: e["failed_at"],
      window_start: e["window_start"] ?? null,
      window_end: e["window_end"] ?? null,
      error: e["error"] ?? null,
      error_kind: e["error_kind"] ?? null,
      rows: null,
    }));
  const done = streams
    .filter((s) => s["enabled"] === true && s["not_scheduled"] == null)
    .map((s, index) => ({
      stream: s["name"],
      kind: "pull",
      status: "done",
      started_at: synced,
      finished_at: synced,
      window_start: null,
      window_end: null,
      error: null,
      error_kind: null,
      rows: 120 + 37 * index,
    }));
  const at = (run: Json) => Date.parse(String(run["finished_at"]));
  const newest = [...failed, ...done].sort((a, b) => at(b) - at(a)).slice(0, RUNS_LIMIT);
  const older = failed.filter((run) => !newest.includes(run));
  return [...newest, ...older];
}

/** A JSON value with every tested connection's status and data readiness shown as the fake left them. */
export function mirror(value: unknown, fake: Fake, clock: Date): unknown {
  if (Array.isArray(value)) return value.map((v) => mirror(v, fake, clock));
  if (value === null || typeof value !== "object") return value;
  const entries = Object.entries(value).map(([k, v]) => [k, mirror(v, fake, clock)] as const);
  const object: Json = Object.fromEntries(entries);
  // a connection's detail: its feed rows follow the same readiness as its header (R-05)
  const connection = object["connection"] as Json | undefined;
  const streams = object["streams"];
  if (
    fake.readiness !== null &&
    connection !== undefined &&
    typeof connection["connection_id"] === "string" &&
    fake.tested.has(connection["connection_id"]) &&
    Array.isArray(streams)
  ) {
    object["streams"] = streamsOf(fake.readiness, streams as Json[], clock);
    object["errors"] = [];
  }
  if (
    fake.errors != null &&
    connection !== undefined &&
    typeof connection["connection_id"] === "string" &&
    fake.tested.has(connection["connection_id"]) &&
    Array.isArray(object["errors"])
  ) {
    object["errors"] = fake.errors;
  }
  if (
    fake.readiness === "available" &&
    connection !== undefined &&
    typeof connection["connection_id"] === "string" &&
    fake.tested.has(connection["connection_id"]) &&
    Array.isArray(object["streams"])
  ) {
    object["recent_runs"] = runsOf(object["streams"] as Json[], object["errors"], clock);
  }
  nameParts(object, fake);
  const id = object["connection_id"];
  if (typeof id !== "string" || !fake.tested.has(id)) return object;
  if (object["status"] === "untested") object["status"] = "active";
  const sync = object["sync"];
  if (fake.readiness !== null && sync !== null && typeof sync === "object") {
    object["sync"] = syncOf(fake.readiness, sync as Json, clock);
    if ("last_sync_at" in object) {
      // P13.31: the stats card's Last sync is the newest feed row's: "running" has its first feed done
      object["last_sync_at"] =
        fake.readiness === "queued" ? null : new Date(clock.getTime() - 12 * MINUTE).toISOString();
    }
  }
  return object;
}

/**
 * The reported names on the reads the backend would name them on (P13.31): a project's bindings
 * (`connection_id` on each), a connection detail's bindings (under its `connection`) and the Guardrails
 * accounts (`account_id`, `account_name`). A name the backend already has stays.
 */
function nameParts(object: Json, fake: Fake): void {
  const names = fake.names;
  if (names === undefined || names.size === 0) return;
  const id = object["connection_id"];
  if (typeof id === "string") {
    const type = object["selector_type"];
    const value = object["selector_value"];
    if (typeof type === "string" && typeof value === "string" && object["name"] == null) {
      const name = names.get(nameKey(id, type, value));
      if (name !== undefined) object["name"] = name;
    }
    const account = object["account_id"];
    if (typeof account === "string" && object["account_name"] == null) {
      const name = names.get(nameKey(id, "ad_account", account));
      if (name !== undefined) object["account_name"] = name;
    }
  }
  const connection = object["connection"] as Json | undefined;
  const bindings = object["bindings"];
  if (connection === undefined || typeof connection["connection_id"] !== "string") return;
  if (!Array.isArray(bindings)) return;
  const owner = connection["connection_id"];
  object["bindings"] = (bindings as Json[]).map((b) => {
    if (b["name"] != null || typeof b["selector_type"] !== "string") return b;
    const name = names.get(nameKey(owner, b["selector_type"], String(b["selector_value"])));
    return name === undefined ? b : { ...b, name };
  });
}
