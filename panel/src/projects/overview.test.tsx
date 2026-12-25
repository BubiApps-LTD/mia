// SPDX-License-Identifier: AGPL-3.0-only

import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  type ActionsList,
  type ConnectionSummary,
  createApiClient,
  getCsrfToken,
  type McpTab,
  type ProjectInfo,
  setCsrfToken,
  type SetupState,
  type UnassignedList,
} from "@/api/client";
import {
  appInitials,
  attentionItems,
  pendingApprovals,
  projectSources,
  projectStatus,
  setupChecklist,
  shownAliases,
  unassignedText,
  waitingSyncs,
} from "@/projects/overview-state";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";
import { PUBLISHING_OK } from "@/test/warehouse";

// P13.08: the Projects page (cards, "Finish setting up", "Needs your attention") and a project's Overview
// tab, computed from real state with no contradictions and no business numbers (U-01).

const NOW = new Date("2026-11-05T12:00:00Z");

function setupState(over: Partial<SetupState["master_key"]> = {}): SetupState {
  return {
    master_key: {
      key_id: "mk_0123456789abcdef",
      generated: true,
      served_at: "2026-11-01T12:00:00Z",
      downloadable: false,
      downloaded_at: "2026-11-01T12:01:00Z",
      ...over,
    },
    mode: "connect",
    demo: { status: "idle", error: null },
    project_id: "p-1",
    completed: true,
    completed_at: "2026-11-01T12:05:00Z",
    starter_questions: [],
  };
}

function project(id: string, name: string, apps: ProjectInfo["apps"] = []): ProjectInfo {
  return {
    project_id: id,
    name,
    aliases: [],
    description: null,
    reporting_currency_hint: null,
    created_at: "2026-11-01T12:00:00Z",
    apps,
  };
}

function app(id: string, name: string, platform: "ios" | "android"): ProjectInfo["apps"][number] {
  return {
    app_id: id,
    name,
    platform,
    bundle_id: platform === "ios" ? `com.example.${id}` : null,
    package_name: platform === "android" ? `com.example.${id}` : null,
    apple_adam_id: null,
    connection_id: null,
  };
}

const WITH_DATA: ConnectionSummary["sync"] = {
  activity: "idle",
  has_data: true,
  feeds_total: 1,
  feeds_done: 1,
  feeds_failed: 0,
  feeds_retrying: 0,
  feeds_attention: 0,
  awaiting_publish: false,
  next_run_at: null,
  covered_through: "2026-10-30",
  can_sync_now: true,
};

function connection(
  over: Partial<ConnectionSummary> & { connection_id: string },
): ConnectionSummary {
  return {
    source: "revenuecat",
    display_name: "RevenueCat",
    level: "project",
    owner_project_id: null,
    status: "active",
    expires_at: null,
    credential_set: true,
    needs_sign_in: false,
    demo: false,
    demo_data: false,
    writes_available: false,
    writes_enabled: false,
    available_in_this_version: true,
    projects: [],
    streams_on: 1,
    streams_total: 1,
    sync_every: "3h",
    history_paused: false,
    history_depth_max: 0,
    last_sync_at: null,
    sync: {
      activity: "idle",
      has_data: false,
      feeds_total: 1,
      feeds_done: 0,
      feeds_failed: 0,
      feeds_retrying: 0,
      feeds_attention: 0,
      awaiting_publish: false,
      next_run_at: null,
      covered_through: null,
      can_sync_now: true,
    },
    warehouse: PUBLISHING_OK,
    ...over,
  };
}

function mcp(active: boolean): McpTab {
  return {
    endpoint: "http://panel.test/mcp",
    public_url: null,
    projects: [],
    presets: [],
    default_preset: "setup",
    tokens: active
      ? [
          {
            token_id: "t-1",
            name: "Claude",
            scopes: ["read"],
            projects: null,
            tables: null,
            user_level_tables: false,
            created_at: "2026-11-01T12:00:00Z",
            revoked_at: null,
            active: true,
            kind: "token",
            expires_at: null,
          },
        ]
      : [],
  };
}

function actionsList(pending: Record<string, number>): ActionsList {
  const proposals = Object.entries(pending).map(([projectId, count], i) => ({
    proposal_id: `prop-${String(i)}`,
    project_id: projectId,
    project_name: projectId,
    proposed_by: "Agent",
    created_at: "2026-11-05T10:00:00Z",
    expires_at: "2026-11-06T10:00:00Z",
    statuses: { pending_approval: count },
    actions: [],
  }));
  return {
    proposals,
    pending_approval: Object.values(pending).reduce((a, b) => a + b, 0),
  };
}

const NO_UNASSIGNED: UnassignedList = {
  generation: 1,
  published_at: null,
  campaigns: [],
  store_apps: [],
  ad_units: [],
  truncated: false,
  projects: [],
};

function unassignedItem(kind: UnassignedList["campaigns"][number]["kind"], value: string) {
  return {
    kind,
    value,
    source: "google_ads",
    account_id: null,
    name: value,
    status: null,
    reason: "unbound" as const,
    assigned_project_id: null,
    connections: [],
  };
}

