// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  getCsrfToken,
  type McpCall,
  type McpTab,
  type McpTokenInfo,
  type OAuthClientInfo,
  type OAuthSection,
  setCsrfToken,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

const SECRET = "mia_issued_once_token_value";
const CLIENT_SECRET = "mia_cs_shown_once_client_secret";
const CIMD_ID = "https://claude.ai/oauth/mcp-oauth-client-metadata";

function token(overrides: Partial<McpTokenInfo>): McpTokenInfo {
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
    ...overrides,
  };
}

/** An in-memory stand-in for the P2.12 MCP tab API. */
class FakeMcp {
  requests: { method: string; path: string; body: unknown }[] = [];
  tokens: McpTokenInfo[] = [
    token({}),
    token({
      token_id: "tok_ci",
      name: "ci",
      scopes: ["read", "propose"],
      projects: ["p-snap"],
      user_level_tables: false,
    }),
  ];
  calls: McpCall[] = [
    {
      call_id: 2,
      called_at: "2026-10-31T09:02:00Z",
      token_id: "tok_ci",
      token_name: "ci",
      tool: "sql_query",
      arguments: '{"project": "p-snap", "sql": "SELECT <b>1</b>"}',
      duration_ms: 40,
      row_count: 1,
      error: null,
    },
    {
      call_id: 1,
      called_at: "2026-10-31T09:00:00Z",
      token_id: "tok_laptop",
      token_name: "laptop",
      tool: "projects_list",
      arguments: "{}",
      duration_ms: 12,
      row_count: null,
      error: "project p-run is outside this token",
    },
  ];

  dcr = false;
  clients: OAuthClientInfo[] = [
    {
      client_id: "mia_client_dyn",
      kind: "dynamic",
      name: "Dynamic <i>Agent</i>",
      redirect_uris: ["https://agent.example/cb"],
      confidential: false,
      created_at: "2026-10-31T07:00:00Z",
      revoked_at: null,
      active: true,
    },
  ];
  grants = [
    {
      grant_id: "g1",
      client_id: CIMD_ID,
      scopes: ["read" as const],
      created_at: "2026-10-31T08:00:00Z",
    },
  ];

  oauth(): OAuthSection {
    return {
      enabled: true,
      issuer: "https://mia.example",
      dcr_enabled: this.dcr,
      clients: this.clients,
      grants: this.grants,
    };
  }

