// SPDX-License-Identifier: AGPL-3.0-only

import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/app";
import {
  type ConnectionDetail,
  type ConnectionSummary,
  createApiClient,
  type DiscoveredPartInfo,
  type ProjectInfo,
  getCsrfToken,
  setCsrfToken,
  type StreamInfo,
  type SyncInfo,
  type WarehousePublish,
} from "@/api/client";
import {
  feedName,
  feedStatus,
  intervalText,
  keyWorksText,
  scheduleOptions,
  scheduleText,
} from "@/connections/feeds";
import { fixAction } from "@/connections/fix";
import { HealthBadge } from "@/connections/parts";
import { SYNC_EVERY_HINT, SYNC_EVERY_RANGE_ERROR } from "@/connections/sync-every";
import { SEARCH_LABEL } from "@/components/list-search";
import { CREDENTIAL_SAVED_LINE, expiryText } from "@/connections/shared";
import {
  cardHealth,
  combinedHealth,
  connectionHealth,
  connectionProjects,
  dataState,
  firstSyncLine,
  firstSyncText,
  historyLine,
  nextRunText,
  noSyncReason,
  syncLine,
} from "@/connections/state";
import { useSearchPages } from "@/hooks/use-search-pages";
import { ageText, zoneText } from "@/lib/time";
import { createAppRouter } from "@/router";
import {
  HISTORY_PAUSED_TEXT,
  historyDepthHint,
  historyDepthRangeError,
} from "@/connections/history-text";
import { expectAccessible } from "@/test/axe";
import { PUBLISH_FAILING, PUBLISHING_OK } from "@/test/warehouse";

const SECRET = "panel-test-credential-value";

/** An in-memory stand-in for the P2.05 connections API: one account connection with two streams. */
class FakeConnections {
  credential: Record<string, string> | null = null;
  writeCredential: Record<string, string> | null = null;
  writesAvailable = true;
  /** P24.55: Meta Ads and TikTok Ads ship as demo data only. */
  availableInThisVersion = true;
  startBodies: unknown[] = [];
  userOAuth = false;
  /** P13.25: a saved OAuth client whose read sign-in has not happened yet. */
  needsSignIn = false;
  /** P13.26: the Guardrails master switch the Ad changes section reads. */
  masterSwitch = false;
  completed: unknown = null;
  requests: string[] = [];
  /** P24.85: the Outbound calls rows of Settings (`off_reason` of the built-in ECB source). */
  outbound: { source: string; off_reason: string | null }[] = [];
  /** P13.10: the list's connections (`null`: the one example connection), discovery and bindings. */
  listed: ConnectionSummary[] | null = null;
  unassignedCampaigns = 0;
  status = "active";
  /** P24.32: the connection is the demo's, on sample data. */
  demo = false;
  expiresAt: string | null = "2026-12-01T00:00:00Z";
  lastSyncAt: string | null = "2026-10-31T11:00:00Z";
  warehouse: WarehousePublish = PUBLISHING_OK;
  /** P13.18: the connection's data state; "Sync now" moves it to `queued`. */
  sync: SyncInfo = {
    activity: "idle",
    has_data: true,
    feeds_total: 2,
    feeds_done: 2,
    feeds_failed: 0,
    feeds_retrying: 0,
    feeds_attention: 0,
    awaiting_publish: false,
    next_run_at: "2026-10-31T18:00:00Z",
    covered_through: "2026-10-30",
    can_sync_now: true,
  };
  syncRequests = 0;
  /** P11.57: the connection's "Sync every" and the bodies its PATCH received. */
  syncEvery = "3h";
  syncEveryBodies: (string | null)[] = [];
  /** P11.55: the history import controls and the bodies their PATCH received. */
  historyPaused = false;
  historyDepth: number | null = null;
  historyBodies: unknown[] = [];
  /** P11.44: the feeds whose failed history parts were queued again. */
  retryRequests: string[] = [];
  boundExtra: { project_id: string; project_name: string; selector_value: string }[] = [];
  bindingBodies: { project: string; body: unknown }[] = [];
  discovered: DiscoveredPartInfo[] = [
    {
      label: "Studio main",
      selector_type: "ad_account",
      selector_value: "act_1",
      project_id: "p-snap",
      project_name: "Snap Notes",
    },
    {
      label: "Studio spare",
      selector_type: "ad_account",
      selector_value: "act_9",
      project_id: null,
      project_name: null,
    },
  ];
  streams: StreamInfo[] = [
    // its newest scheduled pull failed (the fake's error below); P11.54 reads the feed's health
    {
      ...stream("insights_daily", "6h", { total: 4, done: 2, failed: 1, pending: 1 }),
      health: "failed",
    },
    stream("campaigns", "1d", { total: 0, done: 0, failed: 0, pending: 0 }),
  ];

  summary(): ConnectionSummary {
    return {
      connection_id: "conn-ex",
      source: "example_ads",
      display_name: "Example Ads (Studio)",
      level: "account",
      owner_project_id: null,
      status: this.status,
      expires_at: this.expiresAt,
      credential_set: this.credential !== null,
      needs_sign_in: this.needsSignIn,
      demo: this.demo,
      demo_data: this.demo,
      writes_available: this.writesAvailable,
      writes_enabled: this.writeCredential !== null,
      available_in_this_version: this.availableInThisVersion,
      projects: [
        { project_id: "p-run", name: "Run Club", parts: 1 },
        { project_id: "p-snap", name: "Snap Notes", parts: 2 },
      ],
      streams_on: this.streams.filter((s) => s.enabled).length,
      streams_total: this.streams.length,
      sync_every: this.syncEvery,
      history_paused: this.historyPaused,
      history_depth_days: this.historyDepth,
      history_depth_max: 1095,
      last_sync_at: this.lastSyncAt,
      sync: this.sync,
      warehouse: this.warehouse,
    };
  }

  detail(): ConnectionDetail {
    return {
      connection: this.summary(),
      connector_available: true,
      user_oauth: this.userOAuth,
      credential_fields: [
        {
          name: "token",
          title: "API token",
          description: null,
          required: true,
          multiline: false,
          secret: true,
          options: null,
        },
      ],
      bindings: [
        {
          project_id: "p-snap",
          project_name: "Snap Notes",
          selector_type: "ad_account",
          selector_value: "act_1",
          method: "manual",
        },
        {
          project_id: "p-run",
          project_name: "Run Club",
          selector_type: "ad_account",
          selector_value: "act_2",
          method: "auto",
        },
        ...this.boundExtra.map((b) => ({
          ...b,
          selector_type: "ad_account",
          method: "manual" as const,
        })),
      ],
      streams: this.streams,
      errors: this.errors,
      recent_runs: this.runs,
    };
  }

  /** P24.05: the connection's last runs (`recent_runs`). */
  runs: NonNullable<ConnectionDetail["recent_runs"]> = [];
  errors: ConnectionDetail["errors"] = [
    {
      stream: "insights_daily",
      kind: "backfill",
      window_start: "2026-01-01",
      window_end: "2026-01-30",
      failed_at: "2026-10-31T12:05:00Z",
      error: "401 token rejected",
      error_kind: null,
      resolved_at: null,
    },
  ];

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    this.requests.push(`${request.method} ${url.pathname}`);
    if (url.pathname === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (url.pathname === "/api/connections") return json(this.listed ?? [this.summary()]);
    if (url.pathname === "/api/projects") return json(PROJECTS);
    if (url.pathname === "/api/human-links/open") return json({ requests: [] }); // P24.10
    if (url.pathname === "/api/unassigned") {
      const campaign = (n: number) => ({
        kind: "campaign",
        source: "example_ads",
        value: `c-${String(n)}`,
        name: `Campaign ${String(n)}`,
        account_id: null,
        status: null,
        reason: "unbound",
        assigned_project_id: null,
        connections: [],
      });
      return json({
        campaigns: Array.from({ length: this.unassignedCampaigns }, (_, n) => campaign(n)),
        store_apps: [],
        ad_units: [],
        projects: [],
        generation: this.unassignedCampaigns === 0 ? null : 7,
        published_at: null,
        truncated: false,
      });
    }
    if (url.pathname === "/api/connections/conn-ex/test" && request.method === "POST") {
      this.status = "active";
      return json({ ok: true, status: "active", message: "Read 2 ad accounts.", error: null });
    }
    const retry = /^\/api\/connections\/conn-ex\/streams\/([\w-]+)\/retry-history$/.exec(
      url.pathname,
    );
    if (retry !== null && request.method === "POST") {
      // P11.44: exactly the feed's failed history parts go back to the queue
      const feed = retry[1] ?? "";
      const parts = this.sync.history?.streams?.[feed];
      if (this.sync.history === undefined || parts === undefined || parts.failed === 0) {
        return json({ detail: "this data feed has no failed history part to retry" }, 409);
      }
      this.retryRequests.push(feed);
      const again = { ...parts, failed: 0, pending: parts.pending + parts.failed };
      this.sync = {
        ...this.sync,
        history: {
          ...this.sync.history,
          failed: this.sync.history.failed - parts.failed,
          pending: this.sync.history.pending + parts.failed,
          streams: { ...this.sync.history.streams, [feed]: again },
        },
      };
      return json(this.detail());
    }
    if (url.pathname === "/api/connections/conn-ex/sync" && request.method === "POST") {
      this.syncRequests += 1;
      this.sync = { ...this.sync, activity: "queued" };
      return json(this.detail());
    }
    if (url.pathname === "/api/connections/conn-ex/discover" && request.method === "POST") {
      return json({ ok: true, parts: this.discovered, error: null });
    }
    const bind = /^\/api\/projects\/([\w-]+)\/bindings$/.exec(url.pathname);
    if (bind !== null && request.method === "POST") {
      const projectId = bind[1] ?? "";
      const target = PROJECTS.find((p) => p.project_id === projectId);
      if (target === undefined) return json({ detail: "no such project" }, 404);
      const sent = body as { selector_value: string };
      this.bindingBodies.push({ project: projectId, body });
      this.boundExtra.push({
        project_id: projectId,
        project_name: target.name,
        selector_value: sent.selector_value,
      });
      return json({ project: target, bindings: [], connections: [] });
    }
    if (url.pathname === "/api/connections/conn-ex" && request.method === "DELETE") {
      this.credential = null;
      this.writeCredential = null;
      this.status = "disconnected";
      this.sync = { ...this.sync, activity: "idle", next_run_at: null, can_sync_now: false };
      return json(this.detail());
    }
    if (
      url.pathname === "/api/connections/conn-ex" &&
      request.method === "PATCH" &&
      typeof body === "object" &&
      body !== null &&
      !("sync_every" in body)
    ) {
      // P11.55: pause and depth (1 to the declared 1,095 days), like the API
      this.historyBodies.push(body);
      const sent = body as { history_paused?: boolean; history_depth_days?: number | null };
      if (sent.history_depth_days !== undefined && sent.history_depth_days !== null) {
        if (sent.history_depth_days < 1 || sent.history_depth_days > 1095) {
          return json({ detail: "History depth must be between 1 and 1095 days" }, 422);
        }
        this.historyDepth = sent.history_depth_days;
      }
      if (sent.history_paused !== undefined) this.historyPaused = sent.history_paused;
      return json(this.detail());
    }
    if (url.pathname === "/api/connections/conn-ex" && request.method === "PATCH") {
      // P11.57: "Sync every" is 1 to 24 hours, like the API (ADR-0038)
      const sent = (body as { sync_every?: string | null }).sync_every;
      this.syncEveryBodies.push(sent ?? null);
      const hours = sent === undefined || sent === null ? 3 : Number(/^(\d+)h$/.exec(sent)?.[1]);
      if (!(hours >= 1 && hours <= 24)) {
        return json({ detail: "Sync every must be between 1 and 24 hours" }, 422);
      }
      this.syncEvery = hours === 24 ? "1d" : `${String(hours)}h`;
      return json(this.detail());
    }
    if (url.pathname === "/api/connections/conn-ex") return json(this.detail());
    if (url.pathname === "/api/connections/conn-ex/credential" && request.method === "PUT") {
      this.credential = (body as { values: Record<string, string> }).values;
      return json(this.detail());
    }
    if (url.pathname === "/api/connections/conn-ex/writes" && request.method === "PUT") {
      const { values } = body as { values: Record<string, string> };
      if (values.token === "rejected") {
        return json({ detail: "the write credential was not saved: the token was rejected" }, 422);
      }
      this.writeCredential = values;
      return json(this.detail());
    }
    if (url.pathname === "/api/connections/conn-ex/writes" && request.method === "DELETE") {
      this.writeCredential = null;
      return json(this.detail());
    }
    if (url.pathname === "/api/connections/conn-ex/oauth/start" && request.method === "POST") {
      this.startBodies.push(body);
      const redirect = (body as { redirect_uri: string }).redirect_uri;
      return json({
        authorization_url: `https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=${redirect}`,
      });
    }
    if (url.pathname === "/api/oauth/complete" && request.method === "POST") {
      this.completed = body;
      const { code } = body as { code: string };
      return json(
        code === "good"
          ? { ok: true, connection_id: "conn-ex", error: null }
          : {
              ok: false,
              connection_id: "conn-ex",
              error: {
                kind: "AuthError",
                reason: "Google refused the sign-in code.",
                fix_url: null,
              },
            },
      );
    }
    const match = /^\/api\/connections\/conn-ex\/streams\/(\w+)$/.exec(url.pathname);
    if (match !== null && request.method === "PATCH") {
      const target = this.streams.find((s) => s.name === match[1]);
      if (target === undefined) return json({ detail: "no such stream" }, 404);
      const change = body as { enabled?: boolean; every?: string | null };
      if (change.every === "1h") {
        return json(
          { detail: "the schedule cannot be shorter than the connector's interval" },
          422,
        );
      }
      if (change.enabled !== undefined) target.enabled = change.enabled;
      if (change.every !== undefined) {
        // P11.57: null follows "Sync every" again (here the feed's floor, longer than 3h)
        target.every = change.every ?? target.min_every;
        target.effective_every = target.every;
        target.overridden = change.every !== null;
        target.interval_reason = change.every === null ? "freshness_floor" : "override";
      }
      return json(this.detail());
    }
    if (url.pathname.startsWith("/api/connections/")) {
      return json({ detail: "connection nope does not exist" }, 404);
    }
    if (url.pathname === "/api/settings") return json({ outbound: this.outbound });
    if (url.pathname === "/api/actions/settings") {
      return json({
        master_switch: this.masterSwitch,
        platforms: [],
        limits: [],
        ceilings: [],
        events: [],
        reauthentication: "",
        notice: "",
      });
    }
    return json({ detail: `unexpected ${request.method} ${url.pathname}` }, 500);
  };
}

function projectInfo(id: string, name: string): ProjectInfo {
  return {
    project_id: id,
    name,
    aliases: [],
    description: null,
    reporting_currency_hint: null,
    created_at: "2026-11-01T12:00:00Z",
    apps: [],
  };
}

const PROJECTS: ProjectInfo[] = [
  projectInfo("p-run", "Run Club"),
  projectInfo("p-snap", "Snap Notes"),
];

const NO_BACKFILL: StreamInfo["backfill"] = { total: 0, done: 0, failed: 0, pending: 0 };

