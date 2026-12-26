// SPDX-License-Identifier: AGPL-3.0-only

import { describe, expect, it } from "vitest";

import {
  connection,
  failing,
  held,
  NO_REQUESTS,
  NO_UNASSIGNED,
  proposal,
  session,
} from "@/home/home-fixture";
import type { McpTokenInfo } from "@/api/client";
import { agentActivityLabel, needsYou, needsYouHeadline, projectFreshness } from "@/home/needs-you";

// P24.02 (J-20, J-40): one selector feeds the Home headline, the Needs you rows and the sidebar badges,
// so the three numbers are always the same. The expected counts come from the task spec.

const NOW = new Date("2026-12-21T14:12:00Z");

const HELD = [{ projectId: "p-puzzle", projectName: "Kite Notes", proposals: [held("m-1")] }];

describe("needsYou", () => {
  it("three proposals, one held write and one failing key: headline 5, five rows, badges sum 5", () => {
    const result = needsYou({
      actions: {
        pending_approval: 3,
        proposals: [proposal("p-1"), proposal("p-2"), proposal("p-3")],
      },
      held: HELD,
      connections: [failing("c-rc"), connection("c-ok", { source: "app_store" })],
      openRequests: NO_REQUESTS,
      unassigned: NO_UNASSIGNED,
      tokens: [],
      now: NOW,
    });
    expect(result.complete).toBe(true);
    expect(result.total).toBe(5);
    expect(result.rows).toHaveLength(5);
    expect(needsYouHeadline(result.total)).toBe("Five items need you.");
    expect(result.badges).toEqual({ approvals: 4, connections: 1 });
    const badgeSum = Object.values(result.badges).reduce((n, b) => n + b, 0);
    expect(badgeSum).toBe(5);
    // every row has exactly one verb
    expect(result.rows.map((r) => r.verb).sort()).toEqual([
      "Replace key",
      "Review",
      "Review",
      "Review",
      "Review",
    ]);
  });

  it("counts every pending action of the server's total when the list stops at 50 proposals (KARAR r1)", () => {
    // 51 open proposals, one pending action each; /api/actions returns the first 50 and the total 51
    const listed = Array.from({ length: 50 }, (_, i) => proposal(`p-${String(i + 1)}`));
    const result = needsYou({
      actions: { pending_approval: 51, proposals: listed },
      held: [],
      connections: [],
      openRequests: NO_REQUESTS,
      unassigned: NO_UNASSIGNED,
      tokens: [],
      now: NOW,
    });
    expect(result.complete).toBe(true);
    expect(result.badges).toEqual({ approvals: 51 });
    expect(result.total).toBe(51);
    expect(needsYouHeadline(result.total)).toBe("51 items need you.");
    // the 50 listed rows plus one row for the rest, which opens Approvals
    expect(result.rows).toHaveLength(51);
    const rest = result.rows.find((r) => r.key === "ad.more");
    expect(rest?.title).toBe("1 more ad change waits for your approval");
    expect(rest?.link).toEqual({ to: "/actions" });
    expect(rest?.detail).toBe("In Approvals, past the first 50: choose Show older ad changes");
  });

  it("adds no extra row when the list holds every pending action", () => {
    const result = needsYou({
      actions: { pending_approval: 2, proposals: [proposal("p-1"), proposal("p-2")] },
      held: [],
      now: NOW,
    });
    expect(result.rows.map((r) => r.key)).toEqual(["ad.p-1-a1", "ad.p-2-a1"]);
    expect(result.badges).toEqual({ approvals: 2 });
  });

  it("gives no badge and no headline number until every query answered", () => {
    const loading = needsYou({ now: NOW });
    expect(loading.complete).toBe(false);
    expect(loading.badges).toEqual({});

    // approvals answered, connections still loading: only the Approvals badge
    const half = needsYou({
      actions: { pending_approval: 1, proposals: [proposal("p-1")] },
      held: [],
      now: NOW,
    });
    expect(half.complete).toBe(false);
    expect(half.badges).toEqual({ approvals: 1 });
  });

  it("counts only what waits: decided actions and decided memory edits are no rows", () => {
    const result = needsYou({
      actions: {
        pending_approval: 0,
        proposals: [
          proposal("p-1", {
            actions: [
              {
                action_id: "a",
                action_type: "set_budget",
                entity: "x",
                source: "google_ads",
                connection_id: "conn-google",
                campaign_id: "",
                demo_sandbox: false,
                entity_may_have_changed: false,
                status: "applied",
              },
            ],
          }),
        ],
      },
      held: [
        {
          projectId: "p-puzzle",
          projectName: "Kite Notes",
          proposals: [held("m-1", { proposal_status: "approved" })],
        },
      ],
      connections: [],
      openRequests: NO_REQUESTS,
      unassigned: NO_UNASSIGNED,
      now: NOW,
    });
    expect(result.total).toBe(0);
    expect(result.badges).toEqual({});
    expect(needsYouHeadline(0)).toBe("Nothing needs you.");
    expect(needsYouHeadline(1)).toBe("One item needs you.");
    expect(needsYouHeadline(12)).toBe("12 items need you.");
  });

  it("lists open key pages and unassigned items under Connections, never a review page twice", () => {
    const result = needsYou({
      actions: { pending_approval: 0, proposals: [] },
      held: [],
      connections: [],
      openRequests: {
        requests: [
          {
            purpose: "credential",
            requester: "Claude Code",
            connection_id: "c-1",
            connection_name: "AdMob",
            project_id: "p-puzzle",
            project_name: "Kite Notes",
            action_id: null,
            created_at: "2026-12-21T14:00:00Z",
            expires_at: "2026-12-21T14:15:00Z",
            write_key: false,
          },
          {
            purpose: "review",
            requester: "Claude Code",
            connection_id: null,
            connection_name: null,
            project_id: "p-puzzle",
            project_name: "Kite Notes",
            action_id: "a-1",
            created_at: "2026-12-21T14:00:00Z",
            expires_at: "2026-12-21T14:15:00Z",
            write_key: false,
          },
        ],
      },
      unassigned: {
        ...NO_UNASSIGNED,
        campaigns: [
          {
            kind: "campaign",
            name: "Website traffic us",
            account_id: "1",
            assigned_project_id: null,
            connections: [],
            reason: "unbound",
            source: "google_ads",
            status: null,
            value: "1",
          },
          {
            kind: "campaign",
            name: "Website traffic eu",
            account_id: "2",
            assigned_project_id: "p-puzzle",
            connections: [],
            reason: "unbound",
            source: "google_ads",
            status: null,
            value: "2",
          },
        ] as typeof NO_UNASSIGNED.campaigns,
      },
      now: NOW,
    });
    expect(result.rows.map((r) => r.kind)).toEqual(["request", "unassigned"]);
    expect(result.rows[1]?.title).toBe("1 campaign isn't in a project yet");
    expect(result.badges).toEqual({ connections: 2 });
  });

  it("counts every unassigned item in its row and names them by kind (P24.33)", () => {
    const item = (kind: "campaign" | "store_app", value: string) => ({
      kind,
      name: `Item ${value}`,
      account_id: value,
      assigned_project_id: null,
      connections: [],
      reason: "unbound",
      source: kind === "campaign" ? "google_ads" : "app_store",
      status: null,
      value,
    });
    const base = {
      actions: { pending_approval: 0, proposals: [] },
      held: [],
      connections: [],
      openRequests: NO_REQUESTS,
      now: NOW,
    };
    const two = needsYou({
      ...base,
      unassigned: {
        ...NO_UNASSIGNED,
        campaigns: [item("campaign", "1"), item("campaign", "2")] as typeof NO_UNASSIGNED.campaigns,
      },
    });
    expect(two.rows).toHaveLength(1);
    expect(two.rows[0]?.title).toBe("2 campaigns aren't in a project yet");
    expect(two.rows[0]?.count).toBe(2);
    expect(two.badges).toEqual({ connections: 2 });
    // P24.94: the headline counts the rows Home shows; the badge keeps the items the row names
    expect(two.total).toBe(1);

    const mixed = needsYou({
      ...base,
      unassigned: {
        ...NO_UNASSIGNED,
        campaigns: [item("campaign", "1")] as typeof NO_UNASSIGNED.campaigns,
        store_apps: [item("store_app", "9")] as typeof NO_UNASSIGNED.store_apps,
      },
    });
    expect(mixed.rows[0]?.title).toBe("1 campaign and 1 store app aren't in a project yet");
    expect(mixed.rows[0]?.count).toBe(2);
    expect(mixed.badges).toEqual({ connections: 2 });
    expect(mixed.total).toBe(1);
  });

  it("keeps a 300-character text and a non-Latin agent name whole", () => {
    const long = `${"Budget raise because installs flattened after 12 Dec; ".repeat(6)}end`.slice(
      0,
      300,
    );
    expect(long).toHaveLength(300);
    const result = needsYou({
      actions: {
        pending_approval: 1,
        proposals: [
          proposal("p-1", {
            proposed_by: "Агент 東京 ✓",
            actions: [
              {
                action_id: "a",
                action_type: "set_budget",
                entity: long,
                source: "google_ads",
                connection_id: "conn-google",
                campaign_id: "",
                demo_sandbox: false,
                entity_may_have_changed: false,
                status: "pending_approval",
              },
            ],
          }),
        ],
      },
      held: [],
      connections: [],
      openRequests: NO_REQUESTS,
      unassigned: NO_UNASSIGNED,
      now: NOW,
    });
    // P24.52: the row names the action (actionTitle; a list brief carries no diff)
    expect(result.rows[0]?.detail).toBe(`Агент 東京 ✓ · Set budget on ${long}`);
  });

  it("names an ad change by its own connection's synced campaign (P24.26)", () => {
    const change = (id: string, connection: string, entity: string) => ({
      action_id: id,
      action_type: "set_status",
      entity,
      source: "google_ads",
      connection_id: connection,
      campaign_id: "40417736201",
      demo_sandbox: false,
      entity_may_have_changed: false,
      status: "pending_approval",
    });
    const result = needsYou({
      actions: {
        pending_approval: 3,
        proposals: [
          proposal("p-1", {
            actions: [
              change("a", "conn-a", "campaign/40417736201"),
              change("b", "conn-b", "campaign/40417736201"),
              change("c", "conn-a", "adgroup/1202"),
            ],
          }),
        ],
      },
      held: [],
      connections: [],
      openRequests: NO_REQUESTS,
      unassigned: NO_UNASSIGNED,
      campaignNames: new Map([["conn-a", new Map([["40417736201", "Kite Notes android us"]])]]),
      now: NOW,
    });
    expect(result.rows.map((r) => r.detail)).toEqual([
      "Claude Code · Pause or resume a campaign on Kite Notes android us",
      "Claude Code · Pause or resume a campaign on Campaign 40417736201",
      "Claude Code · Pause or resume a campaign on Ad group 1202 in Kite Notes android us",
    ]);
  });
});

