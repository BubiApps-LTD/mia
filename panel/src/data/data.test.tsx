// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  type CatalogTable,
  createApiClient,
  type DataCatalog,
  type DataFreshness,
  getCsrfToken,
  type QueryRows,
  setCsrfToken,
  type TableDetail,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

const HOSTILE = "<img src=x onerror=alert(1)>";
const LONG_COLUMN = "a_sixty_character_column_name_that_must_never_be_cut_off_xyz";

type Stream = DataFreshness["streams"][number];

function catalogTable(table: string, extra: Partial<CatalogTable> = {}): CatalogTable {
  return {
    table,
    layer: table.split(".")[0] ?? "core",
    description: `Rows of ${table}.`,
    grain: null,
    sources: [],
    last_pull: null,
    restatement_window: null,
    in_generation: true,
    ...extra,
  };
}

function stream(connection: string | null, source: string, name: string): Stream {
  return {
    connection_id: connection,
    source,
    stream: name,
    pulls: 3,
    last_pull: "2026-10-30T05:05:00Z",
    last_complete_pull: "2026-10-30T05:05:00Z",
    last_status: "written",
    covered_through: "2026-10-29",
    requested_through: "2026-10-30",
    truncated_pulls: 0,
    next_due: "2026-10-31T05:00:00Z",
    jobs: {},
    last_error: null,
    open_gaps: 0,
    permanent_gaps: 1,
  };
}

interface FakeConnection {
  connection_id: string;
  source: string;
  display_name: string;
  credential_set: boolean;
  demo?: boolean;
  demo_data?: boolean;
  status?: string;
  owner_project_id: string | null;
  projects: { project_id: string; name: string; parts: number }[];
  sync: { activity: "idle" | "queued" | "running" };
}

function connection(
  id: string,
  source: string,
  name: string,
  project: string | null = null,
): FakeConnection {
  return {
    connection_id: id,
    source,
    display_name: name,
    credential_set: true,
    owner_project_id: project,
    projects: [],
    sync: { activity: "idle" },
  };
}

/** An in-memory stand-in for the P2.08 Data API. */
class FakeData {
  requests: { method: string; path: string; query: string; body: unknown }[] = [];
  generation: number | null = 4;
  projects: DataCatalog["projects"] = [{ project_id: "p-snap", name: "Snap Notes" }];
  tables: CatalogTable[] = [
    catalogTable("core.ad_campaigns", {
      description: "Ad campaigns of the ad networks.",
      grain: "one row per campaign",
      sources: ["meta_ads/campaigns"],
      last_pull: "2026-10-30T05:05:00Z",
      restatement_window:
        "The last 7 days are re-pulled on every sync because Meta restates spend.",
    }),
    catalogTable("raw.meta_ads__campaigns", {
      description: "Raw pull view of one source stream; undocumented.",
    }),
  ];
  /** P13.18: saved connections (`/api/connections`); none by default. */
  connections: FakeConnection[] = [];
  streams: Stream[] = [stream("conn-meta", "meta_ads", "campaigns")];
  columns: string[] = ["campaign_id", "name"];
  /** P24.91: the caveats the provenance line counts; one catalog note by default. */
  caveats: TableDetail["caveats"] = [
    { text: "A web traffic campaign has no project.", origin: "catalog" },
  ];
  pitfalls: string[] = ["A web traffic campaign has no project."];

  catalog(): DataCatalog {
    return {
      generation: this.generation,
      published_at: this.generation === null ? null : "2026-10-31T09:00:00Z",
      provenance: "provenance: catalog of warehouse generation 4",
      tables: this.generation === null ? [] : this.tables,
      projects: this.projects,
    };
  }

  table(name: string): TableDetail {
    const entry = this.tables.find((t) => t.table === name);
    return {
      provenance: `provenance: ${name} (pulled 2026-10-30T05:05Z), ${String(this.caveats.length)} caveats`,
      table: name,
      description: entry?.description ?? null,
      grain: entry?.grain ?? null,
      keys: ["platform", "campaign_id"],
      sources: entry?.sources ?? [],
      join_recipes: [],
      pitfalls: this.pitfalls,
      caveats: this.caveats,
      restatement_window: entry?.restatement_window ?? null,
      last_pull: entry?.last_pull ?? null,
      columns: this.columns.map((column) => ({
        name: column,
        type: "VARCHAR",
        description: column === "campaign_id" ? "Campaign id as the network reports it." : null,
        unit: column === "campaign_id" ? null : "USD",
        source_field: null,
        vendor_computed: column !== "campaign_id",
        additivity: null,
        pii_class: "none",
        mcp_exposure: "show",
        example: null,
      })),
    };
  }

  rows(scope: string, rows: QueryRows["rows"], truncated = false): QueryRows {
    return {
      provenance: "provenance: core.ad_campaigns (pulled 2026-10-30T05:05Z)",
      scope,
      columns: this.columns,
      rows,
      row_count: rows.length,
      truncated,
    };
  }

  freshness(scope: string): DataFreshness {
    return {
      provenance: "provenance: MIA project model and sync state (state.sqlite)",
      scope,
      streams: this.streams,
      gaps: [
        {
          source: "meta_ads",
          stream: "campaigns",
          source_date: "2026-09-20",
          status: "permanent",
          reason: "the source's retention window closed",
          detected_at: "2026-10-30T05:05:00Z",
        },
      ],
    };
  }

  /** P24.96: the Outbound calls rows of `/api/settings`; ECB `off_reason: "demo"` = only demo data here. */
  outbound: { source: string; off_reason: string | null }[] = [];

  /** When set, a SQL query answers only once it resolves (a query still running while the scope changes). */
  sqlGate: Promise<void> | null = null;
  /** P24.34: GET paths that answer 500. */
  broken = new Set<string>();