function stream(name: string, every: string, backfill: StreamInfo["backfill"]): StreamInfo {
  return {
    name,
    enabled: true,
    every,
    effective_every: every,
    // a 3h "Sync every" under a longer floor: the feed's own floor sets its interval (ADR-0038)
    interval_reason: "freshness_floor",
    min_every: every,
    publication_time: null,
    publication_tz: null,
    declared_every: every,
    overridden: false,
    restatement_days: 28,
    backfill_depth_days: 1095,
    retention_window_days: null,
    last_success_at: null,
    backfill,
    activity: "idle",
    health: "never_synced",
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(server: FakeConnections, path: string) {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  return render(<App router={createAppRouter({ initialPath: path })} client={client} />);
}

beforeEach(() => {
  setCsrfToken(null);
});

describe("connections", () => {
  it("lists connections with mark, kind, status, last sync and assigned projects (P13.10)", async () => {
    vi.useFakeTimers({ now: new Date("2026-10-31T12:00:00Z"), toFake: ["Date"] });
    try {
      const server = new FakeConnections();
      server.credential = { token: "x" };
      server.listed = [
        server.summary(),
        {
          ...server.summary(),
          connection_id: "conn-rc",
          source: "revenuecat",
          display_name: "RevenueCat (Snap)",
          level: "project",
          owner_project_id: "p-snap",
          status: "auth_error",
          expires_at: null,
          projects: [],
          last_sync_at: null,
        },
      ];
      renderPanel(server, "/connections");
      await screen.findByRole("heading", { level: 1, name: "Connections" });
      const table = await screen.findByRole("table", { name: "Saved connections" });
      expect(
        within(table)
          .getAllByRole("columnheader")
          .map((h) => h.textContent),
      ).toEqual(["Connection", "Kind", "Status", "Sync", "Projects"]);
      const ex = within(table).getByRole("row", { name: /Example Ads/ });
      expect(within(ex).getByRole("link", { name: "Example Ads (Studio)" })).toHaveAttribute(
        "href",
        "/connections/conn-ex",
      );
      expect(ex).toHaveTextContent("Shared");
      // P13.18: the data state, never a bare "Connected"; the newest day and the next run in one line
      expect(ex.querySelector("[data-health]")).toHaveTextContent("Data available");
      expect(ex.querySelector("[data-sync-line]")).toHaveTextContent(
        /^Data through 2026-10-30 · last sync 1 h ago · next sync 2026-10-31 18:00 UTC \(in about 6 h\)$/,
      );
      expect(ex.querySelector("[data-sync-line]")).toHaveAttribute(
        "title",
        "Your time: 2026-10-31 18:00 GMT",
      );
      const projects = within(ex).getByRole("list", { name: "Projects of Example Ads (Studio)" });
      expect(
        within(projects)
          .getAllByRole("listitem")
          .map((li) => li.textContent),
      ).toEqual(["Run Club", "Snap Notes"]);
      expect(ex).not.toHaveTextContent("example_ads"); // no raw source ID (C-02)

      const rc = within(table).getByRole("row", { name: /RevenueCat/ });
      // the provider's mark from the P13.03 registry, never a raw source ID
      expect(rc.querySelector("[data-mark-tone]")).not.toBeNull();
      expect(rc).toHaveTextContent("Project-only");
      expect(rc.querySelector("[data-health]")).toHaveTextContent("Needs attention");
      expect(rc).toHaveTextContent("Not syncing");
      expect(rc).not.toHaveTextContent("Never");
      // R-03: a project-only connection belongs to its owner project even without a binding
      expect(rc).not.toHaveTextContent("Not assigned");
      expect(
        within(within(rc).getByRole("list", { name: "Projects of RevenueCat (Snap)" }))
          .getAllByRole("listitem")
          .map((li) => li.textContent),
      ).toEqual(["Snap Notes"]);
    } finally {
      vi.useRealTimers();
    }
  });

  // Regression (P13.27, R-04): the demo's connections read "No credential" on Connections
  it("shows the demo's connections with a Demo data badge", async () => {
    const server = new FakeConnections();
    server.listed = [{ ...server.summary(), status: "active", credential_set: false, demo: true }];
    renderPanel(server, "/connections");
    const table = await screen.findByRole("table", { name: "Saved connections" });
    const row = within(table).getByRole("row", { name: /Example Ads/ });
    expect(within(row).getByText("Demo data")).toBeInTheDocument();
    expect(row).toHaveTextContent("Sample data, never syncs");
    expect(row).not.toHaveTextContent("No credential");
  });

  it("says a demo Meta Ads row is demo data only and a demo ad row changes nothing (P24.55)", async () => {
    const server = new FakeConnections();
    const base = server.summary();
    const demo = { ...base, credential_set: false, demo: true, demo_data: true };
    server.listed = [
      {
        ...demo,
        connection_id: "c-meta",
        source: "meta_ads",
        display_name: "Demo Meta",
        writes_available: true,
        available_in_this_version: false,
      },
      {
        ...demo,
        connection_id: "c-gads",
        source: "google_ads",
        display_name: "Demo Google",
        writes_available: true,
      },
      {
        ...demo,
        connection_id: "c-rc",
        source: "revenuecat",
        display_name: "Demo RC",
        writes_available: false,
      },
    ];
    renderPanel(server, "/connections");
    const table = await screen.findByRole("table", { name: "Saved connections" });
    const row = (name: RegExp) => within(table).getByRole("row", { name });
    const meta = row(/Demo Meta/);
    expect(
      within(meta).getByText("Demo data only: not available in this version"),
    ).toBeInTheDocument();
    expect(
      within(meta).getByText("Demo sandbox: nothing is sent to Meta Ads."),
    ).toBeInTheDocument();
    expect(meta).not.toHaveTextContent("Sample data, never syncs");
    const google = row(/Demo Google/);
    expect(within(google).getByText("Sample data, never syncs")).toBeInTheDocument();
    expect(
      within(google).getByText("Demo sandbox: nothing is sent to Google Ads."),
    ).toBeInTheDocument();
    const rc = row(/Demo RC/);
    expect(within(rc).getByText("Sample data, never syncs")).toBeInTheDocument();
    expect(rc).not.toHaveTextContent("Demo sandbox");
  });

  it("groups the list by state, failing first, with a count per group (P24.05, mockup 05a)", async () => {
    const server = new FakeConnections();
    const base = server.summary();
    server.listed = [
      {
        ...base,
        connection_id: "c-fresh",
        display_name: "Fresh one",
        credential_set: true,
        expires_at: null,
      },
      {
        ...base,
        connection_id: "c-demo",
        display_name: "Demo one",
        credential_set: false,
        demo: true,
      },
      { ...base, connection_id: "c-off", display_name: "Off one", credential_set: false },
      {
        ...base,
        connection_id: "c-bad",
        display_name: "Bad one",
        credential_set: true,
        status: "auth_error",
      },
    ];
    renderPanel(server, "/connections");
    const table = await screen.findByRole("table", { name: "Saved connections" });
    const groups = within(table).getAllByRole("rowgroup").slice(1); // after the header
    expect(groups.map((g) => g.getAttribute("aria-label"))).toEqual([
      "Failing (1)",
      "Fresh (1)",
      "Off (1)",
      "Demo data (1)",
    ]);
    expect(
      within(groups[0] as HTMLElement).getByRole("row", { name: /Bad one/ }),
    ).toBeInTheDocument();
    expect(
      within(groups[3] as HTMLElement).getByRole("row", { name: /Demo one/ }),
    ).toBeInTheDocument();
  });

  it("the built-in ECB row on a demo install says why it is off and is not demo data (P24.85)", async () => {
    const server = new FakeConnections();
    const base = server.summary();
    const idle = { ...base.sync, has_data: false, next_run_at: null, covered_through: null };
    server.listed = [
      {
        ...base,
        connection_id: "c-demo",
        display_name: "Demo one",
        credential_set: false,
        demo: true,
        demo_data: true,
      },
      {
        ...base,
        connection_id: "builtin-ecb-fx",
        source: "ecb_fx",
        display_name: "ECB exchange rates",
        credential_set: false,
        expires_at: null,
        demo: false,
        demo_data: false,
        sync: idle,
      },
    ];
    server.outbound = [{ source: "ecb_fx", off_reason: "demo" }];
    renderPanel(server, "/connections");
    const table = await screen.findByRole("table", { name: "Saved connections" });
    const ecb = within(table).getByRole("row", { name: /ECB exchange rates/ });
    expect(
      await within(ecb).findByText(
        "Built in · off while only demo data is here: the demo uses its own sample rates",
      ),
    ).toBeInTheDocument();
    const demoGroup = within(table).getByRole("rowgroup", { name: /^Demo data/ });
    expect(within(demoGroup).queryByRole("row", { name: /ECB exchange rates/ })).toBeNull();
    expect(within(demoGroup).getByRole("row", { name: /Demo one/ })).toBeInTheDocument();
    // P24.96: an idle built-in source holds no key and fetches nothing: Off, never "Key verified" or Fresh
    expect(within(ecb).queryByText("Key verified")).toBeNull();
    expect(within(ecb).getByText("Off")).toBeInTheDocument();
    expect(within(table).queryByRole("rowgroup", { name: /^Fresh/ })).toBeNull();
    expect(within(table).getByRole("rowgroup", { name: /^Off/ })).toBeInTheDocument();
  });

  it("the built-in ECB row without a real source says it starts with the first one (P24.85)", () => {
    const now = new Date("2026-12-25T12:00:00Z");
    const base = new FakeConnections().summary();
    const ecb = {
      ...base,
      connection_id: "builtin-ecb-fx",
      source: "ecb_fx",
      credential_set: false,
      demo: false,
      sync: { ...base.sync, has_data: false, next_run_at: null },
    };
    expect(noSyncReason(ecb, now, "no_source_yet")).toBe(
      "Built in · starts when you connect your first source",
    );
    expect(noSyncReason(ecb, now, "demo")).toBe(
      "Built in · off while only demo data is here: the demo uses its own sample rates",
    );
  });

  it("opens the catalog from the header in a dialog with Close and Esc", async () => {
    renderPanel(new FakeConnections(), "/connections");
    await screen.findByRole("table", { name: "Saved connections" });
    fireEvent.click(screen.getByRole("button", { name: "Connect a source" }));
    const catalog = await screen.findByRole("dialog", { name: "Connect a source" });
    expect(within(catalog).getByRole("button", { name: "Close" })).toBeInTheDocument();
    fireEvent.keyDown(catalog, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("offers Connect a source in the empty state (U-10, E-22)", async () => {
    const server = new FakeConnections();
    server.listed = [];
    renderPanel(server, "/connections");
    await screen.findByText("No connections yet");
    expect(screen.queryByRole("table")).toBeNull();
    // exactly one action: the empty state's, not a second one in the header
    const buttons = screen.getAllByRole("button", { name: "Connect a source" });
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0] as HTMLElement);
    expect(await screen.findByRole("dialog", { name: "Connect a source" })).toBeInTheDocument();
  });

  it("announces items without a project and links to Needs project assignment", async () => {
    const server = new FakeConnections();
    server.unassignedCampaigns = 3;
    renderPanel(server, "/connections");
    const banner = await screen.findByRole("region", { name: "Needs project assignment" });
    // P13.32: the words Projects' "Needs your attention" uses
    expect(banner).toHaveTextContent("3 campaigns aren't in a project yet.");
    expect(within(banner).getByRole("link", { name: "Review" })).toHaveAttribute(
      "href",
      "/connections/unassigned",
    );
  });

  it("shows no assignment banner when nothing waits for a project", async () => {
    renderPanel(new FakeConnections(), "/connections");
    await screen.findByRole("table", { name: "Saved connections" });
    expect(screen.queryByRole("region", { name: "Needs project assignment" })).toBeNull();
  });

  it("replaces the credential without ever showing it", async () => {
    const server = new FakeConnections();
    const view = renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(screen.getByText("No credential is saved for this connection.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add credential" }));
    fireEvent.click(screen.getByRole("button", { name: "Save new credential" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter API token.");

    const field = screen.getByLabelText("API token");
    expect(field).toHaveAttribute("type", "password");
    fireEvent.change(field, { target: { value: SECRET } });
    fireEvent.click(screen.getByRole("button", { name: "Save new credential" }));
    expect(await screen.findByRole("status")).toHaveTextContent("will not be shown again");
    expect(server.credential).toEqual({ token: SECRET });
    // P13.28 (R-21): plain words, no "sealed", no "A credential is saved"
    expect(screen.getByText(CREDENTIAL_SAVED_LINE)).toBeInTheDocument();
    expect(CREDENTIAL_SAVED_LINE).toBe(
      "Your key is saved and encrypted. For security it can't be shown again, only replaced.",
    );
    expect(screen.getByRole("button", { name: "Change credential" })).toBeInTheDocument();
    expect(view.container.innerHTML).not.toContain(SECRET);
  });

  it("lists data feeds in one table with human names and saves every schedule at once (P13.19)", async () => {
    const server = new FakeConnections();
    server.streams[1] = {
      ...stream("campaigns", "1d", NO_BACKFILL),
      restatement_days: 0,
      backfill_depth_days: 0,
    };
    renderPanel(server, "/connections/conn-ex");
    const table = await screen.findByRole("table", { name: "Data feeds" });
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(["Data", "Syncs", "Status", "Last sync", "Schedule"]);
    const insights = within(table).getByRole("row", { name: /Insights \(daily\)/ });
    // human words, never snake_case or a raw interval
    expect(table).not.toHaveTextContent("insights_daily");
    expect(insights).toHaveTextContent("Every 6 hours");
    expect(insights).toHaveTextContent("Sync failed");
    expect(within(table).getByRole("row", { name: /Campaigns/ })).toHaveTextContent("Daily");
    // one Save for all schedules, behind an expander; no per-feed Save
    expect(screen.queryByRole("button", { name: /Save schedule/ })).toBeNull();
    expect(screen.queryByRole("form", { name: "Feed schedules" })).toBeNull();

    fireEvent.click(within(insights).getByRole("switch", { name: "Sync Insights (daily)" }));
    await waitFor(() => {
      expect(
        within(insights).getByRole("switch", { name: "Sync Insights (daily)" }),
      ).toHaveAttribute("aria-checked", "false");
    });
    expect(server.requests).toContain("PATCH /api/connections/conn-ex/streams/insights_daily");
    expect(insights).toHaveTextContent("Off");

    fireEvent.click(screen.getByRole("button", { name: "Edit schedules" }));
    const form = screen.getByRole("form", { name: "Feed schedules" });
    expect(within(form).getByLabelText("History import of Insights (daily)")).toHaveAttribute(
      "value",
      "2",
    );
    expect(form).toHaveTextContent("History import: 2 of 4 parts done, 1 failed");
    expect(form).toHaveTextContent("Imports the last 1095 days on first sync");
    expect(form).toHaveTextContent("Reads the last 28 days again on every sync");
    // zero-day lines are hidden: campaigns imports no history and reads nothing again
    expect(form).not.toHaveTextContent(/\b0 days\b/);
    const schedule = within(form).getByLabelText("Schedule of Insights (daily)");
    expect(
      within(schedule)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual([
      "Follow Sync every (default)",
      "Every 6 hours",
      "Every 12 hours",
      "Daily",
      "Weekly",
    ]);
    fireEvent.change(schedule, { target: { value: "12h" } });
    fireEvent.change(within(form).getByLabelText("Schedule of Campaigns"), {
      target: { value: "7d" },
    });
    const before = server.requests.length;
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(screen.queryByRole("form", { name: "Feed schedules" })).toBeNull();
    });
    // only the writes are counted: on a loaded host the shell's own reads (actions, system) can land in
    // this window too (P11 review r2)
    expect(server.requests.slice(before).filter((r) => !r.startsWith("GET "))).toEqual([
      "PATCH /api/connections/conn-ex/streams/insights_daily",
      "PATCH /api/connections/conn-ex/streams/campaigns",
    ]);
    expect(insights).toHaveTextContent("Every 12 hours");

    // back to the default: the API gets null, not the interval
    fireEvent.click(screen.getByRole("button", { name: "Edit schedules" }));
    fireEvent.change(screen.getByLabelText("Schedule of Insights (daily)"), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => {
      expect(insights).toHaveTextContent("Every 6 hours");
    });
  });

  // P11.57: "Sync every" on the connection page, and each feed's effective interval with why
  it("saves Sync every within 1 to 24 hours and refuses outside it", async () => {
    const server = new FakeConnections();
    renderPanel(server, "/connections/conn-ex");
    const form = await screen.findByRole("form", { name: "Sync every" });
    const field = within(form).getByLabelText("Sync every (hours)");
    expect(field).toHaveValue(3);
    expect(field).toHaveAccessibleDescription(SYNC_EVERY_HINT);
    const save = within(form).getByRole("button", { name: "Save interval" });
    for (const bad of ["0", "25", "2.5", ""]) {
      fireEvent.change(field, { target: { value: bad } });
      fireEvent.click(save);
      expect(await within(form).findByRole("alert")).toHaveTextContent(SYNC_EVERY_RANGE_ERROR);
    }
    expect(server.syncEveryBodies).toEqual([]); // refused here, never sent
    for (const [hours, saved] of [
      ["1", "1h"],
      ["24", "1d"],
      ["6", "6h"],
    ] as const) {
      fireEvent.change(field, { target: { value: hours } });
      fireEvent.click(save);
      await waitFor(() => {
        expect(server.syncEvery).toBe(saved);
      });
      expect(within(form).queryByRole("alert")).toBeNull();
    }
    expect(server.syncEveryBodies).toEqual(["1h", "24h", "6h"]);
    await expectAccessible();
  });

  // P11.55: the history import can be paused and its depth limited, next to the "Importing history" line
  it("pauses the history import and saves its depth within the declared range", async () => {
    const server = new FakeConnections();
    server.sync = {
      ...server.sync,
      history: { done: 120, failed: 0, pending: 280, finished_last_hour: 0 },
    };
    renderPanel(server, "/connections/conn-ex");
    const section = await screen.findByRole("region", { name: "History import" });
    expect(section).toHaveTextContent("Importing history: 120 of 400 parts (30%)");
    fireEvent.click(within(section).getByRole("button", { name: "Pause history import" }));
    await waitFor(() => {
      expect(server.historyPaused).toBe(true);
    });
    expect(await within(section).findByText(HISTORY_PAUSED_TEXT)).toBeInTheDocument();
    const form = within(section).getByRole("form", { name: "History depth" });
    const field = within(form).getByLabelText("History depth (days)");
    expect(field).toHaveValue(1095);
    expect(field).toHaveAccessibleDescription(historyDepthHint(1095));
    const save = within(form).getByRole("button", { name: "Save depth" });
    for (const bad of ["0", "1096", "2.5", ""]) {
      fireEvent.change(field, { target: { value: bad } });
      fireEvent.click(save);
      expect(await within(section).findByRole("alert")).toHaveTextContent(
        historyDepthRangeError(1095),
      );
    }
    expect(server.historyBodies).toEqual([{ history_paused: true }]); // refused here, never sent
    fireEvent.change(field, { target: { value: "90" } });
    fireEvent.click(save);
    await waitFor(() => {
      expect(server.historyDepth).toBe(90);
    });
    expect(within(section).queryByRole("alert")).toBeNull();
    fireEvent.click(within(section).getByRole("button", { name: "Resume history import" }));
    await waitFor(() => {
      expect(server.historyPaused).toBe(false);
    });
    expect(server.historyBodies).toEqual([
      { history_paused: true },
      { history_depth_days: 90 },
      { history_paused: false },
    ]);
    await expectAccessible();
  });

  // P24.32 (OPS-03, OPS-23): a demo connection runs on sample data; no control suggests its sync changes
  it("a demo connection reads Sample data, never syncs, with sync, history and key controls off", async () => {
    const server = new FakeConnections();
    server.demo = true;
    server.streams = server.streams.map((st) => ({
      ...st,
      last_success_at: "2026-10-31T10:00:00Z",
    }));
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    for (const name of [
      "Pause history import",
      "Save depth",
      "Save interval",
      "Edit schedules",
      "Add credential",
      "Change credential",
    ]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    const switches = screen.getAllByRole("switch", { name: /^Sync / });
    expect(switches).toHaveLength(2);
    for (const s of switches) {
      expect(s).toBeDisabled();
      expect(s).toHaveAccessibleDescription(
        "Sample data never syncs, so these settings do nothing.",
      );
    }
    const statuses = document.querySelectorAll("[data-feed-status]");
    expect(statuses).toHaveLength(2);
    for (const cell of statuses) expect(cell).toHaveTextContent(/^Sample data, never syncs$/);
    const table = screen.getByRole("table", { name: "Data feeds" });
    for (const row of within(table).getAllByRole("row").slice(1)) {
      expect(within(row).getAllByRole("cell")[3]).toHaveTextContent(/^—$/);
    }
    const summary = screen.getByLabelText("Status summary");
    expect(summary).toHaveTextContent("Last successful syncSample data");
    expect(summary).toHaveTextContent("Next syncSample data, never syncs");
    expect(
      screen.getByText("Demo connections run on sample data; no key can be saved."),
    ).toBeInTheDocument();
    await expectAccessible();
  });

  // P24.82 (P13): a demo connection offers nothing to sync, test, find or assign, and asks for no key
  it("a demo connection has no Sync, Test, Find or Assign and reads Demo data, no key", async () => {
    const server = new FakeConnections();
    server.demo = true;
    server.detail = ((original) => () => ({ ...original(), bindings: [] }))(
      server.detail.bind(server),
    );
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    for (const name of ["Sync now", "Test", "Find apps and campaigns", "Assign"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(screen.queryByRole("group", { name: "Connection actions" })).toBeNull();
    expect(
      screen.getByText("Demo connection: sample data, nothing to sync, test or assign."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Save a credential to test it/)).toBeNull();
    expect(screen.queryByText("Save a credential first.")).toBeNull();
    expect(
      screen.getByText("Not assigned to a project. A demo connection takes no assignments."),
    ).toBeInTheDocument();
    const summary = screen.getByLabelText("Status summary");
    expect(summary).toHaveTextContent("KeyDemo data, no key");
    expect(summary).not.toHaveTextContent("Not saved yet");
    await expectAccessible();
  });

  it("a real connection without a credential keeps its disabled actions and the sentence (P24.82)", async () => {
    const server = new FakeConnections();
    server.detail = ((original) => () => ({ ...original(), bindings: [] }))(
      server.detail.bind(server),
    );
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(screen.getByRole("button", { name: "Sync now" })).toBeInTheDocument();
    for (const name of ["Test", "Find apps and campaigns", "Assign"]) {
      expect(screen.getByRole("button", { name })).toBeDisabled();
    }
    expect(
      screen.getByText("Save a credential to test it, find apps and campaigns, and assign them."),
    ).toBeInTheDocument();
    expect(screen.getByText("Save a credential first.")).toBeInTheDocument();
    expect(screen.getByLabelText("Status summary")).toHaveTextContent("KeyNot saved yet");
    expect(
      screen.queryByText("Demo connection: sample data, nothing to sync, test or assign."),
    ).toBeNull();
    await expectAccessible();
  });

  it("shows each feed's effective interval and why", async () => {
    const server = new FakeConnections();
    server.streams = [
      {
        ...stream("sales_daily", "1d", NO_BACKFILL),
        interval_reason: "publication",
        publication_time: "12:00",
        publication_tz: "UTC",
      },
      { ...stream("audiences", "12h", NO_BACKFILL), interval_reason: "freshness_floor" },
      {
        ...stream("events", "3h", NO_BACKFILL),
        min_every: "1h",
        interval_reason: "sync_every",
      },
      {
        ...stream("campaigns", "2d", NO_BACKFILL),
        min_every: "1d",
        overridden: true,
        interval_reason: "override",
      },
    ];
    renderPanel(server, "/connections/conn-ex");
    const table = await screen.findByRole("table", { name: "Data feeds" });
    const cell = (feed: RegExp) =>
      within(table).getByRole("row", { name: feed }).querySelector("[data-feed-interval]")
        ?.textContent;
    expect(cell(/Sales \(daily\)/)).toBe("Daily after 12:00 UTCThe source publishes it once a day");
    expect(cell(/Audiences/)).toBe("Every 12 hoursAt most every 12 hours for this feed");
    expect(cell(/Events/)).toBe("Every 3 hoursFollows Sync every");
    expect(cell(/Campaigns/)).toBe("Every 2 daysSet for this feed");
    // P24.57: the connection's interval is stated once, in the Sync every help line, never per row
    for (const c of table.querySelectorAll("[data-feed-interval]")) {
      expect(c.textContent).not.toContain("Sync every is");
    }
    await expectAccessible();
  });

  // P24.57 (INDIE-15, OPS-10): a feed MIA never schedules has no schedule beside "Not scheduled"
  it("shows no schedule for a feed that is not scheduled", async () => {
    const server = new FakeConnections();
    server.streams = [
      {
        ...stream("subscriptions", "1d", NO_BACKFILL),
        interval_reason: "freshness_floor",
        not_scheduled: "comes with the nightly customers scan",
      },
      { ...stream("customers", "1d", NO_BACKFILL), interval_reason: "freshness_floor" },
    ];
    renderPanel(server, "/connections/conn-ex");
    const table = await screen.findByRole("table", { name: "Data feeds" });
    const row = (feed: RegExp) => within(table).getByRole("row", { name: feed });
    expect(row(/Subscriptions/).querySelector("[data-feed-interval]")?.textContent).toBe("—");
    expect(row(/Subscriptions/).querySelector("[data-feed-status]")).toHaveTextContent(
      "Not scheduled: comes with the nightly customers scan",
    );
    expect(row(/Customers/).querySelector("[data-feed-interval]")?.textContent).toBe(
      "DailyAt most daily for this feed",
    );
  });

  it("names the publication time zone the way the browser shows it", () => {
    const winter = new Date("2026-01-15T12:00:00Z");
    expect(zoneText("America/Los_Angeles", winter)).toBe("PST");
    expect(zoneText("UTC", winter)).toBe("UTC");
    expect(zoneText("Not/AZone", winter)).toBe("Not/AZone");
    expect(
      intervalText(
        {
          effective_every: "1d",
          interval_reason: "publication",
          min_every: "1d",
          publication_time: "12:00",
          publication_tz: "America/Los_Angeles",
        },
        winter,
      ),
    ).toEqual({
      schedule: "Daily after 12:00 PST",
      reason: "The source publishes it once a day",
    });
  });

  it("shows sync errors at the top with what to do (P13.19)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.status = "auth_error";
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(screen.getAllByRole("heading", { level: 2 })[0]).toHaveTextContent("Sync errors");
    const errors = screen.getByRole("list", { name: "Sync errors" });
    expect(errors).toHaveTextContent(
      "Insights (daily) · History import · 2026-01-01 to 2026-01-30",
    );
    expect(errors).toHaveTextContent("401 token rejected");
    expect(screen.getByRole("link", { name: "Replace key" })).toHaveAttribute(
      "href",
      "#connection-credential",
    );
    // P15.06: the summary counts open errors only (requirement changed from "1 recent error")
    expect(screen.getByLabelText("Status summary")).toHaveTextContent("1 open error");
  });

  it("a failing connection says its cause, its last success and one fix action (P24.05)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.status = "auth_error";
    server.lastSyncAt = "2026-10-31T11:00:00Z";
    const [first] = server.errors;
    if (first === undefined) throw new Error("no fixture error");
    server.errors = [{ ...first, error_kind: "auth" }];
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const section = screen.getByRole("region", { name: "Sync errors" });
    const fix = within(section).getByRole("group", { name: "Fix it" });
    expect(fix).toHaveTextContent("The source rejected the saved key.");
    expect(fix).toHaveTextContent("Last successful sync 2026-10-31 11:00 UTC");
    const actions = within(fix).getAllByRole("link");
    expect(actions.map((a) => a.textContent)).toEqual(["Replace key"]);
    expect(actions[0]).toHaveAttribute("href", "#connection-credential");
  });

  // P24.31 (OPS-01, INDIE-07): the last successful sync and the last attempt are two different facts
  it("tells the last successful sync from the last attempt (P24.31)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    const failedAt = new Date(Date.now() - 30 * 60_000).toISOString();
    server.runs = [
      {
        stream: "insights_daily",
        kind: "pull",
        status: "failed",
        window_start: null,
        window_end: null,
        started_at: failedAt,
        finished_at: failedAt,
        error_kind: "transient_exhausted",
        error: "503 try later",
        rows: null,
      },
    ];
    const view = renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const summary = screen.getByLabelText("Status summary");
    const terms = within(summary)
      .getAllByRole("term")
      .map((t) => t.textContent);
    expect(terms).toContain("Last successful sync");
    expect(terms).toContain("Last attempt");
    expect(terms).not.toContain("Last sync");
    const attempt = within(summary).getByText("Last attempt").nextElementSibling;
    expect(attempt).toHaveTextContent("30 min ago · Failed");
    view.unmount();

    server.runs = [];
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const empty = screen.getByLabelText("Status summary");
    expect(within(empty).getByText("Last attempt").nextElementSibling).toHaveTextContent(
      "None yet",
    );
  });

  it("Fix it says since when the error is open and when data last arrived, both as times (P24.31)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.lastSyncAt = "2026-12-21T13:48:00Z";
    server.errors = [
      {
        stream: "insights_daily",
        kind: "pull",
        window_start: null,
        window_end: null,
        failed_at: "2026-12-21T13:50:00Z",
        error: "503 try later",
        error_kind: "transient_exhausted",
        resolved_at: null,
      },
      {
        stream: "insights_daily",
        kind: "gap_fill",
        window_start: "2026-12-20",
        window_end: "2026-12-20",
        failed_at: "2026-12-21T13:30:00Z",
        error: "500 report not ready",
        error_kind: "pull",
        resolved_at: null,
      },
    ];
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const fix = within(screen.getByRole("region", { name: "Sync errors" })).getByRole("group", {
      name: "Fix it",
    });
    const times = [...fix.querySelectorAll("time")].map((t) => t.getAttribute("dateTime"));
    // the oldest open error says since when it is broken; then the last success
    expect(times).toEqual(["2026-12-21T13:30:00Z", "2026-12-21T13:48:00Z"]);
    expect(fix).toHaveTextContent("Open since 2026-12-21 13:30 UTC");
    expect(fix).toHaveTextContent("Last successful sync 2026-12-21 13:48 UTC");
    // no UTC time outside a <time> element (no plain formatted date in the red box)
    const outside = fix.cloneNode(true) as HTMLElement;
    for (const t of outside.querySelectorAll("time")) t.remove();
    expect(outside.textContent).not.toMatch(/UTC/);
  });

  it("a synced feed with an open sync error says so, a resolved one does not (P24.31)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.streams = server.streams.map((st) =>
      st.name === "campaigns"
        ? { ...st, last_success_at: "2026-12-21T13:48:00Z", health: "ok" }
        : st,
    );
    const gap = {
      stream: "campaigns",
      kind: "gap_fill",
      window_start: "2026-12-20",
      window_end: "2026-12-20",
      failed_at: "2026-12-21T13:30:00Z",
      error: "500 report not ready",
      error_kind: "pull",
      resolved_at: null,
    };
    server.errors = [gap];
    const view = renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const row = () =>
      within(screen.getByRole("table", { name: "Data feeds" }))
        .getAllByRole("row")
        .find((r) => r.textContent.startsWith("Campaigns"));
    const status = () => row()?.querySelector("[data-feed-status]");
    expect(status()).toHaveTextContent(/^Synced · 1 open sync error \(Missing-day refill\)/);
    expect(status()).not.toHaveTextContent("Failed");
    view.unmount();

    server.errors = [{ ...gap, resolved_at: "2026-12-21T13:58:00Z" }];
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(status()?.textContent).toBe("Synced");
  });

  it("counts several open sync errors of one feed in words (P24.31)", () => {
    const synced: StreamInfo = {
      ...stream("campaigns", "1d", { total: 0, done: 0, failed: 0, pending: 0 }),
      last_success_at: "2026-12-21T13:48:00Z",
    };
    const open = (kind: string) => ({ kind, resolved_at: null });
    expect(feedStatus(synced, undefined, undefined, [open("gap_fill")])).toBe(
      "Synced · 1 open sync error (Missing-day refill)",
    );
    expect(feedStatus(synced, undefined, undefined, [open("gap_fill"), open("pull")])).toBe(
      "Synced · 2 open sync errors",
    );
    expect(
      feedStatus(synced, undefined, undefined, [
        { kind: "pull", resolved_at: "2026-12-21T14:00:00Z" },
      ]),
    ).toBe("Synced");
    expect(feedStatus({ ...synced, enabled: false }, undefined, undefined, [open("pull")])).toBe(
      "Off",
    );
  });

  it("puts open sync errors right under the status, before the history import (P24.31)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.status = "active";
    const reason = "x".repeat(160);
    server.streams = server.streams.map((st) =>
      st.name === "campaigns" ? { ...st, not_scheduled: reason } : st,
    );
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const errors = screen.getByRole("region", { name: "Sync errors" });
    const history = screen.getByRole("region", { name: "History import" });
    expect(errors.compareDocumentPosition(history) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByLabelText("Status summary").compareDocumentPosition(errors)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(within(errors).getByRole("link", { name: "Server logs (errors)" })).toHaveAttribute(
      "href",
      "/settings/logs?level=ERROR",
    );
    const cell = within(screen.getByRole("table", { name: "Data feeds" }))
      .getAllByRole("cell")
      .find((c) => c.textContent.includes(reason));
    expect(cell).toHaveClass("whitespace-normal");
    expect(cell).toHaveClass("break-words");
  });

  it("names one fix per error kind, never a bare retry for a key problem", () => {
    expect(fixAction("auth", "active")).toMatchObject({
      label: "Replace key",
      href: "#connection-credential",
    });
    expect(fixAction(null, "auth_error")).toMatchObject({ label: "Replace key" });
    expect(fixAction("permission", "active")).toMatchObject({ href: "#connection-credential" });
    expect(fixAction("config_unbound", "active")).toMatchObject({
      href: "#connection-assignments",
    });
    expect(fixAction("unknown_stream", "active")).toMatchObject({ href: "#connection-streams" });
    expect(fixAction("request_rejected", "active")).toMatchObject({ href: "#connection-streams" });
    expect(fixAction("egress", "active")).toMatchObject({ href: "/settings/system#outbound" });
    expect(fixAction("transient_exhausted", "active")).toMatchObject({ kind: "sync" });
    expect(fixAction(null, "active")).toMatchObject({ kind: "sync" });
    expect(fixAction("something_new", "active")).toMatchObject({ kind: "sync" });
  });

  it("lists the last runs with time, feed, kind, result and error kind; none says so (P24.05)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(screen.getByRole("region", { name: "Recent runs" })).toHaveTextContent("No runs yet");
  });

  it("shows each recent run as a row, the failed one with its error kind and source text", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.runs = [
      {
        stream: "insights_daily",
        kind: "pull",
        status: "failed",
        window_start: null,
        window_end: null,
        started_at: "2026-12-21T09:58:00Z",
        finished_at: "2026-12-21T09:58:01Z",
        error_kind: "auth",
        error: "HTTP 401 \u00b7 \u201cInvalid API key.\u201d \u041e\u0448\u0438\u0431\u043a\u0430",
        rows: null,
      },
      {
        stream: "campaigns",
        kind: "backfill",
        status: "done",
        window_start: "2026-01-01",
        window_end: "2026-01-30",
        started_at: "2026-12-21T07:58:00Z",
        finished_at: "2026-12-21T07:58:42Z",
        error_kind: null,
        error: null,
        rows: 3,
      },
    ];
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const table = within(screen.getByRole("region", { name: "Recent runs" })).getByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("2026-12-21 09:58 UTC");
    expect(rows[0]).toHaveTextContent("Insights (daily)");
    expect(rows[0]).toHaveTextContent("Scheduled sync");
    expect(rows[0]).toHaveTextContent("Failed");
    expect(rows[0]).toHaveTextContent("Key rejected");
    expect(rows[0]).toHaveTextContent("\u041e\u0448\u0438\u0431\u043a\u0430");
    expect(rows[1]).toHaveTextContent("History import");
    expect(rows[1]).toHaveTextContent("Done");
    expect(rows[1]).toHaveTextContent("2026-01-01 to 2026-01-30");
    // P24.18: the rows the run's pull recorded, "—" when unknown (a run older than the count)
    const headers = within(table)
      .getAllByRole("columnheader")
      .map((h) => h.textContent);
    const rowsAt = headers.indexOf("Rows");
    expect(rowsAt).toBeGreaterThan(-1);
    const rowsCells = rows.map((row) => within(row).getAllByRole("cell")[rowsAt]);
    expect(rowsCells[0]).toHaveTextContent(/^—$/);
    expect(rowsCells[1]).toHaveTextContent(/^3$/);
  });

  it("says '1 open sync error' in the header, links to the section and keeps the failed run (P24.56)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.status = "active";
    server.errors = [
      {
        stream: "insights_daily",
        kind: "gap_fill",
        window_start: "2026-06-09",
        window_end: "2026-06-09",
        failed_at: "2026-12-09T13:30:00Z",
        error: "500 report not ready",
        error_kind: "pull",
        resolved_at: null,
      },
    ];
    server.runs = [
      {
        stream: "campaigns",
        kind: "pull",
        status: "done",
        window_start: null,
        window_end: null,
        started_at: "2026-12-09T13:48:00Z",
        finished_at: "2026-12-09T13:48:10Z",
        error_kind: null,
        error: null,
        rows: 2,
      },
      {
        stream: "insights_daily",
        kind: "gap_fill",
        status: "failed",
        window_start: "2026-06-09",
        window_end: "2026-06-09",
        started_at: "2026-12-09T13:29:00Z",
        finished_at: "2026-12-09T13:30:00Z",
        error_kind: "pull",
        error: "500 report not ready",
        rows: null,
      },
    ];
    const view = renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const chip = screen.getByRole("link", { name: "1 open sync error" });
    expect(chip).toHaveAttribute("href", "#sync-errors");
    expect(document.getElementById("sync-errors")).toHaveTextContent("500 report not ready");
    const summary = within(screen.getByLabelText("Status summary"));
    expect(summary.getByText("1 open error")).toHaveClass("text-destructive");
    const table = within(screen.getByRole("region", { name: "Recent runs" })).getByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.some((row) => row.textContent.includes("Failed"))).toBe(true);
    await expectAccessible();
    view.unmount();

    // two open errors: the plural; none open: no chip
    server.errors = [
      ...server.errors,
      ...server.errors.map((e) => ({
        ...e,
        stream: "campaigns",
        failed_at: "2026-12-09T13:00:00Z",
      })),
    ];
    const two = renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(screen.getByRole("link", { name: "2 open sync errors" })).toBeInTheDocument();
    two.unmount();
    server.errors = server.errors.map((e) => ({ ...e, resolved_at: "2026-12-09T14:00:00Z" }));
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(screen.queryByRole("link", { name: /open sync error/ })).toBeNull();
    expect(screen.getByText("No open sync errors")).not.toHaveClass("text-destructive");
  });

  it("lists open sync errors first and folds resolved ones with a badge and time (P15)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.status = "active";
    server.errors = [
      {
        stream: "insights_daily",
        kind: "gap_fill",
        window_start: "2026-06-09",
        window_end: "2026-06-09",
        failed_at: "2026-12-09T00:30:00Z",
        error: "500 report not ready",
        error_kind: "pull",
        resolved_at: null,
      },
      {
        stream: "campaigns",
        kind: "pull",
        window_start: null,
        window_end: null,
        failed_at: "2026-12-09T00:24:00Z",
        error: "401 token rejected",
        error_kind: "auth",
        resolved_at: "2026-12-09T01:24:00Z",
      },
      {
        stream: "insights_daily",
        kind: "pull",
        window_start: null,
        window_end: null,
        failed_at: "2026-12-08T22:00:00Z",
        error: "503 try later",
        error_kind: "pull",
        resolved_at: "2026-12-08T23:00:00Z",
      },
    ];
    const view = renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const open = screen.getByRole("list", { name: "Sync errors" });
    expect(within(open).getAllByRole("listitem")).toHaveLength(1);
    expect(open).toHaveTextContent("500 report not ready");
    expect(open).not.toHaveTextContent("401 token rejected");
    expect(screen.queryByRole("link", { name: "Replace key" })).toBeNull();
    expect(screen.getByLabelText("Status summary")).toHaveTextContent("1 open error");
    const trigger = screen.getByRole("button", { name: "Resolved sync errors (2)" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("list", { name: "Resolved sync errors" })).toBeNull();
    fireEvent.click(trigger);
    const resolved = await screen.findByRole("list", { name: "Resolved sync errors" });
    const rows = within(resolved).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    for (const row of rows) {
      expect(row).toHaveTextContent("Resolved");
      expect(row.querySelectorAll("time")).toHaveLength(2);
    }
    expect(rows[0]).toHaveTextContent("401 token rejected");
    await expectAccessible();
    view.unmount();

    // only resolved errors: no red section, the summary says nothing is open
    server.errors = server.errors.slice(1);
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(screen.queryByRole("list", { name: "Sync errors" })).toBeNull();
    expect(screen.queryByRole("heading", { level: 2, name: "Sync errors" })).toBeNull();
    expect(screen.getByLabelText("Status summary")).toHaveTextContent("No open sync errors");
    expect(screen.getByRole("button", { name: "Resolved sync errors (2)" })).toBeInTheDocument();
    await expectAccessible();
  });

  it("summarizes the key, last and next sync and says when there is no sync error", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.expiresAt = null;
    server.errors = [];
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const summary = screen.getByLabelText("Status summary");
    expect(summary).toHaveTextContent("KeyNever expires");
    expect(summary).toHaveTextContent("No sync errors");
    // P24.31: the term is "Last successful sync" now, next to "Last attempt" (requirement changed)
    expect(summary).toHaveTextContent("Last successful sync");
    expect(summary).toHaveTextContent("Next sync");
    expect(screen.queryByRole("list", { name: "Sync errors" })).toBeNull();
    expect(screen.queryByText("No failed pull.")).toBeNull();
  });

  it("takes Last sync from the data feed rows, so the card and the rows agree (P13.31)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.lastSyncAt = null;
    const now = Date.now();
    const newest = new Date(now - 5 * 60_000).toISOString();
    server.streams = server.streams.map((st, index) => ({
      ...st,
      last_success_at: index === 0 ? newest : new Date(now - 3 * 3_600_000).toISOString(),
    }));
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const summary = screen.getByLabelText("Status summary");
    expect(summary).toHaveTextContent("Last successful sync5 min ago");
    expect(summary).not.toHaveTextContent("Never");
  });

  it("names accounts in the Assignments table with plain columns (P13.31, R-27, V-05)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    const base = server.detail.bind(server);
    server.detail = () => {
      const detail = base();
      return {
        ...detail,
        connection: { ...detail.connection, source: "google_ads" },
        bindings: detail.bindings.map((b) =>
          b.selector_value === "act_1"
            ? { ...b, selector_value: "1234567890", name: "Snap Notes Ads" }
            : b,
        ),
      };
    };
    renderPanel(server, "/connections/conn-ex");
    const table = await screen.findByRole("table", {
      name: "Accounts and apps of this connection and their projects",
    });
    expect(
      within(table)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(["Project", "Account or app", "Added by"]);
    const rows = within(table)
      .getAllByRole("row")
      .slice(1)
      .map((r) => [...r.querySelectorAll("td")].map((td) => td.textContent));
    expect(rows).toEqual([
      ["Snap Notes", "Snap Notes Ads (123-456-7890)", "You"],
      ["Run Club", "Ad account act_2", "MIA"],
    ]);
    expect(table).not.toHaveTextContent(/Part|By you/);
  });

  it("disconnects after a confirm that names the source and its projects; data stays (P13.19)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.writeCredential = { token: "w" };
    renderPanel(server, "/connections/conn-ex");
    const zone = (await screen.findByRole("heading", { level: 2, name: "Danger zone" })).closest(
      "section",
    );
    if (zone === null) throw new Error("no danger zone");
    expect(zone).toHaveTextContent("Data already synced stays.");
    fireEvent.click(within(zone).getByRole("button", { name: "Disconnect" }));
    const confirm = await screen.findByRole("alertdialog", {
      name: "Disconnect Example Ads (Studio)?",
    });
    expect(confirm).toHaveTextContent(
      "MIA stops syncing Example Ads (Studio) and deletes its saved key and its write key. Data already synced stays in Run Club and Snap Notes.",
    );
    // Cancel changes nothing
    fireEvent.click(within(confirm).getByRole("button", { name: "Cancel" }));
    expect(server.requests).not.toContain("DELETE /api/connections/conn-ex");

    fireEvent.click(within(zone).getByRole("button", { name: "Disconnect" }));
    const again = await screen.findByRole("alertdialog");
    fireEvent.click(within(again).getByRole("button", { name: "Disconnect" }));
    await waitFor(() => {
      expect(document.querySelector("header [data-health]")).toHaveTextContent("Disconnected");
    });
    expect(server.requests).toContain("DELETE /api/connections/conn-ex");
    expect(zone).toHaveTextContent("Save a new key above to connect it again.");
    expect(within(zone).queryByRole("button", { name: "Disconnect" })).toBeNull();
    expect(screen.getByLabelText("Status summary")).toHaveTextContent(
      "Deleted when you disconnected",
    );
    expect(screen.getByRole("button", { name: "Add credential" })).toBeInTheDocument();
  });

  it("names data feeds and schedules in words", () => {
    expect(feedName("customer_attributes")).toBe("Customer attributes");
    expect(feedName("skan_postbacks")).toBe("SKAdNetwork postbacks");
    expect(feedName("ios_installs")).toBe("iOS installs");
    // P13.28 (R-26): no half-internal names; the period is a bracket
    expect(feedName("asset_perf_daily")).toBe("Asset performance (daily)");
    expect(feedName("skan_daily")).toBe("SKAdNetwork postbacks (daily)");
    expect(feedName("campaign_country_daily")).toBe("Campaign country (daily)");
    expect(feedName("adgroup_country_daily")).toBe("Ad group country (daily)");
    expect(feedName("finance_monthly")).toBe("Finance (monthly)");
    expect(feedName("ga4_events")).toBe("GA4 events");
    expect(feedName("daily_rates")).toBe("Daily rates");
    expect(scheduleText("1h")).toBe("Hourly");
    expect(scheduleText("6h")).toBe("Every 6 hours");
    expect(scheduleText("24h")).toBe("Daily");
    expect(scheduleText("1d")).toBe("Daily");
    expect(scheduleText("30m")).toBe("Every 30 minutes");
    expect(scheduleText("3d")).toBe("Every 3 days");
    // never more often than the connector declares; a saved override stays selectable
    expect(scheduleOptions({ every: "2d", min_every: "12h" })).toEqual(["12h", "1d", "2d", "7d"]);
  });

  // P13.22 (V-33): a passed "Test and save" says what the key reads, inline, not only in a toast
  it("says what a working key reads, from the turned-on feeds", () => {
    const feed = (name: string, enabled = true) => ({ name, enabled });
    expect(
      keyWorksText([feed("customers"), feed("subscriptions"), feed("products"), feed("x", false)]),
    ).toBe("Key works · reads customers, subscriptions and products");
    expect(keyWorksText([feed("skan_postbacks")])).toBe("Key works · reads SKAdNetwork postbacks");
    expect(keyWorksText([feed("customer_attributes"), feed("ios_installs")])).toBe(
      "Key works · reads customer attributes and iOS installs",
    );
    expect(keyWorksText([])).toBe("Key works");
  });

  it("shows token expiry in the past as expired", () => {
    expect(expiryText(null)).toBe("Never expires");
    expect(expiryText("2026-01-01T00:00:00Z", new Date("2026-10-31T00:00:00Z"))).toBe(
      "Expired on 2026-01-01 00:00 UTC",
    );
  });
});

