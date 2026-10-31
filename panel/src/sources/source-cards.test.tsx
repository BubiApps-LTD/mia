// SPDX-License-Identifier: AGPL-3.0-only

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  type ConnectionTestResult,
  createApiClient,
  type DiscoveredPartInfo,
  type SourceCard,
} from "@/api/client";
import { ApiContext } from "@/api/context";
import { SourceCards } from "@/sources/source-cards";
import { expectAccessible } from "@/test/axe";

const GUIDE = "https://developers.example.com/docs/api-tokens";

function adsCard(connections: SourceCard["connections"] = []): SourceCard {
  return {
    source: "example_ads",
    display_name: "Example Ads",
    category: "ads",
    connection_level: "account",
    auth_type: "api_key",
    notice: "Example Ads accepts company accounts only.",
    guide: [
      { text: "Open the developer console and sign in.", url: "https://console.example.com/" },
      { text: "Create an API token with the ads_read permission.", url: null },
    ],
    guides: [GUIDE],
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
      {
        name: "region",
        title: "Region",
        description: "Where the account lives.",
        required: true,
        multiline: false,
        secret: false,
        options: ["eu", "us"],
      },
      {
        name: "key_file",
        title: "Key file",
        description: null,
        required: false,
        multiline: true,
        secret: true,
        options: null,
      },
    ],
    connections,
  };
}

/** An in-memory stand-in for the P2.06 source card API. */
class FakeSources {
  cards: SourceCard[] = [adsCard()];
  requests: { route: string; body: unknown }[] = [];
  test: ConnectionTestResult = {
    ok: false,
    message: null,
    error: {
      kind: "PermissionMissing",
      reason: "The credential works, but it lacks the permission ads_read.",
      fix_url: GUIDE,
    },
    status: "auth_error",
  };
  parts: DiscoveredPartInfo[] = [
    {
      selector_type: "ad_account",
      selector_value: "act_1",
      label: "Snap Notes ads",
      project_id: null,
      project_name: null,
    },
    {
      selector_type: "ad_account",
      selector_value: "act_2",
      label: "Run Club ads",
      project_id: "p-run",
      project_name: "Run Club",
    },
  ];

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const route = `${request.method} ${url.pathname}`;
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    this.requests.push({ route, body });
    switch (route) {
      case "GET /api/sources":
        expect(url.searchParams.get("project_id")).toBe("p-snap");
        return json(this.cards);
      case "POST /api/sources/example_ads/connections":
        this.cards = [
          adsCard([
            {
              connection_id: "conn-new",
              display_name: "Studio ads",
              level: "account",
              owner_project_id: null,
              status: "untested",
              credential_set: true,
            },
          ]),
        ];
        return json({ connection: { connection_id: "conn-new" } }, 201);
      case "POST /api/connections/conn-new/test":
        return json(this.test);
      case "POST /api/connections/conn-new/discover":
        return json({ ok: true, parts: this.parts, error: null });
      case "POST /api/projects/p-snap/bindings":
        return json({ project: { project_id: "p-snap", name: "Snap Notes" } }, 201);
      default:
        return json({ detail: `unexpected ${route}` }, 500);
    }
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderCards(fake: FakeSources) {
  const client = createApiClient({ baseUrl: "http://panel.test", fetch: fake.fetch });
  render(
    <ApiContext.Provider value={client}>
      <QueryClientProvider client={new QueryClient()}>
        <SourceCards projectId="p-snap" />
      </QueryClientProvider>
    </ApiContext.Provider>,
  );
}

function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole("button", { name }));
}

