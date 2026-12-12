// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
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

/** An in-memory stand-in for the P2.08 Data API. */
class FakeData {
  requests: { method: string; path: string; query: string; body: unknown }[] = [];
  generation: number | null = 4;
  /** P13.18: saved connections (`/api/connections`); none by default. */
  connections: {
    connection_id: string;
    display_name: string;
    credential_set: boolean;
    sync: { activity: "idle" | "queued" | "running" };
  }[] = [];

  catalog(): DataCatalog {
    return {
      generation: this.generation,
      published_at: this.generation === null ? null : "2026-10-31T09:00:00Z",
      provenance: "provenance: catalog of warehouse generation 4",
      tables:
        this.generation === null
          ? []
          : [
              {
                table: "core.ad_campaigns",
                layer: "core",
                description: "Ad campaigns of the ad networks.",
                grain: "one row per campaign",
                sources: ["meta_ads/campaigns"],
                last_pull: "2026-10-30T05:05:00Z",
                restatement_window: null,
                in_generation: true,
              },
              {
                table: "raw.meta_ads__campaigns",
                layer: "raw",
                description: "Raw pull view of one source stream; undocumented.",
                grain: null,
                sources: [],
                last_pull: null,
                restatement_window: null,
                in_generation: true,
              },
            ],
      projects: [{ project_id: "p-snap", name: "Snap Notes" }],
    };
  }

  table(): TableDetail {
    return {
      provenance: "provenance: core.ad_campaigns (pulled 2026-10-30T05:05Z), 1 caveats",
      table: "core.ad_campaigns",
      description: "Ad campaigns of the ad networks.",
      grain: "one row per campaign",
      keys: ["platform", "campaign_id"],
      sources: ["meta_ads/campaigns"],
      join_recipes: [],
      pitfalls: ["A web traffic campaign has no project."],
      restatement_window: null,
      last_pull: "2026-10-30T05:05:00Z",
      columns: [
        {
          name: "campaign_id",
          type: "VARCHAR",
          description: "Campaign id as the network reports it.",
          unit: null,
          source_field: null,
          vendor_computed: false,
          additivity: null,
          pii_class: "none",
          mcp_exposure: "show",
          example: null,
        },
      ],
    };
  }

  rows(scope: string, rows: QueryRows["rows"], truncated = false): QueryRows {
    return {
      provenance: "provenance: core.ad_campaigns (pulled 2026-10-30T05:05Z)",
      scope,
      columns: ["campaign_id", "name"],
      rows,
      row_count: rows.length,
      truncated,
    };
  }