  demo: { status: string; window_start: string | null; window_end: string | null } = {
    status: "idle",
    window_start: null,
    window_end: null,
  };

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    const scope = url.searchParams.get("project") ?? "portfolio";
    if (request.method === "GET" && this.broken.has(url.pathname)) {
      return json({ detail: "the server failed" }, 500);
    }
    if (url.pathname === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (url.pathname.startsWith("/api/data")) {
      this.requests.push({ method: request.method, path: url.pathname, query: url.search, body });
    }
    if (url.pathname === "/api/data/catalog") return json(this.catalog());
    const preview = /^\/api\/data\/tables\/([^/]+)\/preview$/.exec(url.pathname);
    if (preview !== null) {
      const row = this.columns.map((c, i) => (i === 0 ? "111" : c === "name" ? HOSTILE : "x"));
      return json(this.rows(scope, [row], true));
    }
    const detail = /^\/api\/data\/tables\/([^/]+)$/.exec(url.pathname);
    if (detail !== null) return json(this.table(decodeURIComponent(detail[1] ?? "")));
    if (url.pathname === "/api/data/freshness") return json(this.freshness(scope));
    if (url.pathname === "/api/data/sql" && request.method === "POST") {
      const query = body as { project: string; sql: string };
      if (this.sqlGate !== null) await this.sqlGate;
      if (query.sql.startsWith("DELETE")) {
        return json(
          { detail: "query rejected: statement: DELETE is not an allowed statement" },
          400,
        );
      }
      return json(this.rows(query.project, [["222", null]]));
    }
    if (url.pathname === "/api/projects") return json([]);
    if (url.pathname === "/api/connections") return json(this.connections);
    if (url.pathname === "/api/setup") return json({ completed: true, demo: this.demo });
    if (url.pathname === "/api/settings") return json({ outbound: this.outbound });
    return json({ detail: `unexpected ${request.method} ${url.pathname}` }, 500);
  };