describe("sign in with the user's own OAuth client (P4.08)", () => {
  it("starts the sign-in with the panel's callback and opens the consent page", async () => {
    const server = new FakeConnections();
    server.userOAuth = true;
    server.credential = { client_id: "x" };
    const assign = vi.fn();
    vi.stubGlobal("location", { origin: "http://127.0.0.1:8484", assign });
    try {
      renderPanel(server, "/connections/conn-ex");
      fireEvent.click(await screen.findByRole("button", { name: "Sign in with Google" }));
      await waitFor(() => {
        expect(assign).toHaveBeenCalledWith(
          "https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=http://127.0.0.1:8484/oauth/callback",
        );
      });
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("a saved client without its sign-in reads Needs sign-in, with the sign-in on top (P13.25, R-02)", async () => {
    const server = new FakeConnections();
    server.userOAuth = true;
    server.credential = { client_id: "x" };
    server.needsSignIn = true;
    server.status = "untested";
    server.expiresAt = null;
    server.lastSyncAt = null;
    server.sync = {
      activity: "idle",
      has_data: false,
      feeds_total: 2,
      feeds_done: 0,
      feeds_failed: 0,
      feeds_retrying: 0,
      feeds_attention: 0,
      awaiting_publish: false,
      next_run_at: null,
      covered_through: null,
      can_sync_now: false,
    };
    server.streams = server.streams.map((st) => ({ ...st, backfill: NO_BACKFILL }));
    const assign = vi.fn();
    vi.stubGlobal("location", { origin: "http://127.0.0.1:8484", assign });
    try {
      renderPanel(server, "/connections/conn-ex");
      const banner = await screen.findByRole("region", { name: "Finish connecting" });
      expect(banner).toHaveTextContent(
        "Finish connecting Example Ads (Studio). Sign in with a Google account that can read this account. MIA syncs nothing until you do.",
      );
      // one sign-in on the page: the banner's, never a second one under Credential
      expect(screen.getAllByRole("button", { name: "Sign in with Google" })).toHaveLength(1);
      const header = screen
        .getByRole("heading", { level: 1, name: "Example Ads (Studio)" })
        .closest("header");
      expect(header?.querySelector("[data-health]")).toHaveTextContent("Needs sign-in");
      expect(header).not.toHaveTextContent(/Connected|Not tested/);
      expect(header?.querySelector("[data-sync-line]")).toHaveTextContent(
        "Syncs after Google sign-in",
      );
      // Assign is not the primary before the sign-in
      expect(screen.getByRole("button", { name: "Assign" })).toHaveAttribute(
        "data-variant",
        "outline",
      );
      const summary = document.querySelector('dl[aria-label="Status summary"]');
      expect(summary).toHaveTextContent("Next syncWaits for Google sign-in");
      // P13.31: the card asks for the sign-in instead of "Key: Never expires", and has no Sync errors
      expect(summary).toHaveTextContent("Sign-inNeeded");
      expect(summary).not.toHaveTextContent(/Never expires|Sync errors/);
      // Test is off with its reason until the sign-in
      const test = screen.getByRole("button", { name: "Test" });
      expect(test).toBeDisabled();
      expect(test).toHaveAccessibleDescription(
        "Sign in with Google first: Test checks the signed-in account.",
      );
      expect(screen.queryByText("Not scheduled")).toBeNull();
      const rows = document.querySelectorAll("[data-feed-status]");
      expect([...rows].map((r) => r.textContent)).toEqual([
        "Waits for Google sign-in",
        "Waits for Google sign-in",
      ]);
      fireEvent.click(within(banner).getByRole("button", { name: "Sign in with Google" }));
      await waitFor(() => {
        expect(assign).toHaveBeenCalled();
      });
      expect(server.startBodies).toEqual([
        { redirect_uri: "http://127.0.0.1:8484/oauth/callback", purpose: "read" },
      ]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("hands the code back on the callback page and opens the connection", async () => {
    const server = new FakeConnections();
    renderPanel(server, "/oauth/callback?state=st-1&code=good");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(server.completed).toEqual({ state: "st-1", code: "good" });
  });

  it("takes TikTok's auth_code as the sign-in code (P6.04)", async () => {
    const server = new FakeConnections();
    renderPanel(server, "/oauth/callback?auth_code=good&code=&state=st-1");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(server.completed).toEqual({ state: "st-1", code: "good" });
  });

  it("shows why a sign-in failed and links back to the connection", async () => {
    renderPanel(new FakeConnections(), "/oauth/callback?state=st-1&code=bad");
    expect(await screen.findByRole("alert")).toHaveTextContent("Google refused the sign-in code.");
    expect(screen.getByRole("link", { name: "Back to the connection" })).toBeInTheDocument();
  });

  it("says when the sign-in was cancelled", async () => {
    const server = new FakeConnections();
    renderPanel(server, "/oauth/callback?error=access_denied&state=st-1");
    expect(await screen.findByRole("alert")).toHaveTextContent("The sign-in was cancelled.");
    expect(server.completed).toBeNull();
  });
});

describe("enable writes (P9.05, D-13)", () => {
  it("asks for a separate write credential only on Enable writes and never shows it", async () => {
    const server = new FakeConnections();
    server.credential = { token: "read" };
    const view = renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 2, name: "Ad changes (optional)" });
    expect(screen.getByText(/^MIA only reads this account\./)).toBeInTheDocument();
    expect(screen.queryByLabelText("Write: API token")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Enable writes" }));
    const field = screen.getByLabelText("Write: API token");
    expect(field).toHaveAttribute("type", "password");
    fireEvent.change(field, { target: { value: "rejected" } });
    fireEvent.click(screen.getByRole("button", { name: "Test and enable writes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the token was rejected");
    expect(server.writeCredential).toBeNull();

    fireEvent.change(field, { target: { value: SECRET } });
    fireEvent.click(screen.getByRole("button", { name: "Test and enable writes" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Writes are enabled");
    expect(server.writeCredential).toEqual({ token: SECRET });
    expect(server.credential).toEqual({ token: "read" });
    expect(view.container.innerHTML).not.toContain(SECRET);

    // C-04: deleting the write credential asks first and names the consequence
    fireEvent.click(screen.getByRole("button", { name: "Disable writes" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Disable writes?" });
    expect(confirm).toHaveTextContent("enter a write key again");
    fireEvent.click(within(confirm).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(server.writeCredential).toEqual({ token: SECRET });
    fireEvent.click(screen.getByRole("button", { name: "Disable writes" }));
    fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", {
        name: "Disable writes",
      }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent("Writes are disabled");
    expect(server.writeCredential).toBeNull();
    expect(server.requests).toContain("DELETE /api/connections/conn-ex/writes");
  });

  it("offers the ad-changes sign-in as an outline button only after the read sign-in (P13.26, R-09)", async () => {
    const server = new FakeConnections();
    server.userOAuth = true;
    server.credential = { client_id: "x" };
    server.needsSignIn = true;
    const assign = vi.fn();
    vi.stubGlobal("location", { origin: "http://127.0.0.1:8484", assign });
    try {
      const view = renderPanel(server, "/connections/conn-ex");
      const section = (
        await screen.findByRole("heading", { level: 2, name: "Ad changes (optional)" })
      ).closest("section");
      if (section === null) throw new Error("no section");
      expect(section).toHaveTextContent(
        "MIA only reads this account. To let your agent suggest changes for you to approve, connect a second Google sign-in with edit access. It's stored separately and never shown.",
      );
      // before the read sign-in: no button, a reason
      expect(within(section).queryByRole("button")).toBeNull();
      expect(section).toHaveTextContent("Finish the read sign-in first.");
      // the master switch is off: the section says so and links to Guardrails
      expect(
        await within(section).findByText(/so nothing can be changed until you turn them on there/),
      ).toBeInTheDocument();
      expect(within(section).getByRole("link", { name: "Guardrails" })).toHaveAttribute(
        "href",
        "/actions/guardrails",
      );
      expect(view.container.textContent).not.toMatch(/sealed/);
      view.unmount();

      server.needsSignIn = false;
      server.masterSwitch = true;
      renderPanel(server, "/connections/conn-ex");
      const button = await screen.findByRole("button", {
        name: "Sign in with Google for ad changes",
      });
      expect(button.className).toMatch(/border/); // the outline variant, never the filled primary
      expect(button.className).not.toMatch(/bg-primary/);
      await waitFor(() => {
        expect(document.querySelector("[data-master-switch-note]")).toBeNull();
      });
      fireEvent.click(button);
      await waitFor(() => {
        expect(assign).toHaveBeenCalled();
      });
      expect(server.startBodies).toEqual([
        { redirect_uri: "http://127.0.0.1:8484/oauth/callback", purpose: "write" },
      ]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("has no Writes section for a source without write actions", async () => {
    const server = new FakeConnections();
    server.writesAvailable = false;
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(screen.queryByRole("heading", { level: 2, name: "Ad changes (optional)" })).toBeNull();
  });
});

describe("warehouse publish state (P11.50)", () => {
  it("shows the publish banner with its time and reason on Connections, axe clean", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.expiresAt = null;
    server.warehouse = PUBLISH_FAILING;
    server.sync = { ...server.sync, has_data: false, awaiting_publish: true };
    renderPanel(server, "/connections");
    const banner = await screen.findByTestId("publish-banner");
    expect(banner).toHaveTextContent("New data has not been published since");
    expect(banner).toHaveTextContent("too many open files");
    expect(banner).toHaveTextContent("Agents see data as of");
    expect(
      within(banner)
        .getAllByText((_, el) => el?.tagName === "TIME")
        .map((t) => t.getAttribute("datetime")),
    ).toEqual(["2026-11-26T00:40:31Z", "2026-11-26T00:22:45Z"]);
    expect(await screen.findByText("Synced, not yet published")).toBeInTheDocument();
    expect(screen.queryByText("Data available")).toBeNull();
    await expectAccessible();
  });

  it("shows no banner while publishing works", async () => {
    renderPanel(new FakeConnections(), "/connections");
    await screen.findByRole("table", { name: "Saved connections" });
    expect(screen.queryByTestId("publish-banner")).toBeNull();
  });
});

describe("connections accessibility (P2.10)", () => {
  it("has no critical or serious axe findings on the list and a connection page", async () => {
    const view = renderPanel(new FakeConnections(), "/connections");
    await screen.findByRole("table", { name: "Saved connections" });
    await expectAccessible();
    view.unmount();

    renderPanel(new FakeConnections(), "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    await expectAccessible();
  });
});

describe("connection detail header and sections (P13.10)", () => {
  it("shows mark, kind, status and the sections in order", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.expiresAt = null;
    renderPanel(server, "/connections/conn-ex");
    const heading = await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const header = heading.closest("header");
    if (header === null) throw new Error("no header");
    expect(header).toHaveTextContent("Shared");
    expect(header.querySelector("[data-health]")).toHaveTextContent("Data available");
    expect(header.querySelector("[data-sync-line]")).toHaveTextContent(/^Data through /);
    const actions = within(header).getByRole("group", { name: "Connection actions" });
    expect(
      within(actions)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["Sync now", "Test", "Find apps and campaigns", "Assign"]);
    // P13.19: sync errors first, then the feeds; Credential, Writes and the danger zone below
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "Sync errors",
      "Data feeds",
      "Recent runs",
      "Assignments",
      "Credential",
      "Ad changes (optional)",
      "Danger zone",
    ]);
  });

  it("tests the connection from the header", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.expiresAt = null;
    server.status = "untested";
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(document.querySelector("header [data-health]")).toHaveTextContent("Key not tested");
    fireEvent.click(screen.getByRole("button", { name: "Test" }));
    expect(await screen.findByText(/Connection works\. Read 2 ad accounts\./)).toBeInTheDocument();
    expect(server.requests).toContain("POST /api/connections/conn-ex/test");
    await waitFor(() => {
      expect(document.querySelector("header [data-health]")).toHaveTextContent("Data available");
    });
  });

  it("discovers parts and assigns a free one from its row", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    fireEvent.click(screen.getByRole("button", { name: "Find apps and campaigns" }));
    const found = await screen.findByRole("table", { name: "Found with this credential" });
    expect(within(found).getByRole("row", { name: /Studio main/ })).toHaveTextContent("Snap Notes");
    // P13.31 (V-05): plain columns, the account named with its ID, never "Part"
    expect(
      within(found)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(["Account or app", "Project"]);
    fireEvent.click(within(found).getByRole("button", { name: "Assign Studio spare (act_9)" }));

    const dialog = await screen.findByRole("dialog", { name: "Assign to a project" });
    expect(within(dialog).getByLabelText("What to assign")).toHaveValue("ad_account/act_9");
    fireEvent.change(within(dialog).getByLabelText("Project"), { target: { value: "p-run" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Assign" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(server.bindingBodies).toEqual([
      {
        project: "p-run",
        body: { connection_id: "conn-ex", selector_type: "ad_account", selector_value: "act_9" },
      },
    ]);
    expect(within(found).getByRole("row", { name: /Studio spare/ })).toHaveTextContent("Run Club");
    // the Assignments table follows the refreshed connection
    const assigned = await screen.findByRole("table", {
      name: "Accounts and apps of this connection and their projects",
    });
    await within(assigned).findByText("Ad account act_9");
    expect(
      within(assigned)
        .getAllByRole("columnheader")
        .map((h) => h.textContent),
    ).toEqual(["Project", "Account or app", "Added by"]);
  });

  it("opens Assign from the header, discovering first, and offers only free parts", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    const dialog = await screen.findByRole("dialog", { name: "Assign to a project" });
    const part = await within(dialog).findByLabelText("What to assign");
    expect(server.requests).toContain("POST /api/connections/conn-ex/discover");
    expect(
      within(part)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Studio spare (act_9)"]);
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(server.bindingBodies).toEqual([]);
  });

  it("disables Test, Find apps and campaigns and Assign until a credential is saved and says why", async () => {
    renderPanel(new FakeConnections(), "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    for (const name of ["Test", "Find apps and campaigns", "Assign"]) {
      expect(screen.getByRole("button", { name })).toBeDisabled();
    }
    expect(
      screen.getByText(/Save a credential to test it, find apps and campaigns, and assign them\./),
    ).toBeInTheDocument();
    // R-12: "Discover" is gone from every connection page
    expect(screen.queryByRole("button", { name: "Discover" })).toBeNull();
  });

  it("gives a project-only connection no Assign: it belongs to its project (P13.20)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.detail = ((original) => () => {
      const d = original();
      return {
        ...d,
        connection: { ...d.connection, level: "project", owner_project_id: "p-snap" },
        bindings: [],
      };
    })(server.detail.bind(server));
    renderPanel(server, "/connections/conn-ex");
    const heading = await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const actions = within(heading.closest("header") ?? document.body).getByRole("group", {
      name: "Connection actions",
    });
    expect(within(actions).queryByRole("button", { name: "Assign" })).toBeNull();
    const owner = await screen.findByText(/Everything this key reads goes to that project/);
    expect(within(owner).getByRole("link", { name: "Snap Notes" })).toHaveAttribute(
      "href",
      "/projects/p-snap/sources",
    );
    expect(screen.queryByText("Not assigned to a project yet")).toBeNull();
    expect(screen.queryByRole("button", { name: "Assign to a project" })).toBeNull();
  });

  it("never says nothing to assign while a project-only key waits for a binding (P24.30)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.detail = ((original) => () => {
      const d = original();
      return {
        ...d,
        connection: {
          ...d.connection,
          level: "project",
          owner_project_id: "p-snap",
          sync: { ...d.connection.sync, waiting_for: "binding", waiting_part: "project" },
        },
        bindings: [],
      };
    })(server.detail.bind(server));
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    const assignments = (
      await screen.findByRole("heading", { level: 2, name: "Assignments" })
    ).closest("section") as HTMLElement;
    await within(assignments).findByText(/Nothing syncs yet/);
    expect(assignments).toHaveTextContent(
      "Nothing syncs yet: the example_ads project this key reads isn't marked for Snap Notes yet.",
    );
    expect(screen.queryByText(/so there is nothing to assign/)).toBeNull();
    fireEvent.click(within(assignments).getByRole("button", { name: "Find and add" }));
    const found = await screen.findByRole("table", { name: "Found with this credential" });
    expect(server.requests).toContain("POST /api/connections/conn-ex/discover");
    fireEvent.click(
      within(found).getByRole("button", { name: "Add Studio spare (act_9) to Snap Notes" }),
    );
    await waitFor(() => {
      expect(server.bindingBodies).toEqual([
        {
          project: "p-snap",
          body: { connection_id: "conn-ex", selector_type: "ad_account", selector_value: "act_9" },
        },
      ]);
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps the owner text for a project-only connection that waits for nothing", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.detail = ((original) => () => {
      const d = original();
      return {
        ...d,
        connection: { ...d.connection, level: "project", owner_project_id: "p-snap" },
        bindings: [],
      };
    })(server.detail.bind(server));
    renderPanel(server, "/connections/conn-ex");
    await screen.findByText(/so there is nothing to assign/);
    expect(screen.queryByText(/Nothing syncs yet/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Find and add" })).toBeNull();
  });

  it("gives an unassigned connection an empty state with Assign to a project", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.detail = ((original) => () => ({ ...original(), bindings: [] }))(
      server.detail.bind(server),
    );
    renderPanel(server, "/connections/conn-ex");
    await screen.findByText("Not assigned to a project yet");
    fireEvent.click(screen.getByRole("button", { name: "Assign to a project" }));
    expect(await screen.findByRole("dialog", { name: "Assign to a project" })).toBeInTheDocument();
  });
});

const IDLE: SyncInfo = {
  activity: "idle",
  has_data: false,
  feeds_total: 2,
  feeds_done: 0,
  feeds_failed: 0,
  feeds_retrying: 0,
  feeds_attention: 0,
  awaiting_publish: false,
  next_run_at: null,
  covered_through: null,
  can_sync_now: true,
};

// P11.28: the parts discovery finds are searched and paged on the connection page, and the Assign
// dialog's picker is searchable.
describe("searching and paging discovered parts (P11.28)", () => {
  function manyParts(count: number): DiscoveredPartInfo[] {
    return Array.from({ length: count }, (_, i) => {
      const n = String(i + 1).padStart(2, "0");
      return {
        label: i === 4 ? "Run Club Promo" : `Studio app ${n}`,
        selector_type: "ad_account",
        selector_value: `act_${n}`,
        project_id: null,
        project_name: null,
      };
    });
  }

  async function openFound(server: FakeConnections) {
    server.credential = { token: "x" };
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    fireEvent.click(screen.getByRole("button", { name: "Find apps and campaigns" }));
    await screen.findByRole("table", { name: "Found with this credential" });
  }

  function foundRows(): string[] {
    const table = screen.getByRole("table", { name: "Found with this credential" });
    return within(table)
      .getAllByRole("row")
      .slice(1)
      .map((r) => r.querySelector("td")?.textContent ?? "");
  }

  function pager() {
    return screen.getByRole("navigation", { name: "Pages of what this credential sees" });
  }

  function search(value: string) {
    fireEvent.change(screen.getByRole("searchbox", { name: SEARCH_LABEL }), { target: { value } });
  }

  it("always shows the search over the found parts, even for two", async () => {
    await openFound(new FakeConnections());
    expect(screen.getByRole("searchbox", { name: SEARCH_LABEL })).toBeInTheDocument();
    expect(pager()).toHaveTextContent("Showing 1–2 of 2");
    expect(within(pager()).queryByRole("button", { name: "Next" })).toBeNull();
  });

  it("filters by name or ID case-insensitively, pages and resets to page 1", async () => {
    const server = new FakeConnections();
    server.discovered = manyParts(25);
    await openFound(server);
    expect(pager()).toHaveTextContent("Showing 1–10 of 25");
    fireEvent.click(within(pager()).getByRole("button", { name: "Next" }));
    expect(pager()).toHaveTextContent("Showing 11–20 of 25");
    expect(foundRows()[0]).toBe("Studio app 11 (act_11)");
    fireEvent.click(within(pager()).getByRole("button", { name: "Previous" }));
    expect(foundRows()[0]).toBe("Studio app 01 (act_01)");
    fireEvent.click(within(pager()).getByRole("button", { name: "Next" }));

    search("RUN club");
    expect(foundRows()).toEqual(["Run Club Promo (act_05)"]);
    search("Act_2");
    expect(pager()).toHaveTextContent("Showing 1–6 of 6");
    search("zzz");
    expect(screen.getByText("No matches for “zzz”.")).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Found with this credential" })).toBeNull();

    search("studio");
    fireEvent.click(within(pager()).getByRole("button", { name: "Next" }));
    expect(pager()).toHaveTextContent("Showing 11–20 of 24");
    // a new discovery run goes back to page 1
    fireEvent.click(screen.getByRole("button", { name: "Find apps and campaigns" }));
    await waitFor(() => {
      expect(pager()).toHaveTextContent("Showing 1–10 of 24");
    });
  });

  it("keeps the search and the page after assigning a part from its row", async () => {
    const server = new FakeConnections();
    server.discovered = manyParts(25);
    await openFound(server);
    search("studio");
    fireEvent.click(within(pager()).getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Assign Studio app 12 (act_12)" }));
    const dialog = await screen.findByRole("dialog", { name: "Assign to a project" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Assign" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(screen.getByRole("searchbox", { name: SEARCH_LABEL })).toHaveValue("studio");
    expect(pager()).toHaveTextContent("Showing 11–20 of 24");
    expect(
      within(screen.getByRole("table", { name: "Found with this credential" })).getByRole("row", {
        name: /Studio app 12/,
      }),
    ).toHaveTextContent("Run Club");
  });

  it("searches the free parts in the Assign dialog's picker", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.discovered = manyParts(25);
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    const dialog = await screen.findByRole("dialog", { name: "Assign to a project" });
    const picker = await within(dialog).findByLabelText("What to assign");
    expect(within(picker).getAllByRole("option")).toHaveLength(25);
    fireEvent.change(within(dialog).getByRole("searchbox", { name: SEARCH_LABEL }), {
      target: { value: "run club" },
    });
    expect(
      within(picker)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Run Club Promo (act_05)"]);
    expect(picker).toHaveValue("ad_account/act_05");
    fireEvent.change(within(dialog).getByRole("searchbox", { name: SEARCH_LABEL }), {
      target: { value: "nothing" },
    });
    expect(within(dialog).getByText("No matches for “nothing”.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Assign" })).toBeDisabled();
    fireEvent.change(within(dialog).getByRole("searchbox", { name: SEARCH_LABEL }), {
      target: { value: "ACT_05" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Assign" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(server.bindingBodies).toEqual([
      {
        project: "p-run",
        body: { connection_id: "conn-ex", selector_type: "ad_account", selector_value: "act_05" },
      },
    ]);
  });

  it("clamps the page only when the list got shorter than it", () => {
    const texts = (s: string) => [s];
    const { result, rerender } = renderHook(
      ({ items }: { items: string[] }) => useSearchPages(items, texts, 1),
      { initialProps: { items: Array.from({ length: 25 }, (_, i) => `row ${String(i)}`) } },
    );
    act(() => {
      result.current.next();
    });
    act(() => {
      result.current.next();
    });
    expect(result.current.page).toBe(2);
    rerender({ items: Array.from({ length: 25 }, (_, i) => `changed ${String(i)}`) });
    expect(result.current.page).toBe(2);
    rerender({ items: Array.from({ length: 12 }, (_, i) => `row ${String(i)}`) });
    expect(result.current.page).toBe(1);
    expect([result.current.first, result.current.last, result.current.total]).toEqual([11, 12, 12]);
  });

  it("has no critical or serious axe findings with the search and pages", async () => {
    const server = new FakeConnections();
    server.discovered = manyParts(25);
    await openFound(server);
    await expectAccessible();
  });
});

// P24.58 (INDIE-17): "Needs sign-in" has the red of the pill's Failing segment on every badge
describe("the needs-sign-in badge colour (P24.58)", () => {
  it("renders the destructive variant, the same tone as a failing sync", () => {
    const base = {
      status: "untested",
      expires_at: null,
      credential_set: true,
      needs_sign_in: true,
      demo: false,
      sync: IDLE,
    };
    const { container } = render(<HealthBadge connection={base} />);
    const badge = container.querySelector('[data-health="needs_sign_in"]');
    expect(badge).toHaveTextContent("Needs sign-in");
    expect(badge).toHaveAttribute("data-variant", "destructive");
  });
});

describe("connection state words (P13.10)", () => {
  const now = new Date("2026-10-31T12:00:00Z");
  const base = {
    status: "active",
    expires_at: null,
    credential_set: true,
    needs_sign_in: false,
    demo: false,
    sync: { ...IDLE, has_data: true },
  };

  it("names every status with words", () => {
    expect(connectionHealth({ ...base, credential_set: false }, now)).toEqual({
      kind: "no_credential",
      text: "No credential",
    });
    expect(connectionHealth({ ...base, status: "auth_error" }, now).kind).toBe("attention");
    expect(connectionHealth({ ...base, expires_at: "2026-10-01T00:00:00Z" }, now)).toEqual({
      kind: "attention",
      text: "Expired",
    });
    expect(connectionHealth({ ...base, expires_at: "2026-11-05T00:00:00Z" }, now)).toEqual({
      kind: "expiring",
      text: "Expires in 5 days",
    });
    expect(connectionHealth({ ...base, status: "untested" }, now)).toEqual({
      kind: "untested",
      text: "Key not tested",
    });
    // P13.25, R-02: a saved OAuth client without its sign-in is never "Connected" or "Not tested"
    expect(
      connectionHealth({ ...base, status: "untested", needs_sign_in: true, sync: IDLE }, now),
    ).toEqual({ kind: "needs_sign_in", text: "Needs sign-in" });
    expect(connectionHealth(base, now)).toEqual({ kind: "data", text: "Data available" });
  });

  // Regression (P13.27, R-04): a demo connection has no credential and read "No credential"
  it("reads a demo connection as Demo data that never syncs", () => {
    const demo = {
      ...base,
      source: "revenuecat",
      credential_set: false,
      demo: true,
      last_sync_at: null,
      sync: { ...IDLE, can_sync_now: false },
    };
    expect(connectionHealth(demo, now)).toEqual({ kind: "demo", text: "Demo data" });
    expect(syncLine(demo, now)).toBeNull();
    expect(firstSyncLine({ ...demo, display_name: "RevenueCat" }, now)).toBeNull();
    expect(noSyncReason(demo, now)).toBe("Sample data, never syncs");
    // a real problem still comes first; demo ranks next to data
    expect(combinedHealth([demo, { ...base, status: "auth_error" }], now)?.kind).toBe("attention");
    expect(combinedHealth([demo, base], now)?.kind).toBe("data");
    const card = {
      source: "revenuecat",
      connections: [
        {
          connection_id: "conn-rc",
          display_name: "RevenueCat",
          level: "project" as const,
          owner_project_id: "p-1",
          status: "active",
          credential_set: false,
          needs_sign_in: false,
          expires_at: null,
        },
      ],
    } as unknown as Parameters<typeof cardHealth>[0];
    const summary = {
      ...demo,
      connection_id: "conn-rc",
    } as unknown as ConnectionSummary;
    expect(cardHealth(card, [summary], now)).toEqual({ kind: "demo", text: "Demo data" });
    expect(cardHealth(card, [], now)).toBeNull();
  });

  it("says when the last sync was, relative within a week", () => {
    expect(ageText(null, now)).toBe("Never");
    expect(ageText("2026-10-31T11:59:40Z", now)).toBe("Just now");
    expect(ageText("2026-10-31T11:48:00Z", now)).toBe("12 min ago");
    expect(ageText("2026-10-31T09:00:00Z", now)).toBe("3 h ago");
    expect(ageText("2026-10-30T12:00:00Z", now)).toBe("1 day ago");
    expect(ageText("2026-10-26T12:00:00Z", now)).toBe("5 days ago");
    expect(ageText("2026-10-02T08:00:00Z", now)).toBe("2026-10-02");
  });
});

describe("data readiness (P13.18)", () => {
  const now = new Date("2026-10-31T12:00:00Z");
  const verified = {
    source: "example_ads",
    status: "active",
    expires_at: null,
    credential_set: true,
    needs_sign_in: false,
    demo: false,
    last_sync_at: null,
    sync: IDLE,
  };

  it("an accepted key moves Key verified → First sync queued → Syncing → Data available", () => {
    expect(dataState(IDLE)).toEqual({ kind: "verified", text: "Key verified" });
    expect(dataState({ ...IDLE, activity: "queued" })).toEqual({
      kind: "queued",
      text: "First sync queued",
    });
    // P13.25: a first sync the scheduler has set a time for is queued too
    expect(dataState({ ...IDLE, next_run_at: "2026-10-31T12:20:00Z" })).toEqual({
      kind: "queued",
      text: "First sync queued",
    });
    expect(dataState({ ...IDLE, activity: "running" })).toEqual({
      kind: "syncing",
      text: "Syncing",
    });
    expect(dataState({ ...IDLE, has_data: true, activity: "running" })).toEqual({
      kind: "data",
      text: "Data available",
    });
    // never a bare "Connected", and never "Data available" before a pull finished
    for (const activity of ["idle", "queued", "running"] as const) {
      expect(connectionHealth({ ...verified, sync: { ...IDLE, activity } }, now).text).not.toMatch(
        /^Connected$|Data available/,
      );
    }
  });

  // P24.22: the next run reads in UTC with how far off it is; the reader's time is the hover title
  it("one sync line per state, the next run in UTC with the reader's time on hover", () => {
    expect(syncLine(verified, now)).toEqual({ text: "Waiting for first sync" });
    const soon = { ...verified, sync: { ...IDLE, next_run_at: "2026-10-31T12:20:00Z" } };
    const waiting = syncLine(soon, now);
    expect(waiting?.text).toBe("Starts 2026-10-31 12:20 UTC (in about 20 min)");
    expect(waiting?.title).toBe("Your time: 2026-10-31 12:20 GMT");
    // R-25: the badge says "First sync queued"; the line says only when it starts
    expect(syncLine({ ...verified, sync: { ...IDLE, activity: "queued" } }, now)).toEqual({
      text: "Starts in a moment",
    });
    expect(syncLine({ ...verified, sync: { ...IDLE, feeds_total: 0 } }, now)).toEqual({
      text: "Paused: every data feed is off",
    });
    expect(syncLine({ ...verified, source: "google_ads", needs_sign_in: true }, now)).toEqual({
      text: "Syncs after Google sign-in",
    });
    expect(
      syncLine({ ...verified, sync: { ...IDLE, activity: "running", feeds_done: 1 } }, now),
    ).toEqual({ text: "Syncing… 1 of 2 data feeds" });
    const ready = {
      ...verified,
      last_sync_at: "2026-10-31T11:48:00Z",
      sync: {
        ...IDLE,
        has_data: true,
        feeds_done: 2,
        feeds_failed: 0,
        feeds_retrying: 0,
        feeds_attention: 0,
        awaiting_publish: false,
        covered_through: "2026-10-30",
        next_run_at: "2026-10-31T15:00:00Z",
      },
    };
    const line = syncLine(ready, now);
    expect(line?.text).toMatch(
      /^Data through 2026-10-30 · last sync 12 min ago · next sync 2026-10-31 15:00 UTC \(in about 3 h\)$/,
    );
    expect(line?.title).toBe("Your time: 2026-10-31 15:00 GMT");
    expect(syncLine({ ...ready, sync: { ...ready.sync, activity: "running" } }, now)?.text).toBe(
      "Data through 2026-10-30 · last sync 12 min ago · syncing now",
    );
    // the credential is the problem: the badge says so, no sync line
    expect(syncLine({ ...verified, credential_set: false }, now)).toBeNull();
    expect(syncLine({ ...verified, status: "auth_error" }, now)).toBeNull();
    expect(syncLine({ ...verified, status: "untested" }, now)).toBeNull();
  });

  it("says when a run is due and which day the data reaches", () => {
    expect(nextRunText("2026-10-31T11:59:00Z", now).text).toBe("any moment now");
    expect(nextRunText("2026-11-02T12:00:00Z", now).text).toMatch(/\(in about 2 days\)$/);
    expect(firstSyncText(undefined)).toBe("Checking when the first sync starts…");
    expect(firstSyncText(IDLE)).toBe("No first sync is planned yet: use Sync now to start it.");
    expect(firstSyncText({ ...IDLE, activity: "queued" })).toBe(
      "The first sync is queued and starts in a moment.",
    );
    expect(firstSyncText({ ...IDLE, next_run_at: "2026-10-31T12:20:00Z" }, now)).toMatch(
      /^The first sync starts at .+ \(in about 20 min\)\.$/,
    );
  });

  // Regression (P13.31, R-06, V-01): a key that just passed its test has its first sync planned for
  // that moment; no screen says "No first sync is planned yet" or a clock time that has passed.
  it("says a first sync planned for now starts in a moment on every screen", () => {
    const planned = { ...IDLE, next_run_at: "2026-10-31T12:00:00Z" };
    expect(firstSyncText(planned, now)).toBe("The first sync starts in a moment.");
    const c = { ...verified, display_name: "RevenueCat", sync: planned };
    expect(connectionHealth(c, now).text).toBe("First sync queued");
    expect(syncLine(c, now)?.text).toBe("Starts in a moment");
    expect(firstSyncLine(c, now)).toBe("First sync starts in a moment");
    expect(noSyncReason(c, now)).toBeNull();
    for (const text of [
      firstSyncText(planned, now),
      syncLine(c, now)?.text,
      firstSyncLine(c, now),
    ]) {
      expect(text).not.toMatch(/No first sync|any moment now|planned yet/);
    }
  });

  it("Sync now on the connection page queues a sync and the state follows", async () => {
    vi.useFakeTimers({ now: new Date("2026-10-31T12:00:00Z"), toFake: ["Date"] });
    try {
      const server = new FakeConnections();
      server.credential = { token: "x" };
      server.lastSyncAt = null;
      server.sync = { ...IDLE, next_run_at: "2026-10-31T12:20:00Z" };
      renderPanel(server, "/connections/conn-ex");
      const heading = await screen.findByRole("heading", {
        level: 1,
        name: "Example Ads (Studio)",
      });
      const banner = heading.closest("header");
      if (banner === null) throw new Error("no header");
      const header = within(banner);
      expect(header.getByText("First sync queued")).toBeInTheDocument();
      expect(header.queryByText("Connected")).toBeNull();
      expect(header.getByText("Starts 2026-10-31 12:20 UTC (in about 20 min)")).toHaveAttribute(
        "title",
        "Your time: 2026-10-31 12:20 GMT",
      );
      fireEvent.click(screen.getByRole("button", { name: "Sync now" }));
      expect(
        await header.findByText("Starts in a moment", { selector: "[data-sync-line]" }),
      ).toBeInTheDocument();
      expect(server.syncRequests).toBe(1);
      // R-25: queued is not "in progress"
      expect(screen.getByRole("button", { name: "Sync queued" })).toBeDisabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("the Connections list shows the sync line instead of a bare last sync", async () => {
    vi.useFakeTimers({ now: new Date("2026-10-31T12:00:00Z"), toFake: ["Date"] });
    try {
      const server = new FakeConnections();
      server.credential = { token: "x" };
      server.lastSyncAt = null;
      server.sync = { ...IDLE, activity: "running", feeds_done: 1 };
      renderPanel(server, "/connections");
      const row = (await screen.findByRole("link", { name: "Example Ads (Studio)" })).closest("tr");
      expect(row).not.toBeNull();
      const cells = within(row as HTMLElement);
      expect(cells.getByText("Syncing")).toBeInTheDocument();
      expect(cells.getByText("Syncing… 1 of 2 data feeds")).toBeInTheDocument();
      expect(cells.queryByText("Never")).toBeNull();
      expect(screen.getByRole("columnheader", { name: "Sync" })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("one source state everywhere (P13.25)", () => {
  const now = new Date("2026-10-31T12:00:00Z");

  it("names each feed's own state, so the rows agree with the header (R-05)", () => {
    const base = stream("customers", "6h", NO_BACKFILL);
    expect(feedStatus({ ...base, activity: "running" })).toBe("Syncing…");
    expect(feedStatus({ ...base, activity: "queued" })).toBe("First sync queued");
    expect(
      feedStatus({ ...base, activity: "queued", last_success_at: "2026-10-31T11:00:00Z" }),
    ).toBe("Sync queued");
    expect(feedStatus(base)).toBe("Waiting for first sync");
    expect(feedStatus({ ...base, last_success_at: "2026-10-31T11:00:00Z" })).toBe("Synced");
    expect(feedStatus({ ...base, enabled: false, activity: "running" })).toBe("Off");
    expect(feedStatus(base, { needs_sign_in: true, source: "tiktok_ads" })).toBe(
      "Waits for TikTok sign-in",
    );
  });

  it("reads Not scheduled with the reason for a feed that cannot have data (P11.52)", () => {
    const base = stream("transactions", "6h", NO_BACKFILL);
    const reason = "no export bucket is configured; the nightly customers scan reads the purchases";
    expect(feedStatus({ ...base, not_scheduled: reason })).toBe(`Not scheduled: ${reason}`);
    expect(feedStatus({ ...base, not_scheduled: reason, enabled: false })).toBe("Off");
    expect(feedStatus({ ...base, not_scheduled: null })).toBe("Waiting for first sync");
  });

  it("says why there is no next sync instead of 'Not scheduled' (R-02)", () => {
    const c = {
      source: "google_ads",
      status: "active",
      expires_at: null,
      credential_set: true,
      needs_sign_in: false,
      demo: false,
      sync: { ...IDLE },
    };
    expect(noSyncReason({ ...c, status: "untested", needs_sign_in: true }, now)).toBe(
      "Waits for Google sign-in",
    );
    expect(noSyncReason({ ...c, sync: { ...IDLE, feeds_total: 0 } }, now)).toBe(
      "Paused: every data feed is off",
    );
    expect(noSyncReason({ ...c, status: "untested" }, now)).toBe("Waits for a key test");
    expect(noSyncReason({ ...c, status: "auth_error" }, now)).toBe("Waits for a working key");
    expect(noSyncReason(c, now)).toBe("Not planned yet; use Sync now");
    expect(
      noSyncReason({ ...c, sync: { ...IDLE, next_run_at: "2026-10-31T13:00:00Z" } }, now),
    ).toBeNull();
    expect(noSyncReason({ ...c, sync: { ...IDLE, activity: "queued" } }, now)).toBeNull();
  });

  it("reads Sync failed for the whole connection when a feed's newest pull failed (R-13)", () => {
    const c = {
      source: "revenuecat",
      display_name: "RevenueCat",
      status: "active",
      expires_at: null,
      credential_set: true,
      needs_sign_in: false,
      demo: false,
      last_sync_at: null,
      sync: { ...IDLE, feeds_failed: 1 },
    };
    const failed = { kind: "failed", text: "Sync failed" };
    expect(dataState(c.sync)).toEqual(failed);
    expect(connectionHealth(c, now)).toEqual(failed);
    // with data too: a failed feed is never "Data available"
    const stale = { ...c, sync: { ...IDLE, has_data: true, feeds_done: 1, feeds_failed: 1 } };
    expect(connectionHealth(stale, now)).toEqual(failed);
    // P11.54: another feed's job running or queued never hides the failure; only a retry of the
    // failed feed itself reads Retrying. A credential problem still comes first.
    for (const activity of ["running", "queued"] as const) {
      expect(connectionHealth({ ...c, sync: { ...c.sync, activity } }, now)).toEqual(failed);
    }
    expect(
      connectionHealth({ ...c, sync: { ...c.sync, activity: "running", feeds_retrying: 1 } }, now),
    ).toEqual({ kind: "retrying", text: "Retrying" });
    expect(connectionHealth({ ...c, status: "auth_error" }, now).kind).toBe("attention");
    expect(connectionHealth({ ...c, status: "untested" }, now).kind).toBe("untested");
    // a source's combined state names the failure before another connection's data
    const fine = { ...c, sync: { ...IDLE, has_data: true, feeds_done: 2 } };
    expect(combinedHealth([fine, c], now)).toEqual(failed);
    // the sync lines and the Done step say so too
    expect(syncLine(c, now)?.text).toBe("First sync failed for 1 of 2 data feeds");
    expect(
      syncLine({ ...c, sync: { ...c.sync, next_run_at: "2026-10-31T12:30:00Z" } }, now)?.text,
    ).toMatch(/^First sync failed for 1 of 2 data feeds · next try .+\(in about 30 min\)$/);
    expect(syncLine({ ...stale, last_sync_at: "2026-10-31T11:00:00Z" }, now)?.text).toBe(
      "Last sync 1 h ago · 1 data feed failed",
    );
    expect(firstSyncLine(c, now)).toBe("First sync failed");
    expect(firstSyncText(c.sync, now)).toBe(
      "The first sync failed: open the connection to see why, or use Sync now to try again.",
    );
  });

  it("the Connections list shows Sync failed, not Data available (R-13)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.expiresAt = null;
    server.sync = { ...server.sync, feeds_failed: 1 };
    renderPanel(server, "/connections");
    const table = await screen.findByRole("table", { name: "Saved connections" });
    await waitFor(() => {
      expect(within(table).getByRole("row", { name: /Example Ads/ })).toHaveTextContent(
        "Sync failed",
      );
    });
    expect(within(table).getByRole("row", { name: /Example Ads/ })).not.toHaveTextContent(
      "Data available",
    );
  });

  it("lists the owning project of a project-only connection; Not assigned only for an unbound shared one (R-03)", () => {
    const names = new Map([["p-snap", "Snap Notes"]]);
    expect(
      connectionProjects({ level: "project", owner_project_id: "p-snap", projects: [] }, names),
    ).toEqual([{ project_id: "p-snap", name: "Snap Notes" }]);
    expect(
      connectionProjects({ level: "account", owner_project_id: null, projects: [] }, names),
    ).toEqual([]);
    expect(
      connectionProjects(
        {
          level: "project",
          owner_project_id: "p-snap",
          projects: [{ project_id: "p-snap", name: "Snap Notes", parts: 1 }],
        },
        names,
      ),
    ).toEqual([{ project_id: "p-snap", name: "Snap Notes" }]);
  });

  it("the Connections list shows the owner of a project-only key and Not assigned for an unbound shared one (R-03)", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    const shared = server.summary();
    server.listed = [
      { ...shared, connection_id: "conn-unbound", display_name: "Spare Ads", projects: [] },
      {
        ...shared,
        connection_id: "conn-rc",
        source: "revenuecat",
        display_name: "RevenueCat (Snap)",
        level: "project",
        owner_project_id: "p-snap",
        projects: [],
      },
    ];
    renderPanel(server, "/connections");
    const table = await screen.findByRole("table", { name: "Saved connections" });
    const rc = within(table).getByRole("row", { name: /RevenueCat/ });
    await waitFor(() => {
      expect(within(rc).getByRole("listitem")).toHaveTextContent("Snap Notes");
    });
    expect(rc).not.toHaveTextContent("Not assigned");
    expect(within(table).getByRole("row", { name: /Spare Ads/ })).toHaveTextContent("Not assigned");
  });
});

// P11.51: a GA4 or RevenueCat connection with nothing bound is not scheduled; it waits for a binding
describe("waiting for a binding (P11.51)", () => {
  const now = new Date("2026-11-27T12:00:00Z");
  const WAITING: SyncInfo = {
    ...IDLE,
    can_sync_now: false,
    waiting_for: "binding",
    waiting_part: "property",
  };

  it("reads Waits for a property to be assigned, never Sync failed", () => {
    const waiting = { kind: "binding", text: "Waits for a property to be assigned" };
    expect(dataState(WAITING)).toEqual(waiting);
    expect(dataState({ ...WAITING, waiting_part: "project" }).text).toBe(
      "Waits for a project to be assigned",
    );
    const c = {
      source: "ga4",
      display_name: "Google Analytics",
      status: "active",
      expires_at: null,
      credential_set: true,
      needs_sign_in: false,
      demo: false,
      last_sync_at: null,
      sync: WAITING,
    };
    expect(connectionHealth(c, now)).toEqual(waiting);
    expect(noSyncReason(c, now)).toBe("Waits for a property to be assigned");
    expect(syncLine(c, now)).toBeNull(); // the badge says it; no "Waiting for first sync"
    // a real failure still comes first; the binding wait comes before another connection's data
    expect(dataState({ ...WAITING, feeds_failed: 1 }).kind).toBe("failed");
    const fine = { ...c, sync: { ...IDLE, has_data: true, feeds_done: 2 } };
    expect(combinedHealth([fine, c], now)).toEqual(waiting);
  });

  it("shows the wait with the Assign action on the connection page", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.expiresAt = null;
    server.sync = WAITING;
    renderPanel(server, "/connections/conn-ex");
    const actions = await screen.findByRole("group", { name: "Connection actions" });
    expect(within(actions).getByRole("button", { name: "Assign" })).toBeInTheDocument();
    const header = actions.closest("header");
    expect(header).not.toBeNull();
    expect(header).toHaveTextContent("Waits for a property to be assigned");
    expect(header).not.toHaveTextContent("Sync failed");
    expect(within(actions).getByRole("button", { name: "Sync now" })).toBeDisabled();
    await expectAccessible();
  });
});

// P11.54: the panel reads P11.37's per-stream health and lanes, so the badge no longer flips as
// backfill chunks start and stop while the same feeds keep failing.
describe("stable per-stream sync health (P11.54)", () => {
  const now = new Date("2026-11-27T12:00:00Z");
  const HISTORY = {
    done: 120,
    failed: 0,
    pending: 280,
    oldest_day: "2024-01-01",
    finished_last_hour: 12,
    streams: {},
  };
  const base = {
    source: "google_ads",
    display_name: "Google Ads",
    status: "active",
    expires_at: null,
    credential_set: true,
    needs_sign_in: false,
    demo: false,
    last_sync_at: "2026-11-27T11:00:00Z",
    sync: { ...IDLE, has_data: true, feeds_done: 2, covered_through: "2026-11-26" },
  };

  it("a failed feed reads Sync failed while another feed's job runs or queues; its own retry reads Retrying", () => {
    const failed = { kind: "failed", text: "Sync failed" };
    const lane = { activity: "idle" as const, last_success_at: null, next_run_at: null };
    for (const activity of ["idle", "running", "queued"] as const) {
      const sync = { ...base.sync, feeds_failed: 1, activity, history: HISTORY, incremental: lane };
      const c = { ...base, sync };
      expect(connectionHealth(c, now)).toEqual(failed);
      // the summary keeps "1 data feed failed" while other feeds run; no "syncing now" from backfill
      expect(syncLine(c, now)?.text).toMatch(/1 data feed failed/);
      expect(syncLine(c, now)?.text).not.toMatch(/syncing now/);
    }
    // the pilot sequence: idle → B's backfill running → idle, with A failed throughout
    const seen = (["idle", "running", "idle"] as const).map(
      (activity) =>
        connectionHealth({ ...base, sync: { ...base.sync, feeds_failed: 1, activity } }, now).text,
    );
    expect(seen).toEqual(["Sync failed", "Sync failed", "Sync failed"]);
    const retry = {
      ...base,
      sync: {
        ...base.sync,
        feeds_failed: 1,
        feeds_retrying: 1,
        activity: "running" as const,
        incremental: { activity: "running" as const, last_success_at: null, next_run_at: null },
      },
    };
    expect(connectionHealth(retry, now)).toEqual({ kind: "retrying", text: "Retrying" });
    expect(syncLine(retry, now)?.text).toMatch(/1 data feed failed · syncing now$/);
    // one feed retried and another failed: the connection still reads Sync failed
    expect(connectionHealth({ ...retry, sync: { ...retry.sync, feeds_failed: 2 } }, now).kind).toBe(
      "failed",
    );
    expect(feedStatus({ ...stream("campaigns", "6h", NO_BACKFILL), health: "retrying" })).toBe(
      "Retrying",
    );
    // a feed whose newest pull failed reads failed even while its backfill chunk runs
    expect(
      feedStatus({
        ...stream("campaigns", "6h", NO_BACKFILL),
        health: "failed",
        activity: "running",
      }),
    ).toBe("Sync failed");
  });

  it("the Importing history line counts parts from the history lane", () => {
    expect(historyLine({ ...IDLE, history: HISTORY })).toBe(
      "Importing history: 120 of 400 parts (30%)",
    );
    expect(historyLine({ ...IDLE, history: { ...HISTORY, failed: 3, pending: 277 } })).toBe(
      "Importing history: 120 of 400 parts (30%) · 3 parts failed",
    );
    expect(historyLine({ ...IDLE, history: { ...HISTORY, pending: 0 } })).toBeNull();
    expect(historyLine(IDLE)).toBeNull();
  });

  it("the feed table and the badge agree with more than 10 failed backfill parts", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.expiresAt = null;
    server.streams = [
      {
        ...stream("insights_daily", "6h", NO_BACKFILL),
        health: "ok",
        last_success_at: "2026-10-31T11:00:00Z",
      },
      {
        ...stream("campaigns", "1d", NO_BACKFILL),
        health: "ok",
        last_success_at: "2026-10-31T11:00:00Z",
      },
    ];
    server.errors = Array.from({ length: 12 }, (_, i) => ({
      stream: "insights_daily",
      kind: "backfill",
      window_start: `2026-01-${String(i + 1).padStart(2, "0")}`,
      window_end: `2026-01-${String(i + 1).padStart(2, "0")}`,
      failed_at: "2026-10-31T12:05:00Z",
      error: "400 too old",
      error_kind: null,
      resolved_at: null,
    }));
    server.sync = {
      ...server.sync,
      history: {
        done: 30,
        failed: 12,
        pending: 8,
        oldest_day: "2026-02-01",
        finished_last_hour: 4,
        streams: {
          insights_daily: {
            done: 30,
            failed: 12,
            pending: 8,
            oldest_day: "2026-02-01",
            finished_last_hour: 4,
          },
        },
      },
    };
    renderPanel(server, "/connections/conn-ex");
    const table = await screen.findByRole("table", { name: "Data feeds" });
    const insights = within(table).getByRole("row", { name: /Insights \(daily\)/ });
    expect(insights).toHaveTextContent("Synced · History import: 12 parts failed");
    expect(table).not.toHaveTextContent("Sync failed");
    const header = (await screen.findByRole("group", { name: "Connection actions" })).closest(
      "header",
    );
    expect(header).toHaveTextContent("Data available");
    expect(header).not.toHaveTextContent("Sync failed");
    expect(
      screen.getByText("Importing history: 30 of 50 parts (60%) · 12 parts failed"),
    ).toBeInTheDocument();
  });

  it("a held feed shows its reason and hint while the badge reads Data available · 1 feed needs attention", async () => {
    expect(dataState({ ...base.sync, feeds_attention: 1 })).toEqual({
      kind: "data",
      text: "Data available · 1 feed needs attention",
    });
    expect(dataState({ ...base.sync, feeds_attention: 2 }).text).toBe(
      "Data available · 2 feeds need attention",
    );
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.expiresAt = null;
    server.streams = [
      {
        ...stream("insights_daily", "6h", NO_BACKFILL),
        health: "needs_attention",
        last_success_at: "2026-10-31T11:00:00Z",
        // P11.39 fills these; the panel renders them as text only (S-08)
        ...{
          reason: "Play Console denied <b>financial</b> data",
          hint: "Grant 'View financial data' in Play Console",
        },
      },
      {
        ...stream("campaigns", "1d", NO_BACKFILL),
        health: "ok",
        last_success_at: "2026-10-31T11:00:00Z",
      },
    ];
    server.errors = [];
    server.sync = { ...server.sync, feeds_attention: 1 };
    renderPanel(server, "/connections/conn-ex");
    const table = await screen.findByRole("table", { name: "Data feeds" });
    const insights = within(table).getByRole("row", { name: /Insights \(daily\)/ });
    expect(insights).toHaveTextContent(
      "Needs attention: Play Console denied <b>financial</b> data",
    );
    expect(insights).toHaveTextContent("Grant 'View financial data' in Play Console");
    expect(insights.querySelector("b")).toBeNull();
    const header = (await screen.findByRole("group", { name: "Connection actions" })).closest(
      "header",
    );
    expect(header).toHaveTextContent("Data available · 1 feed needs attention");
    await expectAccessible();
  });

  it("Next sync is the next scheduled time and Last sync the newest incremental success", async () => {
    vi.useFakeTimers({ now: new Date("2026-10-31T12:00:00Z"), toFake: ["Date"] });
    try {
      const server = new FakeConnections();
      server.credential = { token: "x" };
      server.expiresAt = null;
      server.sync = {
        ...server.sync,
        activity: "running", // a backfill chunk
        incremental: {
          activity: "idle",
          last_success_at: "2026-10-31T11:30:00Z",
          next_run_at: "2026-10-31T18:00:00Z",
        },
      };
      renderPanel(server, "/connections/conn-ex");
      const summary = await screen.findByLabelText("Status summary");
      expect(summary).not.toHaveTextContent("Syncing now");
      expect(summary).toHaveTextContent(/Next sync.*\(in about 6 h\)/);
      expect(summary).toHaveTextContent("Last successful sync30 min ago");
    } finally {
      vi.useRealTimers();
    }
  });
});

// P11.44: Sync now is blocked only by a scheduled or manual pull of the connection, never by a history
// import; "Retry failed parts" queues exactly one feed's failed history parts again.
describe("Sync now really syncs (P11.44)", () => {
  const importing: SyncInfo = {
    activity: "running",
    has_data: true,
    feeds_total: 2,
    feeds_done: 2,
    feeds_failed: 0,
    feeds_retrying: 0,
    feeds_attention: 0,
    awaiting_publish: false,
    next_run_at: "2026-10-31T18:00:00Z",
    covered_through: "2026-10-30",
    can_sync_now: true,
    incremental: { activity: "idle", last_success_at: "2026-10-31T11:00:00Z", next_run_at: null },
    history: {
      done: 30,
      failed: 3,
      pending: 17,
      oldest_day: "2026-02-01",
      finished_last_hour: 4,
      streams: {
        insights_daily: {
          done: 30,
          failed: 3,
          pending: 17,
          oldest_day: "2026-02-01",
          finished_last_hour: 4,
        },
      },
    },
  };

  it("the Sync now button is enabled while the history import runs", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.sync = importing;
    renderPanel(server, "/connections/conn-ex");
    const actions = await screen.findByRole("group", { name: "Connection actions" });
    const button = within(actions).getByRole("button", { name: "Sync now" });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await waitFor(() => {
      expect(server.syncRequests).toBe(1);
    });
  });

  it("a queued or running scheduled pull still disables it", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.sync = {
      ...importing,
      incremental: { activity: "queued", last_success_at: null, next_run_at: null },
    };
    renderPanel(server, "/connections/conn-ex");
    const actions = await screen.findByRole("group", { name: "Connection actions" });
    expect(within(actions).getByRole("button", { name: "Sync queued" })).toBeDisabled();
  });

  it("Retry failed parts re-queues exactly the failed parts of that feed", async () => {
    const server = new FakeConnections();
    server.credential = { token: "x" };
    server.streams = [
      {
        ...stream("insights_daily", "6h", NO_BACKFILL),
        health: "ok",
        last_success_at: "2026-10-31T11:00:00Z",
      },
      {
        ...stream("campaigns", "1d", NO_BACKFILL),
        health: "ok",
        last_success_at: "2026-10-31T11:00:00Z",
      },
    ];
    server.sync = importing;
    renderPanel(server, "/connections/conn-ex");
    const table = await screen.findByRole("table", { name: "Data feeds" });
    const insights = within(table).getByRole("row", { name: /Insights \(daily\)/ });
    const campaigns = within(table).getByRole("row", { name: /Campaigns/ });
    expect(insights).toHaveTextContent("History import: 3 parts failed");
    expect(within(campaigns).queryByRole("button", { name: /Retry failed parts/ })).toBeNull();

    fireEvent.click(
      within(insights).getByRole("button", { name: "Retry failed parts: Insights (daily)" }),
    );

    await waitFor(() => {
      expect(server.retryRequests).toEqual(["insights_daily"]);
    });
    await waitFor(() => {
      expect(insights).not.toHaveTextContent("parts failed");
    });
    expect(within(insights).queryByRole("button", { name: /Retry failed parts/ })).toBeNull();
    expect(server.sync.history?.pending).toBe(20);
  });
});

/** Rejects GETs of `path` with the browser's network TypeError while `fail(n)` holds; counts them. */
function abortWhile(server: FakeConnections, path: string, fail: (n: number) => boolean) {
  const seen = { count: 0 };
  const inner = server.fetch;
  server.fetch = async (input: RequestInfo | URL) => {
    const request = input instanceof Request ? input : new Request(input);
    if (request.method === "GET" && new URL(request.url).pathname === path) {
      seen.count += 1;
      if (fail(seen.count)) throw new TypeError("Failed to fetch");
    }
    return inner(input);
  };
  return seen;
}

describe("a connection read hit by a one-off network abort (P24.48)", () => {
  // OPS-08: a connection page showed 'Couldn't load' after one cancelled request
  it("retries a network rejection, so the connection page renders", async () => {
    const server = new FakeConnections();
    const seen = abortWhile(server, "/api/connections/conn-ex", (n) => n === 1);
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(seen.count).toBe(2);
    expect(document.body).not.toHaveTextContent("Failed to fetch");
  });

  it("a read the network rejects every time says the server did not answer", async () => {
    const server = new FakeConnections();
    abortWhile(server, "/api/connections/conn-ex", () => true);
    renderPanel(server, "/connections/conn-ex");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Couldn't load the connection");
    expect(alert).toHaveTextContent("The MIA server did not answer.");
    expect(alert).not.toHaveTextContent("Failed to fetch");
    expect(alert.querySelector("time")).not.toBeNull();
  });
});