// P24.58 (INDIE-17): a sign-in is one state with one name; Home never calls it "is failing"
describe("a connection that needs sign-in in Needs you (P24.58)", () => {
  it("reads '<name> needs sign-in' with the verb Sign in", () => {
    const result = needsYou({
      actions: { pending_approval: 0, proposals: [] },
      held: [],
      connections: [
        connection("c-gads", {
          source: "google_ads",
          display_name: "Google Ads",
          status: "untested",
          needs_sign_in: true,
        }),
      ],
      openRequests: NO_REQUESTS,
      unassigned: NO_UNASSIGNED,
      now: NOW,
    });
    expect(result.rows).toHaveLength(1);
    const [row] = result.rows;
    expect(row?.title).toBe("Google Ads needs sign-in");
    expect(row?.title).not.toContain("is failing");
    expect(row?.detail).toBe("Nothing syncs until you sign in");
    expect(row?.verb).toBe("Sign in");
    expect(result.badges).toEqual({ connections: 1 });
  });
});

describe("projectFreshness", () => {
  it("counts one source in error on two projects once per project × source and labels the unit", () => {
    const projects = [
      { project_id: "p-puzzle", name: "Kite Notes" },
      { project_id: "p-habit", name: "Moss Tracker" },
    ];
    const shared = failing("c-ads", {
      source: "google_ads",
      display_name: "Google Ads",
      level: "account",
      owner_project_id: null,
      projects: [
        { project_id: "p-puzzle", name: "Kite Notes", parts: 1 },
        { project_id: "p-habit", name: "Moss Tracker", parts: 1 },
      ],
    });
    const rows = projectFreshness([shared, connection("c-rc")], projects, NOW);
    expect(rows.map((r) => r.name)).toEqual(["Kite Notes", "Moss Tracker"]);
    expect(rows[0]?.label).toBe("2 project × source · 1 Fresh · 1 Failing");
    expect(rows[1]?.label).toBe("1 project × source · 1 Failing");
    const failingCells = rows.flatMap((r) => r.cells).filter((c) => c.bucket === "failing");
    expect(failingCells).toHaveLength(2);
  });

  it("shows the worse of two connections of one source in one project, and skips empty projects", () => {
    const rows = projectFreshness(
      [connection("c-1"), failing("c-2")],
      [
        { project_id: "p-puzzle", name: "Kite Notes" },
        { project_id: "p-empty", name: "Empty" },
      ],
      NOW,
    );
    expect(rows).toHaveLength(1);
    expect(rows[0]?.cells).toEqual([
      {
        source: "revenuecat",
        name: "RevenueCat",
        bucket: "failing",
        label: "Failing",
        coveredThrough: "2026-12-20",
        lastSuccess: "2026-12-21T08:58:00Z",
      },
    ]);
  });

  it("names the data-through day and last good sync of the connection that decided the cell (P24.33)", () => {
    const ok = connection("c-ok", {
      sync: {
        ...connection("x").sync,
        covered_through: "2026-12-20",
        incremental: {
          activity: "idle",
          next_run_at: null,
          last_success_at: "2026-12-21T14:00:00Z",
        },
      },
    });
    const bad = failing("c-bad", {
      last_sync_at: "2026-11-05T02:00:00Z",
      sync: { ...connection("x").sync, covered_through: "2026-11-04" },
    });
    const [alone] = projectFreshness([ok], [{ project_id: "p-puzzle", name: "Kite Notes" }], NOW);
    expect(alone?.cells[0]?.coveredThrough).toBe("2026-12-20");
    // the incremental lane's last success wins over last_sync_at
    expect(alone?.cells[0]?.lastSuccess).toBe("2026-12-21T14:00:00Z");
    const [both] = projectFreshness(
      [ok, bad],
      [{ project_id: "p-puzzle", name: "Kite Notes" }],
      NOW,
    );
    expect(both?.cells).toHaveLength(1);
    expect(both?.cells[0]?.bucket).toBe("failing");
    expect(both?.cells[0]?.coveredThrough).toBe("2026-11-04");
    expect(both?.cells[0]?.lastSuccess).toBe("2026-11-05T02:00:00Z");
  });

  it("gives a demo source the demo window end as its data-through day, never a real one (P24.90)", () => {
    const projects = [{ project_id: "p-puzzle", name: "Kite Notes" }];
    const demo = connection("c-demo", {
      demo: true,
      demo_data: true,
      sync: { ...connection("x").sync, covered_through: null },
    });
    const [row] = projectFreshness([demo], projects, NOW, "2026-12-23");
    expect(row?.cells[0]?.bucket).toBe("demo");
    expect(row?.cells[0]?.coveredThrough).toBe("2026-12-23");
    // a demo source without a known window end stays empty rather than guessing
    const [unknown] = projectFreshness([demo], projects, NOW, null);
    expect(unknown?.cells[0]?.coveredThrough).toBeNull();
    // a real connection keeps its own day, and a real one without a day is never given the demo end
    const real = connection("c-real", {
      source: "app_store",
      display_name: "App Store Connect",
      sync: { ...connection("x").sync, covered_through: "2026-11-04" },
    });
    const empty = connection("c-empty", {
      source: "google_ads",
      display_name: "Google Ads",
      sync: { ...connection("x").sync, covered_through: null },
    });
    const [mixed] = projectFreshness([real, empty], projects, NOW, "2026-12-23");
    expect(mixed?.cells.find((c) => c.source === "app_store")?.coveredThrough).toBe("2026-11-04");
    expect(mixed?.cells.find((c) => c.source === "google_ads")?.coveredThrough).toBeNull();
  });
});