  freshness(scope: string): DataFreshness {
    return {
      provenance: "provenance: MIA project model and sync state (state.sqlite)",
      scope,
      streams: [
        {
          connection_id: "conn-meta",
          source: "meta_ads",
          stream: "campaigns",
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
        },
      ],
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

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    const scope = url.searchParams.get("project") ?? "portfolio";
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
    if (url.pathname === "/api/data/tables/core.ad_campaigns") return json(this.table());
    if (url.pathname === "/api/data/tables/core.ad_campaigns/preview") {
      return json(this.rows(scope, [["111", HOSTILE]], true));
    }
    if (url.pathname === "/api/data/freshness") return json(this.freshness(scope));
    if (url.pathname === "/api/data/sql" && request.method === "POST") {
      const query = body as { project: string; sql: string };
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
    if (url.pathname === "/api/setup") return json({ completed: true });
    return json({ detail: `unexpected ${request.method} ${url.pathname}` }, 500);
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(server: FakeData, path = "/data") {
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

describe("data page", () => {
  it("browses the catalog, a column dictionary and a project-scoped preview", async () => {
    const server = new FakeData();
    renderPanel(server);
    await screen.findByRole("heading", { level: 1, name: "Data explorer" });
    const tables = await screen.findByRole("list", { name: "Tables" });
    expect(within(tables).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText(/Published snapshot 4/)).toHaveTextContent(
      /· Oct 31(, 2026)?, 9:00 AM/,
    );

    fireEvent.change(screen.getByLabelText("Layer"), { target: { value: "raw" } });
    expect(within(tables).getAllByRole("listitem")).toHaveLength(1);
    fireEvent.change(screen.getByLabelText("Layer"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Search tables"), { target: { value: "campaigns of" } });
    expect(within(tables).getAllByRole("listitem")).toHaveLength(1);

    fireEvent.change(screen.getByLabelText("Project"), { target: { value: "p-snap" } });
    fireEvent.click(within(tables).getByRole("button", { name: "core.ad_campaigns" }));
    const dictionary = await screen.findByRole("table", { name: "Column dictionary" });
    expect(dictionary).toHaveTextContent("campaign_id");
    expect(dictionary).toHaveTextContent("Campaign id as the network reports it.");
    expect(screen.getByText("A web traffic campaign has no project.")).toBeInTheDocument();

    const preview = await screen.findByRole("table", { name: "Preview of core.ad_campaigns" });
    // source text is shown as plain text, never markup (S-08)
    expect(within(preview).getByText(HOSTILE)).toBeInTheDocument();
    expect(preview.querySelector("img")).toBeNull();
    expect(screen.getByText(/more rows exist/)).toBeInTheDocument();
    expect(server.requests.find((r) => r.path.endsWith("/preview"))?.query).toBe("?project=p-snap");
  });

  it("shows the freshness of every stream and the recorded gaps", async () => {
    renderPanel(new FakeData());
    const streams = await screen.findByRole("table", { name: "Data feeds" });
    expect(streams).toHaveTextContent("meta_ads/campaigns");
    // local time in the cell, the exact UTC time on hover (U-55)
    expect(streams).toHaveTextContent(/Oct 30(, 2026)?, 5:05 AM/);
    expect(within(streams).getAllByTitle("2026-10-30 05:05 UTC").length).toBeGreaterThan(0);
    expect(streams).toHaveTextContent("0 open, 1 permanent");
    const gaps = screen.getByRole("list", { name: "Gaps" });
    expect(gaps).toHaveTextContent("2026-09-20 · permanent · the source's retention window closed");
  });

  it("runs read-only SQL in the chosen scope and shows why a query was refused", async () => {
    const server = new FakeData();
    renderPanel(server);
    await screen.findByRole("list", { name: "Tables" });
    fireEvent.change(screen.getByLabelText("Project"), { target: { value: "p-snap" } });
    fireEvent.change(screen.getByLabelText("SQL"), {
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

    fireEvent.change(screen.getByLabelText("SQL"), {
      target: { value: "DELETE FROM core.ad_campaigns" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Run query" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "DELETE is not an allowed statement",
    );
    expect(screen.queryByRole("table", { name: "Query result" })).toBeNull();
  });

  it("opens the SQL console with the query a memory note's source gave (P19.03)", async () => {
    renderPanel(new FakeData(), "/data?sql=SELECT%201%20FROM%20core.projects");
    await screen.findByRole("list", { name: "Tables" });
    expect(screen.getByLabelText("SQL")).toHaveValue("SELECT 1 FROM core.projects");
    cleanup();
    renderPanel(new FakeData(), "/data");
    await screen.findByRole("list", { name: "Tables" });
    expect(screen.getByLabelText("SQL")).toHaveValue("SELECT * FROM core.projects");
  });

  it("opens the SQL console on the project a memory note's source names (P19 review r1)", async () => {
    const server = new FakeData();
    renderPanel(server, "/data?sql=SELECT%201%20FROM%20core.projects&project=p-snap");
    await screen.findByRole("list", { name: "Tables" });
    expect(screen.getByLabelText("Project")).toHaveValue("p-snap");
    fireEvent.click(screen.getByRole("button", { name: "Run query" }));
    await waitFor(() => {
      expect(server.requests.at(-1)).toMatchObject({
        path: "/api/data/sql",
        body: { project: "p-snap", sql: "SELECT 1 FROM core.projects" },
      });
    });
  });

  it("says when nothing has reached the warehouse yet", async () => {
    const server = new FakeData();
    server.generation = null;
    renderPanel(server);
    await screen.findByText(/No data yet\. Connect a source and MIA starts the first sync/);
    expect(screen.getByRole("link", { name: "Connect a source" })).toHaveAttribute(
      "href",
      "/connections",
    );
  });

  it("with a connected source, says its first sync hasn't finished instead of 'Connect a source' (P13.18)", async () => {
    const server = new FakeData();
    server.generation = null;
    server.connections = [
      {
        connection_id: "conn-rc",
        display_name: "RevenueCat",
        credential_set: true,
        sync: { activity: "queued" },
      },
      {
        connection_id: "conn-x",
        display_name: "Unsaved",
        credential_set: false,
        sync: { activity: "idle" },
      },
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

  it("shows identifiers in mono in compact tables (P13.12)", async () => {
    renderPanel(new FakeData());
    const tables = await screen.findByRole("list", { name: "Tables" });
    fireEvent.click(within(tables).getByRole("button", { name: "core.ad_campaigns" }));
    const dictionary = await screen.findByRole("table", { name: "Column dictionary" });
    expect(within(dictionary).getByText("campaign_id")).toHaveClass("font-mono");
    const preview = await screen.findByRole("table", { name: "Preview of core.ad_campaigns" });
    for (const header of within(preview).getAllByRole("columnheader")) {
      expect(header).toHaveClass("font-mono");
    }
    const streams = screen.getByRole("table", { name: "Data feeds" });
    expect(within(streams).getByText("meta_ads/campaigns")).toHaveClass("font-mono");
    // compact rows: no cell keeps the default padding of the kit table
    for (const cell of within(streams).getAllByRole("cell")) {
      expect(cell).toHaveClass("py-1");
    }
  });

  it("is linked from the sidebar (P13.04)", async () => {
    renderPanel(new FakeData(), "/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Data" })).toHaveAttribute("href", "/data");
  });
});

describe("data page accessibility (P2.10)", () => {
  it("has no critical or serious axe findings with a table open", async () => {
    renderPanel(new FakeData());
    const tables = await screen.findByRole("list", { name: "Tables" });
    await expectAccessible();
    fireEvent.click(within(tables).getByRole("button", { name: "core.ad_campaigns" }));
    await screen.findByRole("table", { name: "Column dictionary" });
    await screen.findByRole("table", { name: "Preview of core.ad_campaigns" });
    await expectAccessible();
  });
});