  tab(): McpTab {
    return {
      endpoint: "http://127.0.0.1:8790/mcp",
      public_url: null,
      tokens: this.tokens,
      projects: [
        { project_id: "p-run", name: "Run Club" },
        { project_id: "p-snap", name: "Snap Notes" },
      ],
    };
  }

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    if (request.method !== "GET") {
      this.requests.push({ method: request.method, path: url.pathname, body });
    }
    if (url.pathname === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (url.pathname === "/api/mcp") return json(this.tab());
    if (url.pathname === "/api/mcp/oauth") return json(this.oauth());
    if (url.pathname === "/api/mcp/oauth/dcr" && request.method === "PUT") {
      this.dcr = (body as { enabled: boolean }).enabled;
      return json(this.oauth());
    }
    if (url.pathname === "/api/mcp/oauth/clients" && request.method === "POST") {
      const req = body as { name: string; redirect_uris: string[]; confidential: boolean };
      if (req.name === "bad") return json({ detail: "a redirect URI must be https" }, 422);
      const info: OAuthClientInfo = {
        client_id: "mia_client_new",
        kind: "registered",
        name: req.name,
        redirect_uris: req.redirect_uris,
        confidential: req.confidential,
        created_at: "2026-10-31T10:00:00Z",
        revoked_at: null,
        active: true,
      };
      this.clients = [...this.clients, info];
      return json({ client: info, client_secret: req.confidential ? CLIENT_SECRET : null }, 201);
    }
    const revokeClient = /^\/api\/mcp\/oauth\/clients\/([^/]+)\/revoke$/.exec(url.pathname);
    if (revokeClient !== null && request.method === "POST") {
      this.clients = this.clients.map((c) =>
        c.client_id === revokeClient[1]
          ? { ...c, active: false, revoked_at: "2026-10-31T11:00:00Z" }
          : c,
      );
      return json(this.oauth());
    }
    const revokeGrant = /^\/api\/mcp\/oauth\/grants\/([^/]+)\/revoke$/.exec(url.pathname);
    if (revokeGrant !== null && request.method === "POST") {
      this.grants = this.grants.filter((g) => g.grant_id !== revokeGrant[1]);
      return json(this.oauth());
    }
    if (url.pathname === "/api/mcp/calls") {
      const only = url.searchParams.get("token_id");
      return json({
        calls: only === null ? this.calls : this.calls.filter((c) => c.token_id === only),
        limit: 50,
      });
    }
    if (url.pathname === "/api/mcp/tokens" && request.method === "POST") {
      const req = body as {
        name: string;
        scopes: ("read" | "propose")[];
        projects: string[] | null;
      };
      if (req.name === "taken") return json({ detail: "unknown project(s): p-gone" }, 422);
      const info = token({
        token_id: "tok_new",
        name: req.name,
        scopes: req.scopes,
        projects: req.projects,
      });
      this.tokens = [...this.tokens, info];
      return json(
        {
          info,
          token: SECRET,
          endpoint: "http://127.0.0.1:8790/mcp",
          public_url: null,
          snippets: {
            claude_code: `claude mcp add --transport http mia http://127.0.0.1:8790/mcp --header 'Authorization: Bearer ${SECRET}'`,
            cursor: "# .cursor/mcp.json",
            codex: "# ~/.codex/config.toml",
            gemini_cli: "# .gemini/settings.json",
          },
        },
        201,
      );
    }
    const revoke = /^\/api\/mcp\/tokens\/([^/]+)\/revoke$/.exec(url.pathname);
    if (revoke !== null && request.method === "POST") {
      this.tokens = this.tokens.map((t) =>
        t.token_id === revoke[1] ? { ...t, active: false, revoked_at: "2026-10-31T10:00:00Z" } : t,
      );
      return json(this.tab());
    }
    if (url.pathname === "/api/projects") return json([]);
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

function renderPanel(server: FakeMcp, path = "/agents") {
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

describe("MCP tab", () => {
  it("shows the endpoint and lists the tokens without the token itself", async () => {
    renderPanel(new FakeMcp());
    await screen.findByRole("heading", { level: 1, name: "MCP" });
    expect(await screen.findByText("http://127.0.0.1:8790/mcp")).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Tokens" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("laptop");
    expect(rows[0]).toHaveTextContent("ProjectsAll projects");
    expect(rows[0]).toHaveTextContent("TablesEvery table");
    expect(rows[1]).toHaveTextContent("Scopesread, propose");
    expect(rows[1]).toHaveTextContent("ProjectsSnap Notes");
    expect(rows[1]).toHaveTextContent("user-level tables refused");
    expect(document.body).not.toHaveTextContent(SECRET);
  });

  it("creates a token for selected projects and shows it once with the client snippets", async () => {
    const server = new FakeMcp();
    renderPanel(server);
    const name = await screen.findByLabelText("Token name");
    fireEvent.click(screen.getByRole("button", { name: "Create a token" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Give the token a name");

    fireEvent.change(name, { target: { value: "cursor" } });
    fireEvent.click(screen.getByLabelText(/^Propose/));
    fireEvent.click(screen.getByLabelText("Selected projects only"));
    fireEvent.click(screen.getByRole("button", { name: "Create a token" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose at least one project");
    const projects = screen.getByRole("list", { name: "Projects this token may read" });
    fireEvent.click(within(projects).getByLabelText("Run Club"));
    fireEvent.click(screen.getByRole("button", { name: "Create a token" }));

    await screen.findByText(/shown only now/);
    expect(screen.getByRole("region", { name: "Token configuration" })).toHaveTextContent(SECRET);
    for (const label of ["Claude Code", "Cursor", "Codex", "Gemini CLI"]) {
      expect(screen.getByRole("heading", { level: 4, name: label })).toBeInTheDocument();
    }
    expect(server.requests).toEqual([
      {
        method: "POST",
        path: "/api/mcp/tokens",
        body: {
          name: "cursor",
          scopes: ["read", "propose"],
          projects: ["p-run"],
          user_level_tables: true,
        },
      },
    ]);
    const list = await screen.findByRole("list", { name: "Tokens" });
    await within(list).findByText("cursor");

    fireEvent.click(screen.getByRole("button", { name: "Done, hide the token" }));
    expect(document.body).not.toHaveTextContent(SECRET);
    expect(screen.getByLabelText("Token name")).toBeInTheDocument();
  });

  it("shows why a token was refused", async () => {
    renderPanel(new FakeMcp());
    fireEvent.change(await screen.findByLabelText("Token name"), { target: { value: "taken" } });
    fireEvent.click(screen.getByRole("button", { name: "Create a token" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("unknown project(s): p-gone");
  });

  it("revokes a token", async () => {
    const server = new FakeMcp();
    renderPanel(server);
    const list = await screen.findByRole("list", { name: "Tokens" });
    fireEvent.click(within(list).getByRole("button", { name: "Revoke laptop" }));
    const row = within(list).getAllByRole("listitem")[0] as HTMLElement;
    await within(row).findByText("Revoked 2026-10-31 10:00 UTC");
    expect(within(row).queryByRole("button", { name: "Revoke laptop" })).toBeNull();
    expect(server.requests).toEqual([
      { method: "POST", path: "/api/mcp/tokens/tok_laptop/revoke", body: null },
    ]);
  });

  it("lists the recent calls newest first and filters them by token", async () => {
    renderPanel(new FakeMcp());
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("2026-10-31 09:02 UTC");
    expect(rows[0]).toHaveTextContent("sql_query");
    // untrusted argument text is shown as text, never as markup (S-08)
    expect(rows[0]).toHaveTextContent('"sql": "SELECT <b>1</b>"');
    expect(within(table).queryByText("1", { selector: "b" })).toBeNull();
    expect(rows[1]).toHaveTextContent("project p-run is outside this token");

    fireEvent.change(screen.getByLabelText("Token"), { target: { value: "tok_laptop" } });
    await within(screen.getByRole("table")).findByText("projects_list");
    await expect.poll(() => within(screen.getByRole("table")).getAllByRole("row").length).toBe(2);
  });

  it("is linked from the Projects page", async () => {
    renderPanel(new FakeMcp(), "/");
    const nav = await screen.findByRole("navigation", { name: "Panel sections" });
    expect(within(nav).getByRole("link", { name: "MCP" })).toHaveAttribute("href", "/agents");
  });
});

describe("MCP tab OAuth section (P10.02)", () => {
  it("lists registered clients as text and the connected clients", async () => {
    renderPanel(new FakeMcp());
    const clients = await screen.findByRole("list", { name: "Registered clients" });
    const row = within(clients).getAllByRole("listitem")[0] as HTMLElement;
    // a dynamic client's name is untrusted text: shown as text, never as markup
    expect(row).toHaveTextContent("Dynamic <i>Agent</i>");
    expect(row).toHaveTextContent("registered by DCR");
    expect(row).toHaveTextContent("Public (PKCE only)");
    const grants = screen.getByRole("list", { name: "Connected clients" });
    expect(grants).toHaveTextContent(CIMD_ID);
    expect(screen.getByText(/OAuth is on at https:\/\/mia.example/)).toBeInTheDocument();
  });

  it("registers a confidential client and shows its secret once", async () => {
    const server = new FakeMcp();
    renderPanel(server);
    fireEvent.click(await screen.findByRole("button", { name: "Register the client" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Give the client a name");
    fireEvent.change(screen.getByLabelText("Client name"), { target: { value: "Claude" } });
    fireEvent.click(screen.getByRole("button", { name: "Register the client" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("redirect URIs");
    fireEvent.change(screen.getByLabelText("Redirect URIs"), {
      target: { value: "https://claude.ai/api/mcp/auth_callback\n\n" },
    });
    fireEvent.click(screen.getByLabelText(/^Confidential client/));
    fireEvent.click(screen.getByRole("button", { name: "Register the client" }));
    await screen.findByText(/client secret is shown only now/);
    expect(screen.getByRole("region", { name: "Client secret configuration" })).toHaveTextContent(
      CLIENT_SECRET,
    );
    expect(screen.getByRole("region", { name: "Client ID configuration" })).toHaveTextContent(
      "mia_client_new",
    );
    expect(server.requests).toEqual([
      {
        method: "POST",
        path: "/api/mcp/oauth/clients",
        body: {
          name: "Claude",
          redirect_uris: ["https://claude.ai/api/mcp/auth_callback"],
          confidential: true,
        },
      },
    ]);
    fireEvent.click(screen.getByRole("button", { name: "Done, hide the client details" }));
    expect(document.body).not.toHaveTextContent(CLIENT_SECRET);
  });

  it("shows why a client was refused", async () => {
    renderPanel(new FakeMcp());
    fireEvent.change(await screen.findByLabelText("Client name"), { target: { value: "bad" } });
    fireEvent.change(screen.getByLabelText("Redirect URIs"), {
      target: { value: "http://evil.example/cb" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Register the client" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("a redirect URI must be https");
  });

  it("revokes a client and a connection, and switches DCR", async () => {
    const server = new FakeMcp();
    renderPanel(server);
    const clients = await screen.findByRole("list", { name: "Registered clients" });
    fireEvent.click(
      within(clients).getByRole("button", { name: "Revoke the client Dynamic <i>Agent</i>" }),
    );
    await within(clients).findByText("Revoked 2026-10-31 11:00 UTC");
    fireEvent.click(screen.getByRole("button", { name: `Revoke the access of ${CIMD_ID}` }));
    await screen.findByText("No client has access.");
    const dcr = screen.getByLabelText(/Allow Dynamic Client Registration/);
    expect(dcr).not.toBeChecked();
    fireEvent.click(dcr);
    await waitFor(() => {
      expect(screen.getByLabelText(/Allow Dynamic Client Registration/)).toBeChecked();
    });
    expect(server.requests).toEqual([
      { method: "POST", path: "/api/mcp/oauth/clients/mia_client_dyn/revoke", body: null },
      { method: "POST", path: "/api/mcp/oauth/grants/g1/revoke", body: null },
      { method: "PUT", path: "/api/mcp/oauth/dcr", body: { enabled: true } },
    ]);
  });
});

describe("MCP tab accessibility (P2.10)", () => {
  it("has no critical or serious axe findings", async () => {
    renderPanel(new FakeMcp());
    await screen.findByRole("table");
    await expectAccessible();
  });

  it("has no critical or serious axe findings with a client secret shown", async () => {
    renderPanel(new FakeMcp());
    fireEvent.change(await screen.findByLabelText("Client name"), { target: { value: "x" } });
    fireEvent.change(screen.getByLabelText("Redirect URIs"), {
      target: { value: "https://x.example/cb" },
    });
    fireEvent.click(screen.getByLabelText(/^Confidential client/));
    fireEvent.click(screen.getByRole("button", { name: "Register the client" }));
    await screen.findByText(/client secret is shown only now/);
    await expectAccessible();
  });

  it("has no critical or serious axe findings with a token shown", async () => {
    renderPanel(new FakeMcp());
    fireEvent.change(await screen.findByLabelText("Token name"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "Create a token" }));
    await screen.findByText(/shown only now/);
    await expectAccessible();
  });
});
