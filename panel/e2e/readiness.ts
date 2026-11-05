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
}

type Json = Record<string, unknown>;

export function syncOf(readiness: Readiness, sync: Json, clock: Date): Json {
  const total = Math.max(2, Number(sync["feeds_total"] ?? 0));
  if (readiness === "queued") {
    return { ...sync, activity: "queued", has_data: false, feeds_done: 0, covered_through: null };
  }
  if (readiness === "running") {
    return {
      ...sync,
      activity: "running",
      has_data: false,
      feeds_total: total,
      feeds_done: 1,
      feeds_failed: 0,
      covered_through: null,
    };
  }
  return {
    ...sync,
    activity: "idle",
    has_data: true,
    feeds_total: total,
    feeds_done: total,
    feeds_failed: 0,
    covered_through: "2026-11-04",
    next_run_at: new Date(clock.getTime() + 180 * MINUTE).toISOString(),
    can_sync_now: true,
  };
}

const NO_BACKFILL = { total: 0, done: 0, failed: 0, pending: 0 };

/**
 * The data feed rows of a connection's detail for a readiness: queued, every feed on waits in the queue;
 * running, the first feed is done (the header's "1 of N"), the second runs, the rest wait; available,
 * every feed on synced 12 minutes ago. Feeds that are off stay off.
 */
export function streamsOf(readiness: Readiness, streams: readonly Json[], clock: Date): Json[] {
  const synced = new Date(clock.getTime() - 12 * MINUTE).toISOString();
  let on = 0;
  return streams.map((stream) => {
    if (stream["enabled"] !== true) return stream;
    const index = on++;
    const base = { ...stream, backfill: NO_BACKFILL };
    if (readiness === "available") return { ...base, activity: "idle", last_success_at: synced };
    if (readiness === "queued") return { ...base, activity: "queued", last_success_at: null };
    if (index === 0) return { ...base, activity: "idle", last_success_at: synced };
    return { ...base, activity: index === 1 ? "running" : "queued", last_success_at: null };
  });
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
  const id = object["connection_id"];
  if (typeof id !== "string" || !fake.tested.has(id)) return object;
  if (object["status"] === "untested") object["status"] = "active";
  const sync = object["sync"];
  if (fake.readiness !== null && sync !== null && typeof sync === "object") {
    object["sync"] = syncOf(fake.readiness, sync as Json, clock);
    if ("last_sync_at" in object) {
      object["last_sync_at"] =
        fake.readiness === "available"
          ? new Date(clock.getTime() - 12 * MINUTE).toISOString()
          : null;
    }
  }
  return object;
}