function accessToken(overrides: Partial<McpTokenInfo>): McpTokenInfo {
  return {
    token_id: "tok_laptop",
    name: "laptop",
    scopes: ["read"],
    projects: null,
    tables: null,
    user_level_tables: true,
    created_at: "2026-10-30T08:00:00Z",
    revoked_at: null,
    active: true,
    kind: "token",
    expires_at: null,
    last_call_at: null,
    ...overrides,
  };
}

const DAY_MS = 86_400_000;
const at = (ms: number) => new Date(NOW.getTime() + ms).toISOString().replace(/\.\d{3}Z$/, "Z");

describe("needsYou: access tokens that end within a week (P24.60, OPS-03)", () => {
  const ANSWERED = {
    actions: { pending_approval: 0, proposals: [] },
    held: [],
    connections: [],
    openRequests: NO_REQUESTS,
    unassigned: NO_UNASSIGNED,
    now: NOW,
  };

  it("a token ending in 2 days is one row on Agents & access; the headline counts it", () => {
    const result = needsYou({
      ...ANSWERED,
      tokens: [accessToken({ token_id: "tok_soon", name: "ci box", expires_at: at(2 * DAY_MS) })],
    });
    expect(result.rows).toHaveLength(1);
    const [row] = result.rows;
    expect(row?.kind).toBe("token");
    expect(row?.title).toBe("Access token ci box expires 2026-12-23 14:12 UTC (in 2 days)");
    expect(row?.verb).toBe("Open");
    expect(row?.link).toEqual({ to: "/agents", section: "tokens" });
    expect(result.badges).toEqual({ agents: 1 });
    expect(result.total).toBe(1);
    expect(result.complete).toBe(true);
    expect(needsYouHeadline(result.total)).toBe("One item needs you.");
  });

  it("no row past a week, once ended, when revoked, never-ending, or for a grant or helper", () => {
    const result = needsYou({
      ...ANSWERED,
      tokens: [
        accessToken({ token_id: "t8", expires_at: at(8 * DAY_MS) }),
        accessToken({ token_id: "tgone", expires_at: at(-DAY_MS), active: false }),
        accessToken({
          token_id: "trev",
          expires_at: at(2 * DAY_MS),
          active: false,
          revoked_at: "2026-12-20T10:00:00Z",
        }),
        accessToken({ token_id: "tnever", expires_at: null }),
        accessToken({ token_id: "thelper", kind: "helper", expires_at: at(3_600_000) }),
        accessToken({ token_id: "tgrant", kind: "grant", expires_at: at(DAY_MS) }),
      ],
    });
    expect(result.rows).toEqual([]);
    expect(result.badges).toEqual({});
    expect(result.total).toBe(0);
  });

  it("keeps a markup-looking name literal and counts it beside other rows", () => {
    const result = needsYou({
      ...ANSWERED,
      connections: [failing("c-rc")],
      tokens: [accessToken({ name: "<b>x</b>", expires_at: at(DAY_MS + 3_600_000) })],
    });
    const row = result.rows.find((r) => r.kind === "token");
    expect(row?.title).toBe("Access token <b>x</b> expires 2026-12-22 15:12 UTC (in 1 day)");
    expect(result.total).toBe(2);
    expect(result.badges).toEqual({ connections: 1, agents: 1 });
  });

  it("gives no Agents badge and no complete headline until the token list answered", () => {
    const result = needsYou({ ...ANSWERED });
    expect(result.complete).toBe(false);
    expect(result.badges).toEqual({});
  });
});