/** A connection of the demo data set: no credential, no sync job, data in the lake (P13.27). */
function demoConnection(
  over: Partial<ConnectionSummary> & { connection_id: string },
): ConnectionSummary {
  return connection({
    credential_set: false,
    demo: true,
    demo_data: true,
    sync: {
      ...WITH_DATA,
      has_data: false,
      feeds_done: 0,
      covered_through: null,
      can_sync_now: false,
    },
    ...over,
  });
}

describe("overview state", () => {
  it("counts only saved credentials the project owns or has a part bound from", () => {
    const list = [
      connection({ connection_id: "own", owner_project_id: "p-1" }),
      connection({ connection_id: "unsaved", owner_project_id: "p-1", credential_set: false }),
      connection({
        connection_id: "shared",
        source: "google_ads",
        display_name: "Google Ads",
        level: "account",
        projects: [{ project_id: "p-1", name: "Kashbok", parts: 2 }],
      }),
      connection({
        connection_id: "unused",
        source: "meta_ads",
        display_name: "Meta",
        level: "account",
      }),
      connection({ connection_id: "other", owner_project_id: "p-2" }),
    ];
    expect(projectSources("p-1", list, NOW).map((s) => s.name)).toEqual([
      "Google Ads",
      "RevenueCat",
    ]);
  });

  it("never says 'Connect a source' while a project card shows a connected one", () => {
    const projects = [project("p-1", "Kashbok"), project("p-2", "Run Club")];
    const shared = connection({
      connection_id: "shared",
      source: "google_ads",
      display_name: "Google Ads",
      level: "account",
      projects: [{ project_id: "p-2", name: "Run Club", parts: 1 }],
    });
    for (const connections of [[], [shared], [{ ...shared, projects: [] }]]) {
      const items = setupChecklist({ setup: setupState(), projects, connections, mcp: mcp(false) });
      const sourceDone = items.find((i) => i.id === "source")?.done;
      // a source waiting for its first sync is connected too (P13.18: "syncing", never "Connect a source")
      const anyCardConnected = projects.some((p) =>
        ["connected", "syncing", "queued"].includes(
          projectStatus(p, projectSources(p.project_id, connections, NOW)).kind,
        ),
      );
      expect(sourceDone).toBe(anyCardConnected);
    }
  });

  it("builds the checklist from real state and points each open step at its fix", () => {
    const items = setupChecklist({
      setup: setupState({ downloaded_at: null }),
      projects: [project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")]), project("p-2", "Run")],
      connections: [],
      mcp: mcp(true),
    });
    expect(items.map((i) => [i.id, i.done])).toEqual([
      ["key", false],
      ["project", true],
      ["app", true],
      ["source", false],
      ["agent", true],
    ]);
    expect(items.find((i) => i.id === "source")?.action.target).toEqual({
      to: "/projects/$projectId/sources",
      projectId: "p-1",
    });
    // a key the owner supplied needs no backup step
    const supplied = setupChecklist({
      setup: setupState({ generated: false, downloaded_at: null }),
      projects: [],
      connections: [],
      mcp: mcp(false),
    });
    expect(supplied.find((i) => i.id === "key")?.done).toBe(true);
    expect(supplied.find((i) => i.id === "key")?.label).toBe(
      "Keep a copy of your key file (you supplied it)",
    );
    expect(supplied.find((i) => i.id === "app")?.action.target).toEqual({
      to: "/projects",
      hash: "new-project",
    });
  });

  // P11.18: a wizard left with "Finish later" leads the checklist, back to the step the owner left
  it("puts Continue setup first while the wizard is unfinished", () => {
    const input = {
      projects: [project("p-1", "Kashbok")],
      connections: [],
      mcp: mcp(false),
    };
    const open = setupChecklist({
      ...input,
      setup: { ...setupState(), completed: false },
      resume: 7,
    });
    expect(open[0]).toEqual({
      id: "wizard",
      label: "Setup wizard: set up by hand, 3 of 3, GitHub",
      done: false,
      action: { label: "Continue setup", target: { to: "/setup", step: 7 } },
    });
    // P24.36: an agent-path step reads its place on the agent path
    const agent = setupChecklist({
      ...input,
      setup: { ...setupState(), completed: false },
      resume: 8,
    });
    expect(agent[0]?.label).toBe("Setup wizard: step 5 of 6, Agent access");
    // a completed setup has no wizard item, whatever the browser remembers
    const done = setupChecklist({ ...input, setup: setupState(), resume: 7 });
    expect(done.map((i) => i.id)).not.toContain("wizard");
  });

  it("gives every problem exactly one fix action", () => {
    const items = attentionItems({
      connections: [
        connection({ connection_id: "bad", owner_project_id: "p-1", status: "auth_error" }),
        connection({
          connection_id: "soon",
          source: "meta_ads",
          display_name: "Meta",
          level: "account",
          projects: [{ project_id: "p-1", name: "Kashbok", parts: 1 }],
          expires_at: "2026-11-15T12:00:00Z",
        }),
        connection({
          connection_id: "gone",
          source: "tiktok_ads",
          display_name: "TikTok",
          level: "account",
          projects: [{ project_id: "p-1", name: "Kashbok", parts: 1 }],
          expires_at: "2026-11-01T12:00:00Z",
        }),
        connection({
          connection_id: "idle",
          source: "google_ads",
          display_name: "Google Ads",
          level: "account",
        }),
      ],
      actions: actionsList({ "p-1": 2 }),
      unassigned: { ...NO_UNASSIGNED, campaigns: [] },
      now: NOW,
    });
    expect(items.map((i) => [i.text, i.action.label])).toEqual([
      ["Google Ads is connected, but no project uses it yet", "Assign to a project"],
      ["Meta: expires in 10 days (within 30 days)", "Renew access"],
      ["RevenueCat: the source rejected the saved key", "Reconnect"],
      ["TikTok: the access has expired", "Renew access"],
      ["2 ad changes wait for your approval", "Review"],
    ]);
    // limited to one project: its connections and approvals only, no account-wide rows
    const scoped = attentionItems({
      connections: [connection({ connection_id: "idle", level: "account" })],
      actions: actionsList({ "p-1": 1, "p-2": 3 }),
      projectId: "p-2",
      now: NOW,
    });
    expect(scoped.map((i) => i.text)).toEqual(["3 ad changes wait for your approval"]);
    expect(pendingApprovals("p-1", actionsList({ "p-1": 1, "p-2": 3 }))).toBe(1);
  });

  it("reads the data state: key verified, first sync, data available (P13.18)", () => {
    const withApp = project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")]);
    const rc = (over: Partial<ConnectionSummary>) =>
      connection({ connection_id: "a", owner_project_id: "p-1", ...over });
    const gads = (over: Partial<ConnectionSummary>) =>
      connection({
        connection_id: "b",
        source: "google_ads",
        display_name: "Google Ads",
        owner_project_id: "p-1",
        ...over,
      });
    const waiting = projectSources("p-1", [rc({})], NOW);
    expect(waiting.map((s) => s.state)).toEqual([{ kind: "verified", text: "Key verified" }]);
    // R-06: never a bare "waiting": whose first sync, and when it starts if the scheduler knows
    expect(projectStatus(withApp, waiting, NOW)).toEqual({
      kind: "queued",
      text: "Waiting for RevenueCat's first sync",
    });
    const planned = projectSources(
      "p-1",
      [rc({ sync: { ...WITH_DATA, has_data: false, next_run_at: "2026-11-05T12:20:00Z" } })],
      NOW,
    );
    expect(planned[0]?.state).toEqual({ kind: "queued", text: "First sync queued" });
    expect(projectStatus(withApp, planned, NOW).text).toMatch(
      /^First sync at .+ \(in about 20 min\)$/,
    );
    const running = projectSources(
      "p-1",
      [rc({ sync: { ...WITH_DATA, has_data: false, activity: "running" } })],
      NOW,
    );
    expect(running[0]?.state.text).toBe("Syncing");
    expect(projectStatus(withApp, running, NOW).text).toBe("First sync running");
    const mixed = projectSources("p-1", [rc({ sync: WITH_DATA }), gads({})], NOW);
    expect(mixed.map((s) => s.state.text)).toEqual(["Key verified", "Data available"]);
    expect(projectStatus(withApp, mixed).text).toBe(
      "1 of 2 sources have data; the rest wait for their first sync",
    );
    // a first sync in progress is not a problem: "Needs your attention" stays empty
    expect(
      attentionItems({
        connections: [
          rc({ sync: { ...WITH_DATA, has_data: false, activity: "queued" } }),
          gads({ status: "untested" }),
        ],
        projectId: "p-1",
        now: NOW,
      }),
    ).toEqual([]);
  });

  it("a failed sync needs the owner on Projects and Overview, never a wait (P13.25, R-13)", () => {
    const withApp = project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")]);
    const rc = connection({
      connection_id: "rc",
      owner_project_id: "p-1",
      sync: {
        ...WITH_DATA,
        has_data: false,
        feeds_done: 0,
        feeds_failed: 1,
        awaiting_publish: false,
        covered_through: null,
      },
    });
    const sources = projectSources("p-1", [rc], NOW);
    expect(sources.map((x) => x.state)).toEqual([{ kind: "failed", text: "Sync failed" }]);
    expect(projectStatus(withApp, sources, NOW)).toEqual({
      kind: "attention",
      text: "RevenueCat: sync failed",
    });
    const items = attentionItems({ connections: [rc], projectId: "p-1", now: NOW });
    expect(items.map((i) => [i.text, i.action.label])).toEqual([
      ["RevenueCat: the last sync failed", "See the error"],
    ]);
    expect(waitingSyncs([rc], "p-1", NOW)).toEqual([]);
  });

  it("a failed feed needs the owner while other feeds run; its own retry reads Retrying (P11.54)", () => {
    const withApp = project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")]);
    const failing = { ...WITH_DATA, feeds_failed: 1 };
    for (const activity of ["running", "queued"] as const) {
      const rc = connection({
        connection_id: "rc",
        owner_project_id: "p-1",
        sync: { ...failing, activity },
      });
      const sources = projectSources("p-1", [rc], NOW);
      expect(sources.map((x) => x.state)).toEqual([{ kind: "failed", text: "Sync failed" }]);
      expect(projectStatus(withApp, sources, NOW)).toEqual({
        kind: "attention",
        text: "RevenueCat: sync failed",
      });
      expect(
        attentionItems({ connections: [rc], projectId: "p-1", now: NOW }).map((i) => i.text),
      ).toEqual(["RevenueCat: the last sync failed"]);
    }
    const retry = connection({
      connection_id: "rc",
      owner_project_id: "p-1",
      sync: { ...failing, feeds_retrying: 1, activity: "running" },
    });
    const sources = projectSources("p-1", [retry], NOW);
    expect(sources.map((x) => x.state)).toEqual([{ kind: "retrying", text: "Retrying" }]);
    expect(projectStatus(withApp, sources, NOW)).toEqual({
      kind: "attention",
      text: "RevenueCat: retrying",
    });
  });

  it("a saved OAuth client without its sign-in needs the owner everywhere (P13.25, R-02)", () => {
    const withApp = project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")]);
    const gads = connection({
      connection_id: "gads",
      source: "google_ads",
      display_name: "Google Ads",
      level: "account",
      status: "untested",
      needs_sign_in: true,
      projects: [{ project_id: "p-1", name: "Kashbok", parts: 1 }],
      sync: { ...WITH_DATA, has_data: false, feeds_done: 0, covered_through: null },
    });
    const sources = projectSources("p-1", [gads], NOW);
    expect(sources.map((x) => x.state)).toEqual([{ kind: "needs_sign_in", text: "Needs sign-in" }]);
    expect(projectStatus(withApp, sources, NOW)).toEqual({
      kind: "sign_in",
      text: "Google Ads needs sign-in",
    });
    const items = attentionItems({ connections: [gads], projectId: "p-1", now: NOW });
    expect(items.map((i) => [i.text, i.action.label])).toEqual([
      ["Google Ads: sign in with Google so MIA can sync it", "Sign in"],
    ]);
    expect(items[0]?.action.target).toEqual({
      to: "/connections/$connectionId",
      connectionId: "gads",
    });
    // it is a problem to fix, not a first sync that is on its way
    expect(waitingSyncs([gads], "p-1", NOW)).toEqual([]);
  });

  // Regression (P13.27, R-04): the demo's connections have no credential, so every demo project said
  // "No source connected", the checklist asked to connect a source and nothing said what was unassigned.
  it("counts demo connections as connected with a Demo data state", () => {
    const projects = [project("p-1", "Example Habits", [app("a1", "Example Habits", "ios")])];
    const connections = [
      demoConnection({ connection_id: "rc", owner_project_id: "p-1" }),
      demoConnection({
        connection_id: "ads",
        source: "google_ads",
        display_name: "Google Ads",
        level: "account",
        projects: [{ project_id: "p-1", name: "Example Habits", parts: 2 }],
      }),
    ];
    const sources = projectSources("p-1", connections, NOW);
    expect(sources.map((x) => [x.name, x.state])).toEqual([
      ["Google Ads", { kind: "demo", text: "Demo data" }],
      ["RevenueCat", { kind: "demo", text: "Demo data" }],
    ]);
    const first = projects[0];
    if (first === undefined) throw new Error("no project");
    expect(projectStatus(first, sources, NOW)).toEqual({
      kind: "demo",
      text: "Demo data · 2 sources connected",
    });
    // never a first sync that waits: demo data never syncs
    expect(waitingSyncs(connections, "p-1", NOW)).toEqual([]);
    expect(waitingSyncs(connections, undefined, NOW)).toEqual([]);
    // the checklist's next open step after a demo load is the agent
    const items = setupChecklist({ setup: setupState(), projects, connections, mcp: mcp(false) });
    expect(items.filter((i) => !i.done).map((i) => i.id)).toEqual(["agent"]);
    // and no "connected, but no project uses it" row for the demo's own connections
    expect(attentionItems({ connections, now: NOW })).toEqual([]);
  });

  it("names what has no project yet (P13.27, R-04)", () => {
    const list = (campaigns: number, apps: number, units: number, truncated = false) => ({
      ...NO_UNASSIGNED,
      campaigns: Array.from({ length: campaigns }, (_, i) =>
        unassignedItem("campaign", `c${String(i)}`),
      ),
      store_apps: Array.from({ length: apps }, (_, i) =>
        unassignedItem("store_app", `s${String(i)}`),
      ),
      ad_units: Array.from({ length: units }, (_, i) => unassignedItem("ad_unit", `u${String(i)}`)),
      truncated,
    });
    expect(unassignedText(list(0, 0, 0))).toBeNull();
    expect(unassignedText(list(1, 0, 0))).toBe("1 campaign isn't in a project yet");
    expect(unassignedText(list(2, 0, 0))).toBe("2 campaigns aren't in a project yet");
    expect(unassignedText(list(1, 1, 0))).toBe(
      "1 campaign and 1 store app aren't in a project yet",
    );
    expect(unassignedText(list(2, 1, 3))).toBe(
      "2 campaigns, 1 store app and 3 ad units aren't in a project yet",
    );
    expect(unassignedText(list(0, 0, 1, true))).toBe("At least 1 ad unit isn't in a project yet");
    const items = attentionItems({ connections: [], unassigned: list(2, 0, 0), now: NOW });
    expect(items.map((i) => [i.text, i.action.label])).toEqual([
      ["2 campaigns aren't in a project yet", "Assign"],
    ]);
  });

  it("hides an alias that only repeats the name (P13.27, R-04)", () => {
    expect(
      shownAliases("Example Habits", ["example habits", " EXAMPLE HABITS ", "hh", "HH", ""]),
    ).toEqual(["hh"]);
    expect(shownAliases("Example Habits", [])).toEqual([]);
  });

  it("states the project status in words", () => {
    const empty = project("p-1", "Kashbok");
    expect(projectStatus(empty, [])).toEqual({
      kind: "not_set_up",
      text: "No apps or sources yet",
    });
    const withApp = project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")]);
    expect(projectStatus(withApp, []).text).toBe("No source connected");
    const sources = projectSources(
      "p-1",
      [
        connection({ connection_id: "a", owner_project_id: "p-1", sync: WITH_DATA }),
        connection({
          connection_id: "b",
          source: "google_ads",
          display_name: "Google Ads",
          owner_project_id: "p-1",
          sync: WITH_DATA,
        }),
      ],
      NOW,
    );
    expect(projectStatus(withApp, sources).text).toBe("2 sources connected");
    const broken = projectSources(
      "p-1",
      [connection({ connection_id: "a", owner_project_id: "p-1", status: "auth_error" })],
      NOW,
    );
    expect(projectStatus(withApp, broken)).toEqual({
      kind: "attention",
      text: "1 source needs attention",
    });
    expect(appInitials("Simple Kashbok")).toBe("SK");
    expect(appInitials("runclub")).toBe("RU");
  });
});

/** The API the Projects page and the Overview tab read. */
class FakeHome {
  setup = setupState();
  projects: ProjectInfo[] = [];
  connections: ConnectionSummary[] = [];
  mcp = mcp(false);
  actions = actionsList({});
  unassigned = NO_UNASSIGNED;
  /** P24.05: the project's memory and repositories, keyed by project ID (absent: the route 404s). */
  memory: Record<string, unknown> = {};
  repos: Record<string, unknown[]> = {};

  fetch = (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const path = new URL(request.url).pathname;
    const routes: Record<string, unknown> = {
      "/api/auth/status": {
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      },
      "/api/setup": this.setup,
      "/api/projects": this.projects,
      "/api/connections": this.connections,
      "/api/mcp": this.mcp,
      "/api/actions": this.actions,
      "/api/unassigned": this.unassigned,
      "/api/system": { version: "0.0.0-test" },
    };
    const detail = /^\/api\/projects\/([^/]+)$/.exec(path);
    if (detail !== null) {
      const p = this.projects.find((x) => x.project_id === detail[1]);
      if (p !== undefined) {
        routes[path] = { project: p, bindings: [], connections: [] };
      }
    }
    const sub = /^\/api\/projects\/([^/]+)\/(memory|repos)$/.exec(path);
    if (sub !== null) {
      const [, id = "", kind] = sub;
      const found = kind === "memory" ? this.memory[id] : this.repos[id];
      if (found !== undefined) routes[path] = found;
    }
    const body = routes[path];
    if (body === undefined) return Promise.resolve(json({ detail: `unexpected ${path}` }, 404));
    return Promise.resolve(json(body));
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(server: FakeHome, path: string) {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  render(<App router={createAppRouter({ initialPath: path })} client={client} />);
}

/** No money, percentage or business metric word on the page (U-01). */
function expectNoBusinessNumbers() {
  const text = document.body.textContent;
  expect(text).not.toMatch(/[$€£¥%]/);
  expect(text).not.toMatch(/\b(revenue|installs?|roas|ltv|arpu|cpi|retention|churn)\b/i);
}

beforeEach(() => {
  setCsrfToken(null);
});

afterEach(() => {
  cleanup();
});

describe("Projects page", () => {
  it("shows an empty state and the full checklist on a fresh install", async () => {
    const server = new FakeHome();
    renderPanel(server, "/projects");
    expect(await screen.findByText("Create your first project")).toBeInTheDocument();
    const checklist = await screen.findByRole("region", { name: "Finish setting up" });
    const steps = within(checklist).getAllByRole("listitem");
    expect(steps.map((s) => s.dataset.step)).toEqual(["key", "project", "app", "source", "agent"]);
    expect(within(checklist).getByText("1 of 5 steps done")).toBeInTheDocument();
    expect(within(checklist).getByRole("link", { name: "Create token" })).toHaveAttribute(
      "href",
      "/agents",
    );
    // V-40: nothing to fix collapses to one line without its own heading
    expect(await screen.findByText("All good: nothing needs your attention.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Needs your attention" })).toBeNull();
    await expectAccessible();
  });

  it("renders project cards with app monograms, source marks and status, and agrees with the checklist", async () => {
    const server = new FakeHome();
    server.projects = [
      project("p-1", "Simple Kashbok", [
        app("a1", "Simple Kashbok", "ios"),
        app("a2", "Simple Kashbok", "android"),
      ]),
      project("p-2", "Run Club"),
    ];
    server.connections = [
      connection({ connection_id: "rc", owner_project_id: "p-1" }),
      connection({
        connection_id: "ads",
        source: "google_ads",
        display_name: "Google Ads",
        level: "account",
        status: "auth_error",
        projects: [{ project_id: "p-1", name: "Simple Kashbok", parts: 1 }],
      }),
    ];
    server.actions = actionsList({ "p-1": 2 });
    renderPanel(server, "/projects");

    const cards = await screen.findByRole("list", { name: "Projects" });
    const kashbok = within(cards).getByRole("link", { name: "Simple Kashbok" }).closest("li");
    if (kashbok === null) throw new Error("no card");
    const card = within(kashbok);
    expect(card.getAllByText("SK")).toHaveLength(2);
    expect(card.getByText("iOS")).toBeInTheDocument();
    expect(card.getByText("Android")).toBeInTheDocument();
    const marks = await card.findByRole("list", { name: "Sources of Simple Kashbok" });
    // P13.28 (R-16): each logo is named with its source and state, and shows it in a tooltip
    const googleAds = within(marks).getByRole("img", { name: /^Google Ads: \S/ });
    expect(within(marks).getByRole("img", { name: /^RevenueCat: \S/ })).toBeInTheDocument();
    expect(googleAds).toHaveAttribute("tabindex", "0");
    expect(googleAds.querySelector("[title]")).toBeNull();
    act(() => {
      googleAds.focus();
    });
    const tip = await screen.findByRole("tooltip");
    expect(tip).toHaveTextContent(googleAds.getAttribute("aria-label") ?? "missing");
    act(() => {
      googleAds.blur();
    });
    await waitFor(() => {
      expect(card.getByText("1 source needs attention")).toBeInTheDocument();
    });
    expect(card.getByText("2 waiting for approval")).toBeInTheDocument();
    const run = within(cards).getByRole("link", { name: "Run Club" }).closest("li");
    if (run === null) throw new Error("no card");
    expect(within(run).getByText("No apps or sources yet")).toBeInTheDocument();

    // a source is connected, so the checklist does not ask for one
    const checklist = await screen.findByRole("region", { name: "Finish setting up" });
    const source = checklist.querySelector('[data-step="source"]');
    expect(source).toHaveTextContent("Connect a source(done)");
    expect(within(source as HTMLElement).queryByRole("link")).toBeNull();

    const attention = await screen.findByRole("list", { name: "Problems to fix" });
    const rows = within(attention).getAllByRole("listitem");
    expect(rows.map((r) => r.textContent)).toEqual([
      "Google Ads: the source rejected the saved keyReconnect",
      "2 ad changes wait for your approvalReview",
    ]);
    for (const row of rows) expect(within(row).getAllByRole("link")).toHaveLength(1);
    expect(within(attention).getByRole("link", { name: "Reconnect" })).toHaveAttribute(
      "href",
      "/connections/ads",
    );
    expectNoBusinessNumbers();
    await expectAccessible();
  });

  // Regression (P13.27, R-04): the demo projects on the Projects page read "No source connected".
  it("shows demo projects as connected with Demo data, no repeated alias and named unassigned items", async () => {
    const server = new FakeHome();
    server.setup = {
      ...setupState(),
      mode: "demo",
      demo: { status: "done", error: null },
      project_id: null,
    };
    server.projects = [
      {
        ...project("p-habit", "Example Habits", [app("a1", "Example Habits", "ios")]),
        aliases: ["example habits", "habits"],
      },
    ];
    server.connections = [
      demoConnection({ connection_id: "rc", owner_project_id: "p-habit" }),
      demoConnection({
        connection_id: "ads",
        source: "google_ads",
        display_name: "Google Ads",
        level: "account",
        projects: [{ project_id: "p-habit", name: "Example Habits", parts: 1 }],
      }),
    ];
    server.unassigned = {
      ...NO_UNASSIGNED,
      campaigns: [unassignedItem("campaign", "c1"), unassignedItem("campaign", "c2")],
    };
    renderPanel(server, "/projects");
    const cards = await screen.findByRole("list", { name: "Projects" });
    const habit = within(cards).getByRole("link", { name: "Example Habits" }).closest("li");
    if (habit === null) throw new Error("no card");
    const card = within(habit);
    await waitFor(() => {
      expect(card.getByText("Demo data · 2 sources connected")).toBeInTheDocument();
    });
    expect(card.queryByText("No source connected")).toBeNull();
    expect(card.getByText("Also called: habits")).toBeInTheDocument();
    const checklist = await screen.findByRole("region", { name: "Finish setting up" });
    expect(checklist.querySelector('[data-step="source"]')).toHaveTextContent("(done)");
    expect(within(checklist).getByRole("link", { name: "Create token" })).toBeInTheDocument();
    const attention = await screen.findByRole("list", { name: "Problems to fix" });
    expect(
      within(attention)
        .getAllByRole("listitem")
        .map((r) => r.textContent),
    ).toEqual(["2 campaigns aren't in a project yetAssign"]);
    await expectAccessible();
  });

  it("never says 'All good' while a first sync waits: when it starts, with Sync now (P13.25, R-06)", async () => {
    const server = new FakeHome();
    server.projects = [project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")])];
    server.connections = [
      connection({
        connection_id: "rc",
        owner_project_id: "p-1",
        sync: {
          ...WITH_DATA,
          has_data: false,
          feeds_done: 0,
          feeds_failed: 0,
          feeds_retrying: 0,
          feeds_attention: 0,
          awaiting_publish: false,
          covered_through: null,
          next_run_at: new Date(Date.now() + 20 * 60_000).toISOString(),
        },
      }),
    ];
    server.mcp = mcp(true);
    renderPanel(server, "/projects");
    const waiting = await screen.findByRole("list", { name: "First syncs" });
    expect(waiting).toHaveTextContent(/^RevenueCat · First sync at .+\(in about 20 min\)Sync now$/);
    expect(within(waiting).getByRole("button", { name: "Sync now: RevenueCat" })).toBeEnabled();
    expect(screen.getByText("Nothing else needs your attention.")).toBeInTheDocument();
    expect(screen.queryByText(/All good/)).toBeNull();
    const cards = await screen.findByRole("list", { name: "Projects" });
    expect(cards).toHaveTextContent(/First sync at .+\(in about 20 min\)/);
    await expectAccessible();
  });

  it("hides the checklist once every step is done", async () => {
    const server = new FakeHome();
    server.projects = [project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")])];
    server.connections = [
      connection({ connection_id: "rc", owner_project_id: "p-1", sync: WITH_DATA }),
    ];
    server.mcp = mcp(true);
    renderPanel(server, "/projects");
    expect(await screen.findByText("1 source connected")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Finish setting up" })).toBeNull();
  });
});

describe("project Overview tab", () => {
  it("shows apps, sources with their state and the project's own problems", async () => {
    const server = new FakeHome();
    server.projects = [
      project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")]),
      project("p-2", "Run Club"),
    ];
    server.connections = [
      connection({ connection_id: "rc", owner_project_id: "p-1", status: "auth_error" }),
      connection({ connection_id: "other", owner_project_id: "p-2", display_name: "RC Run" }),
    ];
    server.actions = actionsList({ "p-1": 1, "p-2": 4 });
    renderPanel(server, "/projects/p-1/overview");

    const apps = await screen.findByRole("list", { name: "Apps of this project" });
    expect(within(apps).getByText("KA")).toBeInTheDocument();
    expect(within(apps).getByText("iOS")).toBeInTheDocument();
    expect(within(apps).getByText("com.example.a1")).toBeInTheDocument();
    const sources = await screen.findByRole("list", { name: "Sources of this project" });
    expect(within(sources).getByText("Needs attention")).toBeInTheDocument();
    expect(within(sources).queryByText("RC Run")).toBeNull();
    // P13.31: the attention row names the problem, so the status line does not say it a second time
    expect(screen.queryByText("1 source needs attention")).toBeNull();
    expect(
      screen.getByRole("link", { name: "1 ad change waits for your approval" }),
    ).toHaveAttribute("href", "/actions");
    const attention = screen.getByRole("list", { name: "Problems to fix" });
    expect(
      within(attention)
        .getAllByRole("listitem")
        .map((r) => r.textContent),
    ).toEqual(["RevenueCat: the source rejected the saved keyReconnect"]);
    expectNoBusinessNumbers();
    await expectAccessible();
  });

  it("offers Sync now next to a source waiting for its first sync (P13.25, R-06)", async () => {
    const server = new FakeHome();
    server.projects = [project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")])];
    server.connections = [connection({ connection_id: "rc", owner_project_id: "p-1" })];
    renderPanel(server, "/projects/p-1/overview");
    const waiting = await screen.findByRole("list", { name: "First syncs" });
    expect(waiting).toHaveTextContent(/^Waiting for RevenueCat's first syncSync now$/);
    expect(within(waiting).getByRole("button", { name: "Sync now: RevenueCat" })).toBeEnabled();
    expect(screen.queryByText(/All good/)).toBeNull();
    // the same status word and icon as on every other screen (R-13)
    const sources = await screen.findByRole("list", { name: "Sources of this project" });
    expect(sources.querySelector("[data-health]")).toHaveAttribute("data-health", "verified");
    expect(sources.querySelector("[data-health]")).toHaveTextContent("Key verified");
    // P13.31: the waiting line draws the Sources list's icon for the same state, and the status line
    // above does not repeat the waiting line
    expect(waiting.querySelector("[data-health]")).toHaveAttribute("data-health", "verified");
    expect(document.querySelector("p[data-status]")).toBeNull();
  });

  it("draws the Sources list's icon for a running first sync on the waiting line (P13.31)", async () => {
    const server = new FakeHome();
    server.projects = [project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")])];
    const base = connection({ connection_id: "rc", owner_project_id: "p-1" });
    server.connections = [{ ...base, sync: { ...base.sync, activity: "running", feeds_total: 2 } }];
    renderPanel(server, "/projects/p-1/overview");
    const waiting = await screen.findByRole("list", { name: "First syncs" });
    expect(waiting).toHaveTextContent("RevenueCat · First sync running");
    const sources = await screen.findByRole("list", { name: "Sources of this project" });
    expect(sources.querySelector("[data-health]")).toHaveAttribute("data-health", "syncing");
    expect(waiting.querySelector("[data-health]")).toHaveAttribute("data-health", "syncing");
    // said once: by the waiting line, not again by the status line
    expect(screen.getAllByText(/First sync running/)).toHaveLength(1);
  });

  it("shows empty states with one action each", async () => {
    const server = new FakeHome();
    server.projects = [project("p-1", "Kashbok")];
    renderPanel(server, "/projects/p-1/overview");
    expect(await screen.findByText("No apps yet")).toBeInTheDocument();
    expect(await screen.findByText("No source connected")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add app" })).toHaveAttribute(
      "href",
      "/projects/p-1/apps",
    );
    expect(screen.getByRole("link", { name: "Connect a source" })).toHaveAttribute(
      "href",
      "/projects/p-1/sources",
    );
    expect(screen.getByText("No apps or sources yet")).toBeInTheDocument();
    await expectAccessible();
  });

  it("leads with operational tiles, the Ready list and copy-only questions, no business number (P24.05, X-04)", async () => {
    const server = new FakeHome();
    server.projects = [project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")])];
    server.connections = [
      connection({ connection_id: "rc", owner_project_id: "p-1", status: "auth_error" }),
      connection({ connection_id: "rc2", owner_project_id: "p-1", display_name: "RC two" }),
    ];
    server.actions = actionsList({ "p-1": 2 });
    server.memory["p-1"] = {
      provenance: "MIA memory",
      project_id: "p-1",
      brief: "",
      notes: [],
      archived: [],
      usage: {
        bytes_used: 1200,
        bytes_limit: 80000,
        notes: 4,
        note_limit: 30,
        pending_review: 1,
        to_review: 1,
      },
    };
    server.repos["p-1"] = [];
    renderPanel(server, "/projects/p-1/overview");

    const tiles = await screen.findByRole("list", { name: "Project at a glance" });
    await waitFor(() => {
      expect(within(tiles).getByRole("link", { name: /^Memory/ })).toHaveTextContent(
        "Memory4 notes1 held for you",
      );
    });
    const sources = within(tiles).getByRole("link", { name: /^Sources/ });
    expect(sources).toHaveTextContent("2 connected");
    expect(sources).toHaveTextContent("1 failing");
    expect(sources).toHaveAttribute("href", "/projects/p-1/sources");
    expect(within(tiles).getByRole("link", { name: /^Approvals/ })).toHaveTextContent(
      "2 waiting for you",
    );
    expect(within(tiles).getByRole("link", { name: /^Code/ })).toHaveTextContent("No repository");

    const ready = screen.getByRole("region", { name: "Ready for your agent" });
    expect(within(ready).getByText("3 of 4 ready")).toBeInTheDocument();
    expect(within(ready).getByRole("link", { name: "Add repository" })).toHaveAttribute(
      "href",
      "/projects/p-1/repos",
    );

    const ask = screen.getByRole("region", { name: "Ask your agent" });
    expect(ask).toHaveTextContent("Copy only: MIA does not answer.");
    const copies = within(ask).getAllByRole("button");
    expect(copies.length).toBeGreaterThan(0);
    expect(copies.every((b) => b.textContent === "Copy")).toBe(true);
    expect(ask).toHaveTextContent("Use MIA.");
    expectNoBusinessNumbers();
    await expectAccessible();
  });

  // P24.64 (XF-16): a link action reads as a link, underlined before any hover
  it("underlines Add repository, Open memory and Manage apps", async () => {
    const server = new FakeHome();
    server.projects = [project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")])];
    server.memory["p-1"] = {
      provenance: "MIA memory",
      project_id: "p-1",
      brief: "",
      notes: [],
      archived: [],
      usage: {
        bytes_used: 0,
        bytes_limit: 80000,
        notes: 0,
        note_limit: 30,
        pending_review: 0,
        to_review: 0,
      },
    };
    server.repos["p-1"] = [];
    renderPanel(server, "/projects/p-1/overview");
    const ready = await screen.findByRole("region", { name: "Ready for your agent" });
    for (const name of ["Add repository", "Open memory"]) {
      const link = await within(ready).findByRole("link", { name });
      expect(link).toHaveClass("underline");
      expect(link.className).not.toContain("hover:underline");
    }
    expect(screen.getByRole("link", { name: "Manage apps" })).toHaveClass("underline");
  });

  it("says every part is ready once apps, sources, code and memory are there", async () => {
    const server = new FakeHome();
    server.projects = [project("p-1", "Kashbok", [app("a1", "Kashbok", "ios")])];
    server.connections = [connection({ connection_id: "rc", owner_project_id: "p-1" })];
    server.memory["p-1"] = {
      provenance: "MIA memory",
      project_id: "p-1",
      brief: "",
      notes: [],
      archived: [],
      usage: {
        bytes_used: 10,
        bytes_limit: 80000,
        notes: 1,
        note_limit: 30,
        pending_review: 0,
        to_review: 0,
      },
    };
    server.repos["p-1"] = [
      {
        connection_id: "gh",
        connection_name: "GitHub",
        created_at: "2026-11-01T12:00:00Z",
        default_branch: "main",
        paths: [],
        repo: "\u4e1c\u4eac/app",
        role: "app",
      },
    ];
    renderPanel(server, "/projects/p-1/overview");
    const ready = await screen.findByRole("region", { name: "Ready for your agent" });
    await waitFor(() => {
      expect(within(ready).getByText("4 of 4 ready")).toBeInTheDocument();
    });
    expect(within(ready).queryAllByRole("link")).toHaveLength(0);
    const tiles = screen.getByRole("list", { name: "Project at a glance" });
    expect(within(tiles).getByRole("link", { name: /^Code/ })).toHaveTextContent("1 repository");
    expect(within(tiles).getByRole("link", { name: /^Approvals/ })).toHaveTextContent(
      "None waiting",
    );
    expect(within(tiles).getByRole("link", { name: /^Memory/ })).toHaveTextContent("Nothing held");
  });
});
