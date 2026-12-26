// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import { type Fake, mirror, nameKey, type Readiness } from "../../e2e/readiness";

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
        feeds_retrying: 0,
        feeds_attention: 0,
        awaiting_publish: false,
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

  // P13.31: the stats card's Last sync and the header's next sync agree with the feed rows
  it("running: Last sync is the done feed's, never 'Never' next to a synced row", () => {
    const out = rewritten("running");
    const done = out.streams.find((s) => s.last_success_at !== null);
    expect(out.connection.last_sync_at).toBe(done?.last_success_at);
  });

  it("available: the next sync is the hourly feed's next run, not a later time", () => {
    const out = rewritten("available") as unknown as {
      connection: { sync: { next_run_at: string } };
    };
    const next = Date.parse(out.connection.sync.next_run_at);
    const hourlyNext = Date.parse("2026-11-05T13:48:00.000Z") + 60 * 60_000;
    expect(next).toBeLessThanOrEqual(hourlyNext);
    expect(next).toBeGreaterThan(CLOCK.getTime());
  });

  it("names the accounts the faked discovery reported on every read that shows them", () => {
    const fake: Fake = {
      tested: new Set(["conn-ads"]),
      sources: new Map(),
      readiness: null,
      names: new Map([[nameKey("conn-ads", "ad_account", "1234567890"), "Snap Notes Ads"]]),
    };
    const reads = {
      project: {
        bindings: [
          {
            connection_id: "conn-ads",
            selector_type: "ad_account",
            selector_value: "1234567890",
            name: null,
          },
        ],
      },
      page: {
        connection: { connection_id: "conn-ads", status: "active" },
        bindings: [{ selector_type: "ad_account", selector_value: "1234567890", name: null }],
      },
      guardrails: { connection_id: "conn-ads", account_id: "1234567890", account_name: null },
      kept: {
        connection_id: "conn-ads",
        selector_type: "ad_account",
        selector_value: "1234567890",
        name: "Backend name",
      },
    };
    const out = mirror(reads, fake, CLOCK) as {
      project: { bindings: { name: string }[] };
      page: { bindings: { name: string }[] };
      guardrails: { account_name: string };
      kept: { name: string };
    };
    expect(out.project.bindings[0]?.name).toBe("Snap Notes Ads");
    expect(out.page.bindings[0]?.name).toBe("Snap Notes Ads");
    expect(out.guardrails.account_name).toBe("Snap Notes Ads");
    expect(out.kept.name).toBe("Backend name");
  });

  it("leaves untested connections and a null readiness as the backend said", () => {
    const fake: Fake = { tested: new Set(), sources: new Map(), readiness: "available" };
    expect(mirror(detail(), fake, CLOCK)).toEqual(detail());
    const idle: Fake = { tested: new Set(["conn-rc"]), sources: new Map(), readiness: null };
    expect((mirror(detail(), idle, CLOCK) as { streams: unknown }).streams).toEqual(
      detail().streams,
    );
  });

  it("shows the sync errors the walk sets on a tested connection only (P15.06)", () => {
    const errors = [{ stream: "customers", failed_at: "2026-11-05T13:00:00Z", resolved_at: null }];
    const fake: Fake = {
      tested: new Set(["conn-rc"]),
      sources: new Map(),
      readiness: "available",
      errors,
    };
    expect((mirror(detail(), fake, CLOCK) as { errors: unknown[] }).errors).toEqual(errors);
    const untested: Fake = { ...fake, tested: new Set() };
    expect((mirror(detail(), untested, CLOCK) as { errors: unknown[] }).errors).toEqual(
      detail().errors,
    );
    fake.errors = null;
    expect((mirror(detail(), fake, CLOCK) as { errors: unknown[] }).errors).toEqual([]);
  });

  // P24.31 (INDIE-07, OPS-01): "No runs yet" beside a recent sync and an open error was impossible
  it("available with open errors: recent runs hold the synced pulls and a failed run per open error", () => {
    const errors = [
      {
        stream: "customers",
        kind: "gap_fill",
        window_start: "2026-11-01",
        window_end: "2026-11-01",
        failed_at: "2026-11-05T13:55:00Z",
        error: "500 internal error",
        error_kind: "pull",
        resolved_at: null,
      },
      {
        stream: "subscriptions",
        kind: "pull",
        window_start: null,
        window_end: null,
        failed_at: "2026-11-05T13:00:00Z",
        error: "401 token rejected",
        error_kind: "auth",
        resolved_at: "2026-11-05T13:20:00Z",
      },
    ];
    const input = detail() as Record<string, unknown>;
    (input["connection"] as { sync: Record<string, unknown> }).sync["waiting_for"] = "binding";
    (input["connection"] as { sync: Record<string, unknown> }).sync["waiting_part"] = "app";
    const fake: Fake = {
      tested: new Set(["conn-rc"]),
      sources: new Map(),
      readiness: "available",
      errors,
    };
    const out = mirror(input, fake, CLOCK) as {
      connection: { sync: { waiting_for: unknown; waiting_part: unknown } };
      recent_runs: {
        stream: string;
        status: string;
        kind: string;
        finished_at: string | null;
        error: string | null;
        error_kind: string | null;
      }[];
    };
    const runs = out.recent_runs;
    // three feeds on, one open error: the resolved error gives no failed run
    expect(runs).toHaveLength(4);
    expect(runs[0]).toMatchObject({
      stream: "customers",
      status: "failed",
      kind: "gap_fill",
      finished_at: "2026-11-05T13:55:00Z",
      error: "500 internal error",
      error_kind: "pull",
    });
    expect(runs.slice(1).map((r) => [r.stream, r.status, r.finished_at])).toEqual([
      ["customers", "done", "2026-11-05T13:48:00.000Z"],
      ["subscriptions", "done", "2026-11-05T13:48:00.000Z"],
      ["products", "done", "2026-11-05T13:48:00.000Z"],
    ]);
    expect(runs.filter((r) => r.stream === "off")).toEqual([]);
    expect(out.connection.sync.waiting_for).toBeNull();
    expect(out.connection.sync.waiting_part).toBeNull();
  });

  it("recent runs are newest first: the newest 10, then every older open error's failed run (P24.56)", () => {
    const many = Array.from({ length: 12 }, (_, i) => ({
      stream: "customers",
      kind: "pull",
      window_start: null,
      window_end: null,
      failed_at: new Date(CLOCK.getTime() - (i + 1) * 60_000).toISOString(),
      error: "503 try later",
      error_kind: "pull",
      resolved_at: null,
    }));
    const fake: Fake = {
      tested: new Set(["conn-rc"]),
      sources: new Map(),
      readiness: "available",
      errors: many,
    };
    const runs = (mirror(detail(), fake, CLOCK) as { recent_runs: { finished_at: string }[] })
      .recent_runs;
    // P24.56: every open error keeps its failed run, as the backend's recent_runs does
    expect(runs).toHaveLength(12);
    const times = runs.map((r) => Date.parse(r.finished_at));
    expect([...times].sort((a, b) => b - a)).toEqual(times);
    expect(runs[0]?.finished_at).toBe("2026-11-05T13:59:00.000Z");
  });

  it("keeps an open error's failed run older than 10 done runs of 11 feeds (P24.56)", () => {
    const input = detail() as Record<string, unknown>;
    input["streams"] = Array.from({ length: 11 }, (_, i) =>
      stream(`feed${String(i).padStart(2, "0")}`),
    );
    const fake: Fake = {
      tested: new Set(["conn-rc"]),
      sources: new Map(),
      readiness: "available",
      errors: [
        {
          stream: "feed00",
          kind: "gap_fill",
          window_start: "2026-11-01",
          window_end: "2026-11-01",
          failed_at: "2026-11-05T13:30:00Z",
          error: "500 internal error",
          error_kind: "pull",
          resolved_at: null,
        },
      ],
    };
    const runs = (
      mirror(input, fake, CLOCK) as { recent_runs: { status: string; finished_at: string }[] }
    ).recent_runs;
    expect(runs).toHaveLength(11);
    expect(runs.slice(0, 10).every((r) => r.status === "done")).toBe(true);
    expect(runs[10]).toMatchObject({ status: "failed", finished_at: "2026-11-05T13:30:00Z" });
  });

  // P24.57 (INDIE-15, XF-10): MIA never schedules a not-scheduled feed, so the capture invents no sync
  // or run for it, and a done run reports how many rows it read
  it("available: a not-scheduled feed has no sync and no run; every done run has rows", () => {
    const input = detail() as Record<string, unknown>;
    input["streams"] = [
      stream("customers"),
      { ...stream("subscriptions"), not_scheduled: "comes with the nightly customers scan" },
      stream("products"),
    ];
    const fake: Fake = { tested: new Set(["conn-rc"]), sources: new Map(), readiness: "available" };
    const out = mirror(input, fake, CLOCK) as {
      streams: { name: string; last_success_at: string | null }[];
      recent_runs: { stream: string; status: string; rows: number | null }[];
    };
    expect(out.streams.map((s) => [s.name, s.last_success_at])).toEqual([
      ["customers", "2026-11-05T13:48:00.000Z"],
      ["subscriptions", null],
      ["products", "2026-11-05T13:48:00.000Z"],
    ]);
    expect(out.recent_runs.map((r) => r.stream)).toEqual(["customers", "products"]);
    for (const run of out.recent_runs.filter((r) => r.status === "done")) {
      expect(run.rows).not.toBeNull();
      expect(run.rows).toBeGreaterThan(0);
    }
    const running = mirror(input, { ...fake, readiness: "running" }, CLOCK) as typeof out;
    expect(running.streams[1]?.last_success_at).toBeNull();
  });

  it("running clears the waiting part too; queued keeps the backend's runs", () => {
    const input = detail() as Record<string, unknown>;
    (input["connection"] as { sync: Record<string, unknown> }).sync["waiting_for"] = "binding";
    const fake: Fake = { tested: new Set(["conn-rc"]), sources: new Map(), readiness: "running" };
    const out = mirror(input, fake, CLOCK) as { connection: { sync: { waiting_for: unknown } } };
    expect(out.connection.sync.waiting_for).toBeNull();
    const queued = mirror(detail(), { ...fake, readiness: "queued" }, CLOCK) as Record<
      string,
      unknown
    >;
    expect(queued["recent_runs"]).toBeUndefined();
  });
});