describe("source cards", () => {
  it("shows the guide, the notice and a form generated from the credential schema", async () => {
    renderCards(new FakeSources());
    const card = await screen.findByRole("article", { name: "Example Ads" });
    const ads = screen.getAllByRole("listitem").find((li) => li.contains(card));
    expect(within(ads as HTMLElement).getByRole("heading", { level: 2 })).toHaveTextContent("Ads");
    expect(within(card).getByText(/accepts company accounts only/)).toBeInTheDocument();
    const guide = within(card).getByRole("region", {
      name: "How to get the Example Ads credential",
    });
    expect(within(guide).getByRole("link", { name: /Open the console/ })).toHaveAttribute(
      "href",
      "https://console.example.com/",
    );
    expect(within(guide).getByText(/Create an API token/)).toBeInTheDocument();
    expect(within(guide).getByRole("link", { name: "Official setup guide" })).toHaveAttribute(
      "href",
      GUIDE,
    );
    expect(within(card).getByLabelText("API token")).toHaveAttribute("type", "password");
    const region = within(card).getByLabelText("Region");
    expect(region.tagName).toBe("SELECT");
    expect(
      within(region)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Choose…", "eu", "us"]);
    expect(region).toHaveAccessibleDescription("Where the account lives.");
    expect(within(card).getByLabelText("Key file (optional)").tagName).toBe("TEXTAREA");
  });

  it("asks for the required fields before saving", async () => {
    const fake = new FakeSources();
    renderCards(fake);
    await screen.findByRole("article", { name: "Example Ads" });
    click("Save the connection");
    expect(await screen.findByRole("alert")).toHaveTextContent("Fill in: API token, Region.");
    expect(fake.requests.filter((r) => r.route.startsWith("POST"))).toEqual([]);
  });

  it("saves a connection, shows a failed test with its fix link, discovers and marks a part", async () => {
    const fake = new FakeSources();
    renderCards(fake);
    await screen.findByRole("article", { name: "Example Ads" });
    fireEvent.change(screen.getByLabelText("Connection name"), { target: { value: "Studio ads" } });
    fireEvent.change(screen.getByLabelText("API token"), { target: { value: "tok-secret" } });
    fireEvent.change(screen.getByLabelText("Region"), { target: { value: "eu" } });
    click("Save the connection");
    await screen.findByRole("button", { name: "Test the connection" });
    expect(fake.requests.find((r) => r.route.startsWith("POST /api/sources"))?.body).toEqual({
      display_name: "Studio ads",
      values: { token: "tok-secret", region: "eu" },
    }); // an account-level connection belongs to no project
    expect(screen.queryByDisplayValue("tok-secret")).toBeNull();

    click("Test the connection");
    const failure = await screen.findByRole("alert");
    expect(failure).toHaveTextContent("lacks the permission ads_read");
    expect(within(failure).getByRole("link", { name: "How to fix this" })).toHaveAttribute(
      "href",
      GUIDE,
    );

    click("Discover accounts and apps");
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.textContent)).toEqual([
      "Snap Notes adsAd accountact_1Mark for this project",
      "Run Club adsAd accountact_2Run Club",
    ]);
    click("Mark Snap Notes ads for this project");
    expect(await within(table).findByText("This project")).toBeInTheDocument();
    expect(
      fake.requests.find((r) => r.route === "POST /api/projects/p-snap/bindings")?.body,
    ).toEqual({ connection_id: "conn-new", selector_type: "ad_account", selector_value: "act_1" });
  });

  it("offers an existing connection first and keeps a new one possible", async () => {
    const fake = new FakeSources();
    fake.cards = [
      adsCard([
        {
          connection_id: "conn-new",
          display_name: "Studio ads",
          level: "account",
          owner_project_id: null,
          status: "active",
          credential_set: true,
        },
      ]),
    ];
    fake.test = { ok: true, message: "Reached 2 ad accounts.", error: null, status: "active" };
    renderCards(fake);
    const select = await screen.findByLabelText("Connection");
    expect(select).toHaveValue("conn-new");
    click("Test the connection");
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Connection works. Reached 2 ad accounts.",
    );
    fireEvent.change(select, { target: { value: "" } });
    expect(screen.getByRole("form", { name: "Connect Example Ads" })).toBeInTheDocument();
  });

  it("lists every category even when no connector ships", async () => {
    const fake = new FakeSources();
    fake.cards = [];
    renderCards(fake);
    const list = await screen.findByRole("list", { name: "Source categories" });
    expect(
      within(list)
        .getAllByRole("heading", { level: 2 })
        .map((h) => h.textContent),
    ).toEqual(["Revenue", "Store", "Ads", "Analytics", "Ad revenue", "MMP"]);
    expect(within(list).getAllByText("No connector in this build yet.")).toHaveLength(6);
  });
});

describe("source cards accessibility (P2.10)", () => {
  it("has no critical or serious axe findings", async () => {
    renderCards(new FakeSources());
    await screen.findByRole("article", { name: "Example Ads" });
    await expectAccessible();
  });
});