describe("agentActivityLabel", () => {
  it("says 2 agents · 29 calls for 29 calls from 2 tokens", () => {
    const sessions = [session("1", "t-1", 14), session("2", "t-2", 9), session("3", "t-1", 6)];
    expect(agentActivityLabel(sessions)).toBe("2 agents · 29 calls");
    expect(agentActivityLabel([session("1", "t-1", 1)])).toBe("1 agent · 1 call");
    expect(agentActivityLabel([])).toBe("0 agents · 0 calls");
  });

  it("counts the local agent once however many sessions its helper tokens made (P24.80)", () => {
    const local = { actor: "Local agent (agent-header)" };
    const sessions = ["1", "2", "3", "4", "5"].map((id) => session(id, "local_agent", 1, local));
    expect(agentActivityLabel(sessions)).toBe("1 agent · 5 calls");
  });
});

// P24.94: the second clean-install walk. Home said "Two items need you" above one row that read
// "Website traffic, Website traffic", and a 7-day token was an expiry warning the moment it was made.
describe("needsYou: Home agrees with the rows it shows (P24.94)", () => {
  const ANSWERED = {
    actions: { pending_approval: 0, proposals: [] },
    held: [],
    connections: [],
    openRequests: NO_REQUESTS,
    tokens: [],
    now: NOW,
  };
  const campaign = (source: string, value: string, name: string | null = "Website traffic") => ({
    kind: "campaign",
    name,
    account_id: value,
    assigned_project_id: null,
    connections: [],
    reason: "no_app",
    source,
    status: null,
    value,
  });

  it("two same-named campaigns on two networks: one row, one item in the headline, each network named", () => {
    const result = needsYou({
      ...ANSWERED,
      unassigned: {
        ...NO_UNASSIGNED,
        campaigns: [
          campaign("google_ads", "1"),
          campaign("meta_ads", "2"),
        ] as typeof NO_UNASSIGNED.campaigns,
      },
    });
    expect(result.rows).toHaveLength(1);
    expect(result.rows[0]?.title).toBe("2 campaigns aren't in a project yet");
    expect(result.rows[0]?.detail).toBe("Website traffic on Google Ads and Meta Ads");
    expect(result.total).toBe(1);
    expect(needsYouHeadline(result.total)).toBe("One item needs you.");
    // the Connections badge still counts the two campaigns its page lists (P24.33)
    expect(result.badges).toEqual({ connections: 2 });
  });

  it("names a repeated name once per network and keeps distinct names apart", () => {
    const result = needsYou({
      ...ANSWERED,
      unassigned: {
        ...NO_UNASSIGNED,
        campaigns: [
          campaign("google_ads", "1"),
          campaign("google_ads", "2"),
          campaign("meta_ads", "3", "Brand search"),
        ] as typeof NO_UNASSIGNED.campaigns,
      },
    });
    expect(result.rows[0]?.detail).toBe(
      "Website traffic (2) on Google Ads, Brand search on Meta Ads",
    );
  });

  it("headline, rows and the ad badge: a pending ad change and an unassigned pair make two rows", () => {
    const result = needsYou({
      ...ANSWERED,
      actions: { pending_approval: 1, proposals: [proposal("p-1")] },
      unassigned: {
        ...NO_UNASSIGNED,
        campaigns: [
          campaign("google_ads", "1"),
          campaign("meta_ads", "2"),
        ] as typeof NO_UNASSIGNED.campaigns,
      },
    });
    expect(result.rows).toHaveLength(2);
    expect(needsYouHeadline(result.total)).toBe("Two items need you.");
  });

  it("a 7-day token is no warning when made; it warns in the last quarter of its life", () => {
    const week = (createdAgoMs: number, aheadMs: number, id: string) =>
      accessToken({
        token_id: id,
        name: id,
        created_at: at(-createdAgoMs),
        expires_at: at(aheadMs),
      });
    const fresh = needsYou({ ...ANSWERED, tokens: [week(0, 7 * DAY_MS, "new")] });
    expect(fresh.rows).toEqual([]);
    expect(fresh.badges).toEqual({});
    // one quarter of 7 days is 42 hours: 2 days left is not yet a warning, 40 hours left is
    const early = needsYou({ ...ANSWERED, tokens: [week(5 * DAY_MS, 2 * DAY_MS, "early")] });
    expect(early.rows).toEqual([]);
    const late = needsYou({
      ...ANSWERED,
      tokens: [week(7 * DAY_MS - 40 * 3_600_000, 40 * 3_600_000, "late")],
    });
    expect(late.rows.map((r) => r.key)).toEqual(["token.late"]);
    expect(late.badges).toEqual({ agents: 1 });
  });

  it("a long-lived token warns within 3 days of its end, not a week ahead", () => {
    const long = (aheadMs: number, id: string) =>
      accessToken({
        token_id: id,
        name: id,
        created_at: at(-80 * DAY_MS),
        expires_at: at(aheadMs),
      });
    const result = needsYou({
      ...ANSWERED,
      tokens: [
        long(3 * DAY_MS, "three"),
        long(3 * DAY_MS + 3_600_000, "past"),
        long(6 * DAY_MS, "six"),
      ],
    });
    expect(result.rows.map((r) => r.key)).toEqual(["token.three"]);
  });
});