  previewRequests() {
    return this.requests.filter((r) => r.path.endsWith("/preview"));
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** The sidebar's project switcher, which scopes the Data page (P24.05, ux-audit X-17). */
function switcher(): HTMLElement {
  return screen.getByRole("button", { name: /^Project / });
}

async function chooseScope(name: string) {
  fireEvent.keyDown(await screen.findByRole("button", { name: /^Project / }), { key: "Enter" });
  const menu = await screen.findByRole("menu");
  fireEvent.click(within(menu).getByRole("menuitem", { name }));
}

function renderPanel(server: FakeData, path = "/data") {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  const router = createAppRouter({ initialPath: path });
  render(<App router={router} client={client} />);
  return router;
}

/** The tree's table entries whose name starts with `prefix`. */
function entries(tree: HTMLElement, prefix = ""): HTMLElement[] {
  return [...tree.querySelectorAll<HTMLElement>("[data-table]")].filter((e) =>
    (e.dataset["table"] ?? "").startsWith(prefix),
  );
}

function entry(tree: HTMLElement, table: string): HTMLElement {
  const found = entries(tree).find((e) => e.dataset["table"] === table);
  if (found === undefined) throw new Error(`no tree entry ${table}`);
  return found;
}

function activeTab(): string | null {
  return screen.getByRole("tab", { selected: true }).textContent;
}

beforeEach(() => {
  setCsrfToken(null);
});

describe("data page: tabs (P20.05)", () => {
  it("opens Tables by default, Freshness and SQL from the URL, and falls back to Tables", async () => {
    renderPanel(new FakeData());
    await screen.findByRole("region", { name: "Tables" });
    expect(activeTab()).toBe("Tables");
    expect(screen.queryByRole("table", { name: "Data feeds" })).toBeNull();
    cleanup();

    renderPanel(new FakeData(), "/data?tab=freshness");
    await screen.findByRole("table", { name: /^Data feeds/ });
    expect(activeTab()).toBe("Freshness");
    expect(screen.queryByRole("region", { name: "Tables" })).toBeNull();
    cleanup();

    renderPanel(new FakeData(), "/data?tab=sql");
    await screen.findByRole("textbox", { name: "SQL" });
    expect(activeTab()).toBe("SQL");
    cleanup();

    renderPanel(new FakeData(), "/data?tab=bogus");
    await screen.findByRole("region", { name: "Tables" });
    expect(activeTab()).toBe("Tables");
  });

  it("switching a tab writes it to the URL", async () => {
    const router = renderPanel(new FakeData());
    await screen.findByRole("region", { name: "Tables" });
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Freshness" }), { button: 0 });
    await screen.findByRole("table", { name: /^Data feeds/ });
    expect(router.state.location.search).toMatchObject({ tab: "freshness" });
  });
});

describe("data page: one project scope (P24.05, ux-audit X-17)", () => {
  it("has no project select of its own: the sidebar switcher sets the scope and keeps the tab", async () => {
    const server = new FakeData();
    server.projects = [
      { project_id: "p-snap", name: "Snap Notes" },
      { project_id: "p-moon", name: "Луна 月" },
    ];
    const router = renderPanel(server, "/data?tab=freshness&project=p-snap");
    await screen.findByRole("table", { name: /^Data feeds/ });
    expect(screen.queryByRole("combobox", { name: "Project" })).toBeNull();
    expect(screen.queryByText("All projects (and data without a project)")).toBeNull();
    expect(switcher()).toHaveAccessibleName(/^Project Snap Notes/);

    await chooseScope("Луна 月");
    await waitFor(() => {
      expect(router.state.location.search).toEqual({ tab: "freshness", project: "p-moon" });
    });
    expect(router.state.location.pathname).toBe("/data");
    expect(switcher()).toHaveAccessibleName(/^Project Луна 月/);

    await chooseScope("All projects");
    await waitFor(() => {
      expect(router.state.location.search).toEqual({ tab: "freshness" });
    });
    expect(switcher()).toHaveAccessibleName(/^Project All projects/);
  });
});

describe("data page: provenance lines read times in UTC (P24.23)", () => {
  it("shows the pulled instant of a table's and a freshness provenance line in the one time format", async () => {
    // OPS-06: the backend's U-03 line carries "2026-10-30T05:05Z"; the screen shows the UTC format
    const server = new FakeData();
    const base = server.freshness.bind(server);
    server.freshness = (scope: string) => ({
      ...base(scope),
      provenance:
        "provenance: MIA project model and sync state (state.sqlite), read 2026-10-31T09:00:00Z",
    });
    renderPanel(server, "/data?table=core.ad_campaigns");
    const notes = await screen.findByRole("region", { name: "Column notes, scrollable" });
    expect(await within(notes).findByText(/pulled 2026-10-30 05:05 UTC/)).toBeInTheDocument();
    expect(notes.textContent).not.toMatch(/T\d{2}:\d{2}(:\d{2})?Z/);
    cleanup();
    renderPanel(server, "/data?tab=freshness");
    const fresh = await screen.findByRole("region", {
      name: "Freshness by connection, scrollable",
    });
    expect(
      await within(fresh).findByText(/state\.sqlite\), read 2026-10-31 09:00 UTC$/),
    ).toBeInTheDocument();
    expect(fresh.textContent).not.toMatch(/T\d{2}:\d{2}(:\d{2})?Z/);
  });
});

describe("data page: the demo window (P20.06)", () => {
  it("says which dates the demo covers once a demo load fixed them", async () => {
    const server = new FakeData();
    server.demo = { status: "done", window_start: "2025-12-21", window_end: "2026-12-20" };
    renderPanel(server);
    expect(await screen.findByText("Demo data: 2025-12-21 – 2026-12-20 (UTC)")).toBeInTheDocument();
    cleanup();

    renderPanel(new FakeData());
    await screen.findByRole("region", { name: "Tables" });
    expect(screen.queryByText(/^Demo data:/)).toBeNull();
  });
  // Regression (P20.11): after demo data plus a real project, the real project's scope still showed the
  // demo's dates in the header. The range belongs to the demo's projects and to All projects only.
  it("shows the range under All projects and a demo project, not under a real project", async () => {
    const server = new FakeData();
    server.demo = { status: "done", window_start: "2025-12-21", window_end: "2026-12-20" };
    server.projects = [
      { project_id: "p-habit", name: "Example Habits" },
      { project_id: "p-meta", name: "Snap Notes" },
      { project_id: "p-real", name: "My Real App" },
    ];
    server.connections = [
      {
        ...connection("conn-revenuecat", "revenuecat", "RevenueCat"),
        credential_set: false,
        demo: true,
        projects: [{ project_id: "p-habit", name: "Example Habits", parts: 1 }],
      },
      {
        ...connection("conn-meta-snap", "meta_ads", "Meta Ads · Snap Notes", "p-meta"),
        credential_set: false,
        demo: true,
      },
      connection("conn-real", "revenuecat", "RevenueCat · My Real App", "p-real"),
    ];
    const label = "Demo data: 2025-12-21 – 2026-12-20 (UTC)";

    // a demo project's scope: the range shows (the setup state and the connections have both answered)
    renderPanel(server, "/data?project=p-habit");
    expect(await screen.findByText(label)).toBeInTheDocument();

    // the real project's scope: the range goes
    await chooseScope("My Real App");
    await waitFor(() => {
      expect(screen.queryByText(label)).toBeNull();
    });
    expect(switcher()).toHaveAccessibleName(/^Project My Real App/);

    // the project-level demo connection's project and All projects show it again
    await chooseScope("All projects");
    expect(await screen.findByText(label)).toBeInTheDocument();
    cleanup();

    renderPanel(server, "/data?project=p-meta");
    expect(await screen.findByText(label)).toBeInTheDocument();
  });
  // Regression (P20.13): Disconnect keeps a demo connection's bindings and rows, but `demo` follows the
  // active status, so its project's scope lost the range of the demo rows it still shows.
  it("keeps the range for a disconnected demo connection's project, not for a real disconnected one", async () => {
    const server = new FakeData();
    server.demo = { status: "done", window_start: "2025-12-21", window_end: "2026-12-20" };
    server.projects = [
      { project_id: "p-habit", name: "Example Habits" },
      { project_id: "p-real", name: "My Real App" },
    ];
    server.connections = [
      {
        ...connection(
          "conn-revenuecat-habit",
          "revenuecat",
          "RevenueCat · Example Habits",
          "p-habit",
        ),
        credential_set: false,
        demo: false,
        demo_data: true,
        status: "disconnected",
      },
      {
        ...connection("conn-real", "revenuecat", "RevenueCat · My Real App", "p-real"),
        credential_set: false,
        demo: false,
        demo_data: false,
        status: "disconnected",
      },
    ];
    const label = "Demo data: 2025-12-21 – 2026-12-20 (UTC)";

    renderPanel(server, "/data?project=p-habit");
    expect(await screen.findByText(label)).toBeInTheDocument();

    await chooseScope("My Real App");
    await waitFor(() => {
      expect(screen.queryByText(label)).toBeNull();
    });
    expect(switcher()).toHaveAccessibleName(/^Project My Real App/);
  });
});

describe("data page: tables tab (P20.05)", () => {
  it("selects the table and project from the URL; the SQL line is the statement the preview ran", async () => {
    const server = new FakeData();
    server.projects = [{ project_id: "prj-x", name: "Example Puzzle" }];
    server.tables = [catalogTable("core.revenue_events"), ...server.tables];
    renderPanel(server, "/data?table=core.revenue_events&project=prj-x");
    const preview = await screen.findByRole("table", { name: "Preview of core.revenue_events" });
    expect(preview).toBeInTheDocument();
    const sent = server.previewRequests();
    expect(sent).toHaveLength(1);
    expect(sent[0]?.path).toBe("/api/data/tables/core.revenue_events/preview");
    const params = new URLSearchParams(sent[0]?.query);
    expect(params.get("project")).toBe("prj-x");
    expect(params.get("limit")).toBe("50");
    const line = screen.getByTestId("preview-sql");
    expect(line).toHaveTextContent("SELECT * FROM core.revenue_events LIMIT 50");
    expect(within(line).getByTestId("scope-chip")).toHaveTextContent("Example Puzzle");
    // "Open in SQL" opens exactly that statement on that project
    const open = screen.getByRole("link", { name: "Open in SQL" });
    const href = new URL(open.getAttribute("href") ?? "", "http://panel.test");
    expect(href.pathname).toBe("/data");
    expect(href.searchParams.get("tab")).toBe("sql");
    expect(href.searchParams.get("sql")).toBe("SELECT * FROM core.revenue_events LIMIT 50");
    expect(href.searchParams.get("project")).toBe("prj-x");
  });

  it("Open in SQL fills the console with the preview's statement and scope", async () => {
    const server = new FakeData();
    renderPanel(server, "/data?table=core.ad_campaigns&project=p-snap");
    fireEvent.click(await screen.findByRole("link", { name: "Open in SQL" }));
    expect(await screen.findByRole("textbox", { name: "SQL" })).toHaveValue(
      "SELECT * FROM core.ad_campaigns LIMIT 50",
    );
    expect(switcher()).toHaveAccessibleName(/^Project Snap Notes/);
  });

  it("shows a 60-character column name in full and long cells in full on hover or focus", async () => {
    const server = new FakeData();
    expect(LONG_COLUMN).toHaveLength(60);
    server.columns = ["campaign_id", LONG_COLUMN];
    renderPanel(server, "/data?table=core.ad_campaigns");
    const preview = await screen.findByRole("table", { name: "Preview of core.ad_campaigns" });
    const header = within(preview).getByRole("columnheader", { name: LONG_COLUMN });
    expect(header).toHaveTextContent(LONG_COLUMN);
    expect(header.className).not.toMatch(/truncate|ellipsis|line-clamp/);
    expect(header).toHaveClass("whitespace-nowrap");
    for (const cell of within(preview).getAllByRole("cell")) {
      expect(cell.getAttribute("title")).toBe(cell.textContent);
    }
    const notes = screen.getByRole("list", { name: "Column notes" });
    expect(within(notes).getByText(LONG_COLUMN).className).not.toMatch(/truncate|line-clamp/);
  });

  it("shows the project scope once, as text, in every pane's chip", async () => {
    const server = new FakeData();
    server.projects = [{ project_id: "p-cafe", name: "Caf\u00e9 \u00d6deme" }];
    server.projects.push({ project_id: "p-x", name: HOSTILE });
    renderPanel(server, "/data?table=core.ad_campaigns&project=p-cafe");
    await screen.findByRole("table", { name: "Preview of core.ad_campaigns" });
    await screen.findByRole("list", { name: "Column notes" });
    const chips = screen.getAllByTestId("scope-chip");
    // the tree, the preview header, its SQL line and the notes
    expect(chips.length).toBeGreaterThanOrEqual(4);
    for (const chip of chips) expect(chip.textContent).toBe("Caf\u00e9 \u00d6deme");
    for (const pane of screen.getAllByTestId("data-pane")) {
      expect(within(pane).getAllByTestId("scope-chip").length).toBeGreaterThanOrEqual(1);
    }
    cleanup();
    renderPanel(server, "/data?table=core.ad_campaigns&project=p-x");
    await screen.findByRole("table", { name: "Preview of core.ad_campaigns" });
    for (const chip of screen.getAllByTestId("scope-chip")) {
      expect(chip.textContent).toBe(HOSTILE);
      expect(chip.querySelector("img")).toBeNull();
    }
  });

  it("shows the column notes and the provenance summary beside the preview", async () => {
    renderPanel(new FakeData(), "/data?table=core.ad_campaigns");
    const notes = await screen.findByRole("list", { name: "Column notes" });
    expect(notes).toHaveTextContent("campaign_id");
    expect(notes).toHaveTextContent("Campaign id as the network reports it.");
    expect(notes).toHaveTextContent("USD");
    expect(notes).toHaveTextContent("computed by the source");
    expect(notes).toHaveTextContent("pii none");
    expect(notes).toHaveTextContent("agents: show");
    expect(screen.getByText("A web traffic campaign has no project.")).toBeInTheDocument();
    // the restatement prose lives in the notes pane
    expect(
      screen.getByText("The last 7 days are re-pulled on every sync because Meta restates spend."),
    ).toBeInTheDocument();
    const summary = screen.getByTestId("preview-provenance");
    // P24.01 (J-18): the published time in UTC, never the internal generation number
    expect(summary).toHaveTextContent("Published 2026-10-31 09:00 UTC");
    expect(summary).not.toHaveTextContent(/snapshot/i);
    expect(summary).toHaveTextContent("1 caveat");
    // P24.22: every time in UTC in one format
    expect(summary).toHaveTextContent("Last sync 2026-10-30 05:05 UTC");
  });

  it("counts and lists every caveat the provenance line counts, not only the catalog notes (P24.91)", async () => {
    const server = new FakeData();
    const notes = Array.from({ length: 9 }, (_, i) => `Catalog note ${String(i + 1)}.`);
    server.pitfalls = [...notes, "A pitfall the provenance does not repeat."];
    server.caveats = [
      { text: "MIA core.ad_campaigns: scanned 10 of 12 days.", origin: "generated" },
      { text: "<b>Spend</b> is restated for 7 days.", origin: "source" },
      ...notes.map((text) => ({ text, origin: "catalog" as const })),
    ];
    renderPanel(server, "/data?table=core.ad_campaigns");
    await screen.findByRole("list", { name: "Column notes" });
    expect(screen.getByTestId("preview-provenance")).toHaveTextContent("11 caveats");
    const listed = screen.getByRole("list", { name: "Caveats" });
    const items = within(listed).getAllByRole("listitem");
    expect(items).toHaveLength(11);
    expect(listed).toHaveTextContent("scanned 10 of 12 days");
    expect(listed).not.toHaveTextContent("A pitfall the provenance does not repeat.");
    // source text is marked untrusted and stays plain text (S-08)
    const [, source, catalog] = items;
    if (source === undefined || catalog === undefined) throw new Error("caveats missing");
    expect(source).toHaveTextContent("<b>Spend</b> is restated for 7 days.");
    expect(source).toHaveTextContent(/source text/i);
    expect(source.querySelector("b")).toBeNull();
    expect(catalog).not.toHaveTextContent(/source text/i);
  });

  it("shows an empty catalog as the shared empty state with a link to Connections", async () => {
    const server = new FakeData();
    server.generation = null;
    renderPanel(server);
    await screen.findByText(/No data yet\. Connect a source and MIA starts the first sync/);
    expect(document.querySelector('[data-state="empty"]')).not.toBeNull();
    expect(screen.getByRole("link", { name: "Connect a source" })).toHaveAttribute(
      "href",
      "/connections",
    );
  });

  it("renders at most one page of 320 catalog entries in the tree", async () => {
    const server = new FakeData();
    server.tables = Array.from({ length: 320 }, (_, i) =>
      catalogTable(`core.t${String(i).padStart(3, "0")}`),
    );
    renderPanel(server);
    const tree = await screen.findByRole("region", { name: "Tables" });
    const items = entries(tree, "core.t");
    expect(items.length).toBeGreaterThan(0);
    expect(items.length).toBeLessThanOrEqual(50);
    fireEvent.click(within(tree).getByRole("button", { name: /Show more/ }));
    expect(entries(tree, "core.t").length).toBeGreaterThan(items.length);
    expect(entries(tree, "core.t").length).toBeLessThanOrEqual(100);
  });

  it("groups the tree by layer with core open, and filters by search and layer chip", async () => {
    const router = renderPanel(new FakeData());
    const tree = await screen.findByRole("region", { name: "Tables" });
    expect(entry(tree, "core.ad_campaigns")).toBeVisible();
    // raw is closed by default
    expect(entries(tree, "raw.")).toHaveLength(0);
    const raw = within(tree).getByRole("button", { name: /^raw/ });
    expect(raw).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(raw);
    expect(raw).toHaveAttribute("aria-expanded", "true");
    expect(entry(tree, "raw.meta_ads__campaigns")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Only raw" }));
    await waitFor(() => {
      expect(entries(tree, "core.")).toHaveLength(0);
    });
    expect(router.state.location.search).toMatchObject({ layer: "raw" });
    fireEvent.click(screen.getByRole("button", { name: "All layers" }));
    fireEvent.change(screen.getByLabelText("Search tables"), { target: { value: "campaigns of" } });
    await waitFor(() => {
      expect(entries(tree)).toHaveLength(1);
    });
    expect(router.state.location.search).toMatchObject({ q: "campaigns of" });
  });

  it("shows a sync line as two short fields, and 'No source connected' for a table without a connection", async () => {
    const server = new FakeData();
    server.connections = [connection("conn-meta", "meta_ads", "Meta Ads")];
    server.tables = [
      ...server.tables,
      catalogTable("core.store_reviews", {
        sources: ["app_store/reviews"],
        last_pull: null,
      }),
    ];
    renderPanel(server);
    const tree = await screen.findByRole("region", { name: "Tables" });
    const synced = entry(tree, "core.ad_campaigns");
    const fields = synced.querySelectorAll("dd");
    expect(fields).toHaveLength(2);
    expect(synced.querySelector('[data-field="last-sync"]')).toHaveTextContent(
      "2026-10-30 05:05 UTC",
    );
    expect(synced.querySelector('[data-field="restated"]')).toHaveTextContent("last 7 days");
    // the prose stays out of the tree
    expect(synced).not.toHaveTextContent("Meta restates spend");
    const unconnected = entry(tree, "core.store_reviews");
    expect(unconnected).toHaveTextContent("No source connected");
    expect(within(unconnected).getByText("No source connected")).toHaveClass(
      "text-muted-foreground",
    );
    expect(tree).not.toHaveTextContent(/never/i);
  });

  // Regression (P20.10): a connected RevenueCat whose first sync has not built its tables yet read
  // "No source connected" because the entry is not in the published generation.
  it("says 'First sync pending' for a connected source with no build yet", async () => {
    const server = new FakeData();
    server.connections = [connection("conn-rc", "revenuecat", "RevenueCat")];
    server.tables = [
      ...server.tables,
      catalogTable("core.revenue_events", {
        sources: ["revenuecat/events"],
        last_pull: null,
        in_generation: false,
      }),
      catalogTable("core.subscriptions", {
        sources: ["revenuecat/subscriptions"],
        last_pull: null,
        in_generation: true,
      }),
      catalogTable("core.store_reviews", {
        sources: ["app_store/reviews"],
        last_pull: null,
        in_generation: false,
      }),
    ];
    renderPanel(server);
    const tree = await screen.findByRole("region", { name: "Tables" });
    for (const name of ["core.revenue_events", "core.subscriptions"]) {
      const pending = entry(tree, name);
      expect(pending).toHaveTextContent("First sync pending");
      expect(pending).not.toHaveTextContent("No source connected");
    }
    expect(entry(tree, "core.store_reviews")).toHaveTextContent("No source connected");
  });

  it("browses a project-scoped preview whose cells are plain text", async () => {
    const server = new FakeData();
    renderPanel(server);
    const tree = await screen.findByRole("region", { name: "Tables" });
    expect(screen.getByText(/^Published 2026-10-31 09:00 UTC\.$/)).toBeInTheDocument();
    await chooseScope("Snap Notes");
    fireEvent.click(within(tree).getByRole("button", { name: "core.ad_campaigns" }));
    const preview = await screen.findByRole("table", { name: "Preview of core.ad_campaigns" });
    // source text is shown as plain text, never markup (S-08)
    expect(within(preview).getByText(HOSTILE)).toBeInTheDocument();
    expect(preview.querySelector("img")).toBeNull();
    expect(screen.getByText(/more rows exist/)).toBeInTheDocument();
    await waitFor(() => {
      expect(new URLSearchParams(server.previewRequests().at(-1)?.query).get("project")).toBe(
        "p-snap",
      );
    });
    for (const header of within(preview).getAllByRole("columnheader")) {
      expect(header).toHaveClass("font-mono");
    }
  });
});

describe("data page: the table tree reads cleanly (P24.68, XF-12)", () => {
  const WIDE = "core.ad_perf_campaign_country_daily";

  function wideServer(): FakeData {
    const server = new FakeData();
    server.tables = [
      ...server.tables,
      catalogTable(WIDE, { last_pull: "2026-12-24T00:00:00Z", sources: ["meta_ads/insights"] }),
    ];
    return server;
  }

  it("the layer filter starts with All", async () => {
    renderPanel(new FakeData());
    const all = await screen.findByRole("button", { name: "All layers" });
    expect(all).toHaveTextContent(/^All$/);
    expect(all).not.toHaveClass("font-mono");
    const core = screen.getByRole("button", { name: "Only core" });
    expect(core).toHaveTextContent(/^core$/);
    expect(core).toHaveClass("font-mono");
  });

  it("a table name breaks only after an underscore", async () => {
    renderPanel(wideServer());
    const tree = await screen.findByRole("region", { name: "Tables" });
    const button = within(entry(tree, WIDE)).getByRole("button", { name: WIDE });
    expect(button.textContent).toBe(WIDE);
    const underscores = WIDE.split("_").length - 1;
    expect(button.innerHTML.match(/<wbr>/g) ?? []).toHaveLength(underscores);
    expect(button.className).not.toMatch(/break-all/);
  });

  it("the pane header of a chosen table breaks only after an underscore", async () => {
    renderPanel(wideServer(), `/data?table=${WIDE}`);
    const heading = await screen.findByRole("heading", { name: WIDE });
    expect(heading.textContent).toBe(WIDE);
    expect(heading.className).not.toMatch(/break-all/);
    expect(heading.querySelectorAll("wbr").length).toBe(WIDE.split("_").length - 1);
  });

  it("the last sync stays on one line", async () => {
    renderPanel(wideServer());
    const tree = await screen.findByRole("region", { name: "Tables" });
    const field = entry(tree, WIDE).querySelector('[data-field="last-sync"]');
    expect(field).toHaveTextContent("2026-12-24 00:00 UTC");
    expect(field).toHaveClass("whitespace-nowrap");
  });

  it("with no table chosen one hint pane spans preview and notes", async () => {
    const server = new FakeData();
    renderPanel(server);
    const tree = await screen.findByRole("region", { name: "Tables" });
    // the SQL console stays mounted (hidden) with its own pane; count the Tables tab's panes
    const tab = screen.getByRole("tabpanel", { name: "Tables" });
    expect(within(tab).getAllByTestId("data-pane")).toHaveLength(2);
    const hint = screen.getByRole("region", { name: "Preview and column notes" });
    expect(hint).toHaveTextContent(
      "Choose a table on the left to see its first 50 rows and its column notes.",
    );
    expect(hint).toHaveClass("lg:col-span-2");
    expect(screen.queryByRole("region", { name: "Column notes, scrollable" })).toBeNull();
    // no auto-selection: no preview runs on a visit
    expect(server.previewRequests()).toHaveLength(0);
    fireEvent.click(within(entry(tree, "core.ad_campaigns")).getByRole("button"));
    await screen.findByRole("region", { name: "Column notes, scrollable" });
    expect(within(tab).getAllByTestId("data-pane")).toHaveLength(3);
    expect(screen.queryByRole("region", { name: "Preview and column notes" })).toBeNull();
  });
});

describe("data page: freshness tab (P20.05)", () => {
  it("groups feeds by connection, named by display name and project", async () => {
    const server = new FakeData();
    server.projects = [
      { project_id: "p-snap", name: "Snap Notes" },
      { project_id: "p-puzzle", name: "Example Puzzle" },
    ];
    server.connections = [
      connection("conn-rc1", "revenuecat", "RevenueCat iOS", "p-snap"),
      connection("conn-rc2", "revenuecat", "RevenueCat Android", "p-snap"),
      connection("conn-rc3", "revenuecat", "RevenueCat Puzzle", "p-puzzle"),
    ];
    server.streams = [
      stream("conn-rc1", "revenuecat", "transactions"),
      stream("conn-rc2", "revenuecat", "transactions"),
      stream("conn-rc3", "revenuecat", "transactions"),
      stream("conn-rc3", "revenuecat", "customers"),
    ];
    renderPanel(server, "/data?tab=freshness");
    const groups = await screen.findAllByRole("region", { name: /^RevenueCat / });
    expect(groups).toHaveLength(3);
    expect(groups.map((g) => g.getAttribute("aria-label"))).toEqual([
      "RevenueCat iOS · Snap Notes",
      "RevenueCat Android · Snap Notes",
      "RevenueCat Puzzle · Example Puzzle",
    ]);
    const third = groups[2];
    if (third === undefined) throw new Error("no third group");
    expect(within(third).getAllByRole("row")).toHaveLength(3);
    expect(within(third).getByText("customers")).toHaveClass("font-mono");
    expect(third).toHaveTextContent("2026-10-30 05:05 UTC");
    expect(within(third).getAllByTitle("Your time: 2026-10-30 05:05 GMT").length).toBeGreaterThan(
      0,
    );
    expect(third).toHaveTextContent("0 open, 1 permanent");
    const gaps = screen.getByRole("list", { name: "Gaps" });
    expect(gaps).toHaveTextContent("2026-09-20 · permanent · the source's retention window closed");
    // compact rows
    for (const cell of within(third).getAllByRole("cell")) expect(cell).toHaveClass("py-1");
  });
});

describe("data page: demo freshness (P24.32)", () => {
  // OPS-03: a demo feed showed a sync time and a next sync, as if it synced
  it("a demo connection's feeds read Sample data and Next sync Never; a real one keeps its times", async () => {
    const server = new FakeData();
    server.connections = [
      { ...connection("conn-demo", "revenuecat", "RevenueCat demo", "p-snap"), demo: true },
      connection("conn-meta", "meta_ads", "Meta Ads", "p-snap"),
    ];
    server.streams = [
      stream("conn-demo", "revenuecat", "transactions"),
      stream("conn-demo", "revenuecat", "customers"),
      stream("conn-meta", "meta_ads", "campaigns"),
    ];
    renderPanel(server, "/data?tab=freshness");
    const demo = await screen.findByRole("region", { name: "RevenueCat demo · Snap Notes" });
    expect(demo).toHaveTextContent("Demo data");
    expect(demo).toHaveTextContent("Sample data, never syncs");
    const rows = within(demo).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    for (const row of rows) {
      const cells = within(row).getAllByRole("cell");
      expect(cells[1]?.querySelector("time")).toBeNull();
      expect(cells[1]).toHaveTextContent(/^Sample data$/);
      expect(cells[1]).toHaveAttribute("title", expect.stringContaining("2026-10-30 05:05 UTC"));
      expect(cells[2]).toHaveTextContent("2026-10-29");
      expect(cells[3]).toHaveTextContent(/^Never$/);
      expect(cells[4]).toHaveTextContent("0 open, 1 permanent");
    }
    const real = screen.getByRole("region", { name: "Meta Ads · Snap Notes" });
    expect(real).not.toHaveTextContent("Sample data");
    const [realRow] = within(real).getAllByRole("row").slice(1);
    if (realRow === undefined) throw new Error("no real row");
    const realCells = within(realRow).getAllByRole("cell");
    expect(realCells[1]?.querySelector("time")).not.toBeNull();
    expect(realCells[1]).toHaveTextContent("2026-10-30 05:05 UTC");
    expect(realCells[3]).toHaveTextContent("2026-10-31 05:00 UTC");
  });
});

describe("data page: a demo-only install (P24.96)", () => {
  function demoOnly(): FakeData {
    const server = new FakeData();
    server.connections = [
      {
        ...connection("conn-meta", "meta_ads", "Meta Ads demo", "p-snap"),
        demo: true,
        demo_data: true,
      },
    ];
    // the demo seeds its own ECB rates; no connection owns them (or the built-in one, demo false)
    server.streams = [
      stream("conn-meta", "meta_ads", "campaigns"),
      stream(null, "ecb_fx", "daily_rates"),
    ];
    server.tables = [
      catalogTable("core.ad_campaigns", {
        sources: ["meta_ads/campaigns"],
        last_pull: "2026-10-30T05:05:00Z",
      }),
      catalogTable("core.fx_rates", {
        sources: ["ecb_fx/daily_rates"],
        last_pull: "2026-10-30T05:05:00Z",
      }),
    ];
    server.outbound = [{ source: "ecb_fx", off_reason: "demo" }];
    return server;
  }

  it("Freshness labels the demo's ECB rates Sample data, never a last complete sync", async () => {
    renderPanel(demoOnly(), "/data?tab=freshness");
    const ecb = await screen.findByRole("region", { name: /^ecb_fx/ });
    await waitFor(() => {
      expect(ecb).toHaveTextContent("Sample data, never syncs");
    });
    const [row] = within(ecb).getAllByRole("row").slice(1);
    if (row === undefined) throw new Error("no ECB row");
    const cells = within(row).getAllByRole("cell");
    expect(cells[1]?.querySelector("time")).toBeNull();
    expect(cells[1]).toHaveTextContent(/^Sample data$/);
    expect(cells[3]).toHaveTextContent(/^Never$/);
  });

  it("the Data explorer says Sample data on demo tables, never Last sync", async () => {
    renderPanel(demoOnly(), "/data?table=core.fx_rates");
    const tree = await screen.findByRole("region", { name: "Tables" });
    await waitFor(() => {
      expect(entry(tree, "core.ad_campaigns")).toHaveTextContent("Sample data");
    });
    for (const name of ["core.ad_campaigns", "core.fx_rates"]) {
      expect(entry(tree, name)).not.toHaveTextContent("Last sync");
      expect(entry(tree, name).querySelector("time")).toBeNull();
    }
    const provenance = await screen.findByTestId("preview-provenance");
    expect(provenance).toHaveTextContent("Sample data, never syncs");
    expect(provenance).not.toHaveTextContent("Last sync");
    const notes = screen.getByRole("region", { name: "Column notes, scrollable" });
    await waitFor(() => {
      expect(notes).toHaveTextContent("Sample data, never syncs");
    });
    expect(notes).not.toHaveTextContent("Last sync");
  });

  it("a real install keeps Last sync", async () => {
    const server = demoOnly();
    server.connections = [connection("conn-meta", "meta_ads", "Meta Ads", "p-snap")];
    server.outbound = [{ source: "ecb_fx", off_reason: null }];
    renderPanel(server);
    const tree = await screen.findByRole("region", { name: "Tables" });
    await waitFor(() => {
      expect(entry(tree, "core.ad_campaigns")).toHaveTextContent("Last sync");
    });
  });
});

describe("data page: SQL tab", () => {
  it("runs read-only SQL in the chosen scope and shows why a query was refused", async () => {
    const server = new FakeData();
    renderPanel(server, "/data?tab=sql");
    await screen.findByRole("textbox", { name: "SQL" });
    // the scope lives in the URL (P20.05): the sidebar switcher shows it once the navigation landed (X-17)
    await chooseScope("Snap Notes");
    await waitFor(() => {
      expect(switcher()).toHaveAccessibleName(/^Project Snap Notes/);
    });
    fireEvent.change(screen.getByRole("textbox", { name: "SQL" }), {
      target: { value: "SELECT campaign_id, name FROM core.ad_campaigns" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Run query" }));
    const result = await screen.findByRole("table", { name: "Query result" });
    expect(result).toHaveTextContent("222");
    expect(result).toHaveTextContent("NULL");
    expect(server.requests.at(-1)).toMatchObject({
      method: "POST",
      path: "/api/data/sql",
      body: {
        project: "p-snap",
        sql: "SELECT campaign_id, name FROM core.ad_campaigns",
        max_rows: 200,
      },
    });

    fireEvent.change(screen.getByRole("textbox", { name: "SQL" }), {
      target: { value: "DELETE FROM core.ad_campaigns" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Run query" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "DELETE is not an allowed statement",
    );
    expect(screen.queryByRole("table", { name: "Query result" })).toBeNull();
  });

  it("keeps the draft, row limit and result while another tab is open (P20 review r1)", async () => {
    renderPanel(new FakeData(), "/data?tab=sql");
    await screen.findByRole("textbox", { name: "SQL" });
    fireEvent.change(screen.getByRole("textbox", { name: "SQL" }), {
      target: { value: "SELECT campaign_id, name FROM core.ad_campaigns" },
    });
    fireEvent.change(screen.getByLabelText("Max rows"), { target: { value: "50" } });
    fireEvent.click(screen.getByRole("button", { name: "Run query" }));
    await screen.findByRole("table", { name: "Query result" });

    fireEvent.mouseDown(screen.getByRole("tab", { name: "Tables" }), { button: 0 });
    await screen.findByRole("region", { name: "Tables" });
    expect(screen.queryByRole("textbox", { name: "SQL" })).toBeNull(); // hidden, not shown twice
    fireEvent.mouseDown(screen.getByRole("tab", { name: "Freshness" }), { button: 0 });
    await screen.findByRole("table", { name: /^Data feeds/ });
    fireEvent.mouseDown(screen.getByRole("tab", { name: "SQL" }), { button: 0 });

    expect(await screen.findByRole("textbox", { name: "SQL" })).toHaveValue(
      "SELECT campaign_id, name FROM core.ad_campaigns",
    );
    expect(screen.getByLabelText("Max rows")).toHaveValue(50);
    expect(screen.getByRole("table", { name: "Query result" })).toHaveTextContent("222");
  });

  it("shows no result of another project when the project changes on another tab (P20 review r2)", async () => {
    const server = new FakeData();
    renderPanel(server, "/data?tab=sql");
    await screen.findByRole("textbox", { name: "SQL" });
    fireEvent.change(screen.getByRole("textbox", { name: "SQL" }), {
      target: { value: "SELECT campaign_id, name FROM core.ad_campaigns" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Run query" }));
    await screen.findByRole("table", { name: "Query result" });
    expect(server.requests.at(-1)).toMatchObject({ body: { project: "portfolio" } });

    fireEvent.mouseDown(screen.getByRole("tab", { name: "Tables" }), { button: 0 });
    await screen.findByRole("region", { name: "Tables" });
    await chooseScope("Snap Notes");
    await waitFor(() => {
      expect(switcher()).toHaveAccessibleName(/^Project Snap Notes/);
    });
    fireEvent.mouseDown(screen.getByRole("tab", { name: "SQL" }), { button: 0 });

    // the draft stays; the portfolio result does not sit under the p-snap scope
    expect(await screen.findByRole("textbox", { name: "SQL" })).toHaveValue(
      "SELECT campaign_id, name FROM core.ad_campaigns",
    );
    expect(screen.queryByRole("table", { name: "Query result" })).toBeNull();
  });

  it("does not show a result that arrives after the project changed (P20 review r2)", async () => {
    const server = new FakeData();
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.sqlGate = gate;
    renderPanel(server, "/data?tab=sql");
    await screen.findByRole("textbox", { name: "SQL" });
    fireEvent.click(screen.getByRole("button", { name: "Run query" }));
    await chooseScope("Snap Notes");
    await waitFor(() => {
      expect(switcher()).toHaveAccessibleName(/^Project Snap Notes/);
    });
    release();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Run query" })).toBeEnabled();
    });
    expect(screen.queryByRole("table", { name: "Query result" })).toBeNull();
  });

  it("opens the SQL tab with the query a memory note's source gave (P19.03)", async () => {
    renderPanel(new FakeData(), "/data?sql=SELECT%201%20FROM%20core.projects");
    expect(await screen.findByRole("textbox", { name: "SQL" })).toHaveValue(
      "SELECT 1 FROM core.projects",
    );
    expect(activeTab()).toBe("SQL");
    cleanup();
    renderPanel(new FakeData(), "/data?tab=sql");
    expect(await screen.findByRole("textbox", { name: "SQL" })).toHaveValue(
      "SELECT * FROM core.projects",
    );
  });

  it("opens the SQL console on the project a memory note's source names (P19 review r1)", async () => {
    const server = new FakeData();
    renderPanel(server, "/data?sql=SELECT%201%20FROM%20core.projects&project=p-snap");
    await screen.findByRole("textbox", { name: "SQL" });
    expect(switcher()).toHaveAccessibleName(/^Project Snap Notes/);
    fireEvent.click(screen.getByRole("button", { name: "Run query" }));
    await waitFor(() => {
      expect(server.requests.at(-1)).toMatchObject({
        path: "/api/data/sql",
        body: { project: "p-snap", sql: "SELECT 1 FROM core.projects" },
      });
    });
  });
});

describe("data page: empty and navigation", () => {
  it("with a connected source, says its first sync hasn't finished instead of 'Connect a source' (P13.18)", async () => {
    const server = new FakeData();
    server.generation = null;
    server.connections = [
      connection("conn-rc", "revenuecat", "RevenueCat"),
      { ...connection("conn-x", "revenuecat", "Unsaved"), credential_set: false },
    ];
    renderPanel(server);
    await screen.findByText(
      "RevenueCat is connected. Its first sync hasn't finished yet; tables appear here when it does.",
    );
    expect(screen.getByRole("link", { name: "View sync status" })).toHaveAttribute(
      "href",
      "/connections/conn-rc",
    );
    expect(screen.queryByRole("link", { name: "Connect a source" })).toBeNull();
    expect(screen.queryByText(/Connect a source and MIA/)).toBeNull();
  });

  it("is linked from the sidebar (P13.04)", async () => {
    renderPanel(new FakeData(), "/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Data" })).toHaveAttribute("href", "/data");
  });
});

describe("data page accessibility (P2.10)", () => {
  it("has no critical or serious axe findings on every tab with a table open", async () => {
    renderPanel(new FakeData(), "/data?table=core.ad_campaigns");
    await screen.findByRole("list", { name: "Column notes" });
    await screen.findByRole("table", { name: "Preview of core.ad_campaigns" });
    await expectAccessible();
    cleanup();
    renderPanel(new FakeData(), "/data?tab=freshness");
    await screen.findByRole("table", { name: /^Data feeds/ });
    await expectAccessible();
    cleanup();
    renderPanel(new FakeData(), "/data?tab=sql");
    await screen.findByRole("textbox", { name: "SQL" });
    await expectAccessible();
  });
});

describe("data page: no connection claim before the connections load (P24.34)", () => {
  it("labels feeds and tables as connection not loaded when /api/connections fails", async () => {
    const server = new FakeData();
    server.connections = [connection("conn-meta", "meta_ads", "Meta Ads")];
    server.tables = [
      ...server.tables,
      catalogTable("core.store_reviews", { sources: ["app_store/reviews"], last_pull: null }),
    ];
    server.broken.add("/api/connections");
    renderPanel(server);
    const tree = await screen.findByRole("region", { name: "Tables" });
    const unconnected = entry(tree, "core.store_reviews");
    expect(unconnected).toHaveTextContent("Connection not loaded");
    expect(tree).not.toHaveTextContent("No source connected");
    cleanup();

    renderPanel(server, "/data?tab=freshness");
    const fresh = await screen.findByRole("region", {
      name: "Freshness by connection, scrollable",
    });
    expect(await within(fresh).findByText(/connection not loaded/)).toBeInTheDocument();
    expect(fresh).not.toHaveTextContent("no connection");
  });
});

/**
 * Fetch that rejects the first `times` requests to `path` with the browser's network TypeError (a
 * one-off abort such as net::ERR_NETWORK_CHANGED), and counts every request to that path.
 */
function abortFirst(server: FakeData, path: string, times: number) {
  const seen = { count: 0 };
  const inner = server.fetch;
  server.fetch = async (input: RequestInfo | URL) => {
    const request = input instanceof Request ? input : new Request(input);
    if (new URL(request.url).pathname === path) {
      seen.count += 1;
      if (seen.count <= times) throw new TypeError("Failed to fetch");
    }
    return inner(input);
  };
  return seen;
}

describe("data page: a one-off network abort is retried (P24.48)", () => {
  // GROWTH-09: Freshness showed 'Couldn't load' because the browser cancelled one request
  it("a freshness read rejected once by the network renders the feeds", async () => {
    const server = new FakeData();
    const seen = abortFirst(server, "/api/data/freshness", 1);
    renderPanel(server, "/data?tab=freshness");
    await screen.findByRole("table", { name: /^Data feeds/ });
    expect(seen.count).toBe(2);
    expect(screen.queryByText("Couldn't load freshness")).toBeNull();
    expect(document.body).not.toHaveTextContent("Failed to fetch");
  });

  it("an HTTP 500 shows the error after exactly one request", async () => {
    const server = new FakeData();
    server.broken.add("/api/data/freshness");
    const seen = abortFirst(server, "/api/data/freshness", 0);
    renderPanel(server, "/data?tab=freshness");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Couldn't load freshness");
    expect(alert).toHaveTextContent("the server failed");
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument();
    expect(within(alert).getByRole("link", { name: "Server logs (errors)" })).toHaveAttribute(
      "href",
      "/settings/logs?level=ERROR",
    );
    expect(alert).toHaveTextContent(/Failed at \d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC/);
    expect(alert.querySelector("time")).not.toBeNull();
    expect(seen.count).toBe(1);
  });
});
