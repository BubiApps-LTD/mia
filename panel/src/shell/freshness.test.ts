// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import type { HealthKind } from "@/connections/state";
import {
  FRESHNESS_BUCKETS,
  FRESHNESS_STATES,
  freshnessBucket,
  failingTitle,
  summarizeFreshness,
} from "@/shell/freshness";

// P24.01 (ADR-0060, J-16, J-21): the top-bar freshness pill. Expected buckets are the defaults of
// docs/product/public-readiness-panel-readme-tasks.md ("Defaults taken where the plan was silent").

const EXPECTED: Record<HealthKind, string> = {
  verified: "fresh",
  data: "fresh",
  syncing: "fresh",
  queued: "fresh",
  unpublished: "quiet",
  binding: "quiet",
  untested: "quiet",
  expiring: "quiet",
  failed: "failing",
  retrying: "failing",
  attention: "failing",
  needs_sign_in: "failing",
  no_credential: "off",
  off: "off",
  demo: "demo",
};

describe("freshnessBucket", () => {
  it("maps every HealthKind to exactly one bucket", () => {
    for (const [kind, bucket] of Object.entries(EXPECTED)) {
      expect(freshnessBucket(kind).bucket, kind).toBe(bucket);
    }
    // the four pill states plus the separate demo segment, nothing else
    expect([...FRESHNESS_BUCKETS].sort()).toEqual(["demo", "failing", "fresh", "off", "quiet"]);
    expect([...FRESHNESS_STATES]).toEqual(["fresh", "quiet", "failing", "off"]);
  });

  it("maps an unknown kind to Off with its raw label, never to Fresh", () => {
    expect(freshnessBucket("paused_by_vendor")).toEqual({
      bucket: "off",
      label: "paused_by_vendor",
    });
    expect(freshnessBucket("").bucket).toBe("off");
    expect(freshnessBucket("Синхронизация").bucket).toBe("off");
    expect(freshnessBucket("Синхронизация").label).toBe("Синхронизация");
  });

  it("labels a known kind with its bucket word", () => {
    expect(freshnessBucket("data").label).toBe("Fresh");
    expect(freshnessBucket("expiring").label).toBe("Quiet");
    expect(freshnessBucket("failed").label).toBe("Failing");
    expect(freshnessBucket("no_credential").label).toBe("Off");
    expect(freshnessBucket("demo").label).toBe("Demo data");
  });
});

describe("summarizeFreshness", () => {
  it("says 'No connections' and has no state with zero connections", () => {
    const summary = summarizeFreshness([]);
    expect(summary.state).toBeNull();
    expect(summary.label).toBe("No connections");
    expect(summary.segments).toEqual([]);
  });

  it("counts connections in the singular and the plural", () => {
    expect(summarizeFreshness(["data"]).label).toBe("1 connection · 1 fresh");
    expect(summarizeFreshness(["data", "verified"]).label).toBe("2 connections · 2 fresh");
  });

  it("names the unit and each non-empty state, worst state first for the pill", () => {
    const kinds = [
      ...Array<string>(8).fill("data"),
      "expiring",
      "failed",
      "needs_sign_in",
      "no_credential",
    ];
    const summary = summarizeFreshness(kinds);
    expect(summary.total).toBe(12);
    expect(summary.state).toBe("failing");
    // P24.58: a sign-in still counts as failing, and the label says how many of those wait for one
    expect(summary.label).toBe(
      "12 connections · 8 fresh · 1 quiet · 2 failing (1 needs sign-in) · 1 off",
    );
    expect(summary.segments.map((s) => [s.bucket, s.count])).toEqual([
      ["fresh", 8],
      ["quiet", 1],
      ["failing", 2],
      ["off", 1],
    ]);
  });

  it("is Quiet when nothing fails and something is quiet, Fresh when all are fresh", () => {
    expect(summarizeFreshness(["data", "binding"]).state).toBe("quiet");
    expect(summarizeFreshness(["data", "syncing"]).state).toBe("fresh");
    // a connection without a key does not hide working ones; all off is Off
    expect(summarizeFreshness(["data", "no_credential"]).state).toBe("fresh");
    expect(summarizeFreshness(["no_credential", "no_credential"]).state).toBe("off");
  });

  it("keeps demo connections in their own segment, outside the connection count", () => {
    const summary = summarizeFreshness(["data", "demo", "demo"]);
    expect(summary.total).toBe(1);
    expect(summary.label).toBe("1 connection · 1 fresh · 2 demo data");
    expect(summary.segments.at(-1)).toEqual({ bucket: "demo", count: 2 });
    const demoOnly = summarizeFreshness(["demo"]);
    expect(demoOnly.state).toBe("demo");
    expect(demoOnly.label).toBe("1 demo data connection");
  });
});

// P24.58 (INDIE-17, OPS-09): "Needs sign-in" is one state with one name; on the pill it is Failing
// (ADR-0060) and the label and the segment's title say which connection and why.
describe("a connection that needs sign-in on the pill (P24.58)", () => {
  it("counts it inside failing and names it in the label", () => {
    const summary = summarizeFreshness(["data", "needs_sign_in"]);
    expect(summary.state).toBe("failing");
    expect(summary.label).toBe("2 connections · 1 fresh · 1 failing (1 needs sign-in)");
    expect(summary.segments).toEqual([
      { bucket: "fresh", count: 1 },
      { bucket: "failing", count: 1 },
    ]);
    expect(summarizeFreshness(["failed", "needs_sign_in", "needs_sign_in"]).label).toBe(
      "3 connections · 3 failing (2 need sign-in)",
    );
    // a failure that is not a sign-in adds no parenthesis
    expect(summarizeFreshness(["failed"]).label).toBe("1 connection · 1 failing");
  });

  it("titles the failing segment with each failing connection and its cause", () => {
    expect(
      failingTitle([
        { name: "Google Ads", health: { kind: "needs_sign_in", text: "Needs sign-in" } },
      ]),
    ).toBe("1 failing: Google Ads (needs sign-in)");
    expect(
      failingTitle([
        { name: "RevenueCat", health: { kind: "failed", text: "Sync failed" } },
        { name: "Google Ads", health: { kind: "needs_sign_in", text: "Needs sign-in" } },
        { name: "Meta", health: { kind: "data", text: "Data available" } },
        { name: "Яндекс", health: { kind: "attention", text: "Key rejected" } },
      ]),
    ).toBe(
      "3 failing: RevenueCat (sync failed), Google Ads (needs sign-in), Яндекс (key rejected)",
    );
    expect(
      failingTitle([{ name: "Meta", health: { kind: "data", text: "Data available" } }]),
    ).toBeNull();
    expect(failingTitle([])).toBeNull();
  });
});
