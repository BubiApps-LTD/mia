// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import { type Fake, mirror, type Readiness } from "../../e2e/readiness";

// P13.25, R-05: the capture harness rewrote only the connection's header state, so a capture showed
// "Data available · last sync 12 min ago" over feed rows that all said "Waiting for first sync · Never".
// The rewrite now moves each feed's last success, history import and running flag with the header.

const CLOCK = new Date("2026-11-05T14:00:00Z");

function stream(name: string, enabled = true) {
  return {
    name,
    enabled,
    last_success_at: null,
    activity: "idle",
    backfill: { total: 4, done: 1, failed: 0, pending: 3 },
  };
}

function detail() {
  return {
    connection: {
      connection_id: "conn-rc",
      status: "untested",
      last_sync_at: null,
      sync: {
        activity: "idle",
        has_data: false,
        feeds_total: 3,
        feeds_done: 0,
        feeds_failed: 0,
        next_run_at: null,
        covered_through: null,
        can_sync_now: true,
      },
    },
    streams: [
      stream("customers"),
      stream("subscriptions"),
      stream("products"),
      stream("off", false),
    ],
    errors: [{ stream: "customers", failed_at: "2026-11-05T13:00:00Z" }],
  };
}

function rewritten(readiness: Readiness) {
  const fake: Fake = { tested: new Set(["conn-rc"]), sources: new Map(), readiness };
  return mirror(detail(), fake, CLOCK) as {
    connection: { status: string; last_sync_at: string | null; sync: { activity: string } };
    streams: { activity: string; last_success_at: string | null; backfill: { pending: number } }[];
    errors: unknown[];
  };
}

describe("capture readiness rewrite (R-05)", () => {
  it("available: the header and every feed that is on synced together", () => {
    const out = rewritten("available");
    expect(out.connection.status).toBe("active");
    expect(out.connection.last_sync_at).toBe("2026-11-05T13:48:00.000Z");
    const on = out.streams.slice(0, 3);
    expect(on.map((s) => s.last_success_at)).toEqual(Array(3).fill("2026-11-05T13:48:00.000Z"));
    expect(on.every((s) => s.activity === "idle" && s.backfill.pending === 0)).toBe(true);
    expect(out.errors).toEqual([]);
    // a feed that is off stays as it was
    expect(out.streams[3]).toEqual(stream("off", false));
  });

  it("running: one feed done, one running, the rest queued, as the header's '1 of N' says", () => {
    const out = rewritten("running");
    expect(out.connection.sync.activity).toBe("running");
    expect(out.streams.slice(0, 3).map((s) => [s.activity, s.last_success_at !== null])).toEqual([
      ["idle", true],
      ["running", false],
      ["queued", false],
    ]);
  });

  it("queued: every feed that is on waits in the queue, none has synced", () => {
    const out = rewritten("queued");
    expect(out.connection.sync.activity).toBe("queued");
    expect(out.connection.last_sync_at).toBeNull();
    expect(out.streams.slice(0, 3).map((s) => [s.activity, s.last_success_at])).toEqual(
      Array(3).fill(["queued", null]),
    );
  });

  it("leaves untested connections and a null readiness as the backend said", () => {
    const fake: Fake = { tested: new Set(), sources: new Map(), readiness: "available" };
    expect(mirror(detail(), fake, CLOCK)).toEqual(detail());
    const idle: Fake = { tested: new Set(["conn-rc"]), sources: new Map(), readiness: null };
    expect((mirror(detail(), idle, CLOCK) as { streams: unknown }).streams).toEqual(
      detail().streams,
    );
  });
});
