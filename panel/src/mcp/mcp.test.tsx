// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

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
import {
  clientSteps,
  defaultTokenName,
  hasPlaceholder,
  handOverPrompt,
  lastCallText,
  placeFor,
  placesFor,
  shellQuote,
  TOKEN_PLACEHOLDER,
  TRY_ASKING,
} from "@/mcp/clients";
import { TERMINAL_CLASS } from "@/mcp/connect-tab";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

const SECRET = "mia_issued_once_token_value";
const CLIENT_SECRET = "mia_cs_shown_once_client_secret";
const CIMD_ID = "https://claude.ai/oauth/mcp-oauth-client-metadata";
const LOCAL = "http://127.0.0.1:8790/mcp";
const SETUP_SCOPES: McpTokenInfo["scopes"] = ["read", "sync", "memory", "configure", "secrets"];
/** The presets of `GET /api/mcp` (`mia.mcp.tokens.TOKEN_PRESETS`). */
const PRESETS: McpTab["presets"] = [
  { id: "analyst", label: "Analyst", scopes: ["read", "sync", "memory"] },
  { id: "setup", label: "Set up MIA with my agent", scopes: SETUP_SCOPES },
];

/** A FakeMcp with a public HTTPS address, so OAuth is on and remote agents can connect. */
function remoteServer(): FakeMcp {
  const server = new FakeMcp();
  server.publicUrl = "https://mia.example";
  return server;
}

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
    kind: "token",
    expires_at: null,
    last_call_at: null,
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
  publicUrl: string | null = null;
  /** What GET /api/setup answers; P24.83 swaps in a finished demo install. */
  setup: unknown = { completed: true };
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
      enabled: this.publicUrl !== null,
      issuer: this.publicUrl,
      dcr_enabled: this.dcr,
      clients: this.clients,
      grants: this.grants,
    };
  }

  tab(): McpTab {
    return {
      endpoint: this.publicUrl === null ? LOCAL : `${this.publicUrl}/mcp`,
      public_url: this.publicUrl,
      tokens: this.tokens,
      projects: [
        { project_id: "p-run", name: "Run Club" },
        { project_id: "p-snap", name: "Snap Notes" },
      ],
      presets: PRESETS,
      default_preset: "setup",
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
      const others = url.searchParams.get("without_local_agent") === "true";
      const helper = (id: string | null) =>
        id === "setup" ||
        (id ?? "").startsWith("hlp_") ||
        this.tokens.some((t) => t.kind === "helper" && t.token_id === id);
      return json({
        calls: this.calls
          .filter((c) => (only === null || c.token_id === only) && !(others && helper(c.token_id)))
          .slice(0, 50),
        limit: 50,
      });
    }
    if (url.pathname === "/api/mcp/tokens" && request.method === "POST") {
      const req = body as {
        name: string;
        scopes: McpTokenInfo["scopes"];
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
    if (url.pathname === "/api/setup") return json(this.setup);
    return json({ detail: `unexpected ${request.method} ${url.pathname}` }, 500);
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/**
 * Renders the panel at `path`. P24.94: the Agents page preselects no client, so on its Connect tab this
 * picks `pick` first (Claude Desktop, the client these tests were written against); null picks nothing.
 */
async function renderPanel(
  server: FakeMcp,
  path = "/agents",
  pick: string | null = "Claude Desktop",
) {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  const result = render(<App router={createAppRouter({ initialPath: path })} client={client} />);
  const connectTab = path === "/agents" || path.startsWith("/agents?section=connect");
  if (pick !== null && connectTab) await choose(pick);
  return result;
}

let copied: string[] = [];

beforeEach(() => {
  setCsrfToken(null);
  copied = [];
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: {
      writeText: vi.fn((text: string) => {
        copied.push(text);
        return Promise.resolve();
      }),
    },
  });
});

/** Radix tabs switch on a primary mouse down. */
async function openTab(name: string) {
  fireEvent.mouseDown(await screen.findByRole("tab", { name }), { button: 0 });
}

async function openAdvanced() {
  fireEvent.click(await screen.findByText("Advanced: register an OAuth client manually"));
}

/** The place and client choices of the connect flow are radio groups (P13.21). */
async function choose(name: string) {
  fireEvent.click(await screen.findByRole("radio", { name: new RegExp(`^${name}`) }));
}

/** From the default preset to Read data only: untick the other four (switches the form to Custom). */
function onlyRead() {
  const permissions = screen.getByRole("group", { name: "Permissions" });
  for (const label of [
    /^Request syncs/,
    /^Write project memory/,
    /^Change setup/,
    /^Send you a MIA page/,
  ])
    fireEvent.click(within(permissions).getByLabelText(label));
}

async function createToken(name: string) {
  const field = await screen.findByLabelText("Token name");
  fireEvent.change(field, { target: { value: name } });
  fireEvent.click(screen.getByRole("button", { name: "Create token" }));
  await screen.findByText("Copy this token now. You can't view it again.");
}

describe("Agents page (P13.11)", () => {
  // Regression (P25.16): the API returned the VS Code `code --add-mcp` line but the Connect tab had no
  // VS Code client, so after setup the line the quick start promises could not be copied anywhere.
  it("offers VS Code and fills its code --add-mcp line with the new token (P25.16)", async () => {
    await renderPanel(new FakeMcp());
    await choose("VS Code");
    expect(screen.getByLabelText("Token name")).toHaveValue("VS Code on this computer");
    const steps = await screen.findByRole("list", { name: "VS Code steps" });
    expect(within(steps).getByRole("region", { name: "VS Code command" })).toHaveTextContent(
      TOKEN_PLACEHOLDER,
    );
    expect(screen.getByRole("button", { name: "Copy VS Code command" })).toBeDisabled();

    await createToken("editor");
    const command =
      `code --add-mcp '{"name":"mia","type":"http","url":"http://127.0.0.1:8790/mcp",` +
      `"headers":{"Authorization":"Bearer ${SECRET}"}}'`;
    expect(screen.getByRole("region", { name: "VS Code command" })).toHaveTextContent(command);
    fireEvent.click(screen.getByRole("button", { name: "Copy VS Code command" }));
    await waitFor(() => {
      expect(copied).toEqual([command]);
    });
    // the argument is one shell word holding the server JSON the backend's `client_snippets` sends
    const arg = command.slice("code --add-mcp '".length, -1);
    expect(JSON.parse(arg)).toEqual({
      name: "mia",
      type: "http",
      url: LOCAL,
      headers: { Authorization: `Bearer ${SECRET}` },
    });
  });

  it("quotes a VS Code argument that holds a single quote, like shlex.quote (P25.16)", () => {
    const text =
      clientSteps("vscode", { endpoint: "https://mia.example/it's/mcp", token: "mia_t" })[0]
        ?.code?.[0]?.text ?? "";
    expect(text.startsWith("code --add-mcp '")).toBe(true);
    expect(text).toContain(`it'"'"'s`);
    expect(placeFor("vscode", null)).toBe("server");
    expect(placeFor("vscode", "https://mia.example")).toBe("remote");
  });

  it("has the two tabs and opens on Connect your agent", async () => {
    await renderPanel(new FakeMcp());
    // P24.06 (ADR-0060): the page carries the sidebar's label
    await screen.findByRole("heading", { level: 1, name: "Agents & access" });
    const tabs = within(await screen.findByRole("tablist", { name: "Agents sections" }));
    expect(tabs.getAllByRole("tab").map((t) => t.textContent)).toEqual([
      "Connect your agent",
      "Access tokens",
    ]);
    expect(tabs.getByRole("tab", { name: "Connect your agent" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });
});

describe("Agent connection starts with the client; the place follows it (P13.21, P20.04)", () => {
  it("asks for the client first, in the order client, place, token, steps", async () => {
    await renderPanel(new FakeMcp());
    const headings = await screen.findAllByRole("heading", { level: 2 });
    expect(headings.map((h) => h.textContent)).toEqual([
      "1. Pick your client",
      "2. Where does it run?",
      "3. Create an access token",
      "4. Set up Claude Desktop",
      "Hand over to your agent",
      "Try asking",
    ]);
    // without a public address Claude Desktop runs on the computer MIA runs on
    expect(screen.getByRole("radio", { name: /^On this computer/ })).toBeChecked();
    const clients = screen.getByRole("group", { name: "Client" });
    expect(
      within(clients)
        .getAllByRole("radio")
        .map((r) => r.parentElement?.textContent),
    ).toEqual(["Claude Desktop", "Claude Code", "Codex", "ChatGPT", "Cursor", "VS Code", "Other"]);
  });

  // P24.94 (second clean-install walk): the picker opened on Claude Desktop, and its "Check the connection"
  // said "Last call … · Local agent" for a client the owner never set up.
  it("preselects no client on the Agents page; the steps follow the owner's pick (P24.94)", async () => {
    await renderPanel(new FakeMcp(), "/agents", null);
    const clients = await screen.findByRole("group", { name: "Client" });
    for (const radio of within(clients).getAllByRole("radio")) expect(radio).not.toBeChecked();
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "1. Pick your client",
      "Try asking",
    ]);
    expect(
      screen.getByText("Pick the client you want to connect; its steps follow here."),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Token name")).toBeNull();
    await choose("Claude Code");
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "1. Pick your client",
      "2. Where does it run?",
      "3. Create an access token",
      "4. Set up Claude Code",
      "Hand over to your agent",
      "Try asking",
    ]);
  });

  it("checks the connection without the local agent's calls, then by the new token alone (P24.94)", async () => {
    const server = new FakeMcp();
    server.tokens = [
      ...server.tokens,
      token({ token_id: "tok_helper", name: "Local agent", kind: "helper" }),
    ];
    server.calls = [
      {
        call_id: 3,
        called_at: "2026-10-31T09:10:00Z",
        token_id: "tok_helper",
        token_name: "Local agent",
        tool: "setup_status",
        arguments: "{}",
        duration_ms: 5,
        row_count: null,
        error: null,
      },
      ...server.calls,
    ];
    await renderPanel(server, "/agents", "Claude Code");
    const steps = await screen.findByRole("list", { name: "Claude Code steps" });
    const last = await within(steps).findByText(/^Last call /);
    expect(last).toHaveTextContent(/^Last call .* · ci$/);
    expect(steps).not.toHaveTextContent("Local agent");
    await createToken("laptop 3");
    const after = screen.getByRole("list", { name: "Claude Code steps" });
    expect(await within(after).findByText("Waiting for first call…")).toBeInTheDocument();
    expect(after).not.toHaveTextContent(/Last call/);
  });

  it("does not count swept helper tokens or setup calls, however many there are (P24.97)", async () => {
    const server = new FakeMcp();
    const [ci] = server.calls.filter((c) => c.token_name === "ci");
    if (ci === undefined) throw new Error("the fixture has a call of the ci token");
    const local = Array.from({ length: 60 }, (_, n) => ({
      ...ci,
      call_id: 100 + n,
      token_id: n % 2 === 0 ? "setup" : "hlp_0123456789abcdef",
      token_name: null,
    }));
    server.calls = local;
    const { unmount } = await renderPanel(server, "/agents", "Claude Code");
    const steps = await screen.findByRole("list", { name: "Claude Code steps" });
    expect(await within(steps).findByText("Waiting for first call…")).toBeInTheDocument();
    unmount();
    server.calls = [...local, ci]; // the other client's call is the 61st
    await renderPanel(server, "/agents", "Claude Code");
    const again = await screen.findByRole("list", { name: "Claude Code steps" });
    expect(await within(again).findByText(/^Last call .* · ci$/)).toBeInTheDocument();
  });

  // Regression (P20.04, X-26): the first screen paired Claude Desktop with "On this server" and showed an
  // orange warning that contradicted the default.
  it("shows no warning on its first render without a public address", async () => {
    await renderPanel(new FakeMcp());
    await screen.findByLabelText("Token name");
    expect(screen.queryByRole("note")).toBeNull();
    expect(screen.queryByText(/public HTTPS address first/)).toBeNull();
    expect(screen.queryByText(/usually runs on your own computer/)).toBeNull();
  });

  it("asks for the public HTTPS address only when the chosen place needs it (V-02)", async () => {
    await renderPanel(new FakeMcp());
    await choose("On another computer");
    expect(
      screen.getByText(
        "Your agent runs on another computer, so MIA needs a public HTTPS address first.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Set up remote access" })).toHaveAttribute(
      "href",
      "/settings/general",
    );
    // nothing that cannot work: no token form and no steps, but the client can still be changed
    expect(screen.getByRole("group", { name: "Client" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Token name")).toBeNull();
    await choose("On this computer");
    expect(await screen.findByLabelText("Token name")).toBeInTheDocument();
    expect(screen.queryByText(/public HTTPS address first/)).toBeNull();
    // ChatGPT connects from the internet: the place follows it, and the address is asked for
    await choose("ChatGPT");
    expect(screen.getByRole("radio", { name: /^On another computer/ })).toBeChecked();
    expect(screen.queryByRole("radio", { name: /^On this computer/ })).toBeNull();
    expect(screen.getByText(/public HTTPS address first/)).toBeInTheDocument();
    // back to a token client: the place follows again and the warning goes
    await choose("Claude Code");
    expect(screen.getByRole("radio", { name: /^On this computer/ })).toBeChecked();
    expect(screen.queryByText(/public HTTPS address first/)).toBeNull();
  });

  it("infers the place from the client and the public address", () => {
    expect(placeFor("claude_desktop", null)).toBe("server");
    expect(placeFor("cursor", null)).toBe("server");
    expect(placeFor("claude_desktop", "https://mia.example")).toBe("remote");
    expect(placeFor("cursor", "https://mia.example")).toBe("remote");
    expect(placeFor("claude_code", "https://mia.example")).toBe("server");
    expect(placeFor("other", null)).toBe("server");
    expect(placeFor("chatgpt", null)).toBe("remote");
    expect(placesFor("chatgpt").map((p) => p.id)).toEqual(["remote"]);
    expect(placesFor("claude_desktop").map((p) => p.id)).toEqual(["server", "remote"]);
  });

  it("defaults to another computer with a public address and offers ChatGPT without a token", async () => {
    await renderPanel(remoteServer());
    expect(await screen.findByRole("radio", { name: /^On another computer/ })).toBeChecked();
    expect(screen.getByLabelText("Token name")).toHaveValue("Claude Desktop on another computer");
    await choose("ChatGPT");
    expect(screen.queryByLabelText("Token name")).toBeNull();
    expect(
      screen.getByText("ChatGPT signs in to MIA with your panel password instead of a token."),
    ).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "ChatGPT connector URL" })).toHaveTextContent(
      "https://mia.example/mcp",
    );
    expect(screen.getByRole("button", { name: "Copy ChatGPT connector URL" })).toBeEnabled();
  });

  it("names the token after the client and the place (U-28)", async () => {
    await renderPanel(new FakeMcp());
    expect(await screen.findByLabelText("Token name")).toHaveValue(
      "Claude Desktop on this computer",
    );
    await choose("Cursor");
    expect(screen.getByLabelText("Token name")).toHaveValue("Cursor on this computer");
  });

  it("disables Copy on any block that still holds the placeholder, then fills the token in (V-07)", async () => {
    const server = new FakeMcp();
    await renderPanel(server);
    await choose("Claude Code");
    expect(screen.getByRole("region", { name: "Claude Code command" })).toHaveTextContent(
      TOKEN_PLACEHOLDER,
    );
    const copy = screen.getByRole("button", { name: "Copy Claude Code command" });
    expect(copy).toBeDisabled();
    expect(copy).toHaveAccessibleDescription("Create a token above first.");
    // a block without the placeholder stays copyable
    expect(screen.getByRole("button", { name: "Copy Claude Code check command" })).toBeEnabled();

    await createToken("laptop 2");
    expect(server.requests[0]?.body).toEqual({
      name: "laptop 2",
      scopes: SETUP_SCOPES,
      projects: null,
      user_level_tables: true,
      expires_in_days: 90,
    });
    const command =
      "claude mcp add --transport http mia http://127.0.0.1:8790/mcp --header " +
      `'Authorization: Bearer ${SECRET}'`;
    expect(screen.getByRole("region", { name: "Claude Code command" })).toHaveTextContent(command);
    expect(screen.getByRole("region", { name: "Your new token" })).toHaveTextContent(SECRET);
    expect(screen.queryByText("Create a token above first.")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Copy Claude Code command" }));
    await waitFor(() => {
      expect(copied).toEqual([command]);
    });
    fireEvent.click(screen.getByRole("button", { name: "Copy Claude Code check command" }));
    await waitFor(() => {
      expect(copied[1]).toBe("/mcp");
    });
    expect(screen.getByText("Claude Code command copied")).toHaveAttribute("role", "status");
    for (const text of copied) expect(text.trimStart().startsWith("$")).toBe(false);

    // Claude Desktop takes the token as an install setting
    await choose("Claude Desktop");
    expect(screen.getByRole("region", { name: "MIA MCP token" })).toHaveTextContent(SECRET);
    expect(screen.getByRole("region", { name: "MIA MCP URL" })).toHaveTextContent(LOCAL);

    // the new token shows up under Access tokens without the secret (U-08)
    await openTab("Access tokens");
    const list = await screen.findByRole("list", { name: "Tokens" });
    await within(list).findByText("laptop 2");
    expect(list).not.toHaveTextContent(SECRET);

    await openTab("Connect your agent");
    fireEvent.click(screen.getByRole("button", { name: "Done, hide the token" }));
    expect(document.body).not.toHaveTextContent(SECRET);
    expect(screen.getByLabelText("Token name")).toBeInTheDocument();
  });

  it("shows the endpoint once, inside the chosen client's steps (V-26)", async () => {
    await renderPanel(new FakeMcp());
    await screen.findByLabelText("Token name");
    expect(screen.queryByRole("region", { name: "MCP endpoint" })).toBeNull();
    const withEndpoint = screen
      .getAllByRole("region")
      .filter((r) => r.tagName === "PRE" && r.textContent.includes(LOCAL));
    expect(withEndpoint.map((r) => r.getAttribute("aria-label"))).toEqual(["MIA MCP URL"]);
    await choose("Other");
    expect(
      screen
        .getAllByRole("region")
        .filter((r) => r.tagName === "PRE" && r.textContent === LOCAL)
        .map((r) => r.getAttribute("aria-label")),
    ).toEqual(["MCP server URL"]);
  });

  it("downloads the Claude Desktop extension from the panel; the command line is optional (V-02)", async () => {
    await renderPanel(new FakeMcp());
    const steps = await screen.findByRole("list", { name: "Claude Desktop steps" });
    const download = within(steps).getByRole("link", { name: "Download mia.mcpb" });
    expect(download).toHaveAttribute("href", "/api/mcp/bundle");
    expect(download).toHaveAttribute("download", "mia.mcpb");
    // the docker command is only under a closed disclosure, never a numbered step
    const summary = within(steps).getByText("Prefer the command line?");
    expect(summary.closest("details")).not.toHaveAttribute("open");
    expect(
      within(steps)
        .getAllByRole("heading", { level: 3 })
        .map((h) => h.textContent),
    ).toEqual([
      // P13.28 (R-18): lettered under "4. Set up Claude Desktop", never a second 1, 2, 3
      "4a. Download MIA extension",
      "4b. Install it in Claude Desktop",
      "4c. Check the connection",
    ]);
    expect(
      clientSteps("claude_desktop", { endpoint: LOCAL, token: null })[0]?.code,
    ).toBeUndefined();
  });

  it("says Waiting for first call… until the call log has one, then Last call N min ago", async () => {
    const server = new FakeMcp();
    server.calls = [];
    await renderPanel(server);
    await choose("Claude Code");
    expect(await screen.findByText("Waiting for first call…")).toBeInTheDocument();
    expect(lastCallText(null)).toBe("Waiting for first call…");
    const now = new Date("2026-10-31T09:14:30Z");
    expect(lastCallText("2026-10-31T09:02:00Z", now)).toBe("Last call 12 min ago");
    expect(lastCallText("2026-10-31T09:14:10Z", now)).toBe("Last call just now");
    expect(lastCallText("2026-10-01T09:14:10Z", now)).toBe("Last call on 2026-10-01");
  });

  it("shows the newest call from the existing call log on the check step", async () => {
    await renderPanel(new FakeMcp());
    await choose("Cursor");
    const steps = await screen.findByRole("list", { name: "Cursor steps" });
    const last = await within(steps).findByText(/^Last call /);
    expect(last).toHaveTextContent(/^Last call .* · ci$/);
    expect(last.closest("[role=status]")).not.toBeNull();
  });

  it("offers ChatGPT only for another computer and names tokens per place", () => {
    expect(placesFor("chatgpt").map((p) => p.id)).not.toContain("server");
    expect(defaultTokenName("claude_code", "server")).toBe("Claude Code on this computer");
    expect(defaultTokenName("cursor", "remote")).toBe("Cursor on another computer");
    expect(hasPlaceholder(`Bearer ${TOKEN_PLACEHOLDER}`)).toBe(true);
    expect(hasPlaceholder("Bearer mia_t")).toBe(false);
  });

  it("gives every client numbered steps ending in a check step, with copy text free of prompts", () => {
    const ctx = { endpoint: "https://mia.example/mcp", token: "mia_t" };
    for (const client of [
      "claude_desktop",
      "claude_code",
      "codex",
      "chatgpt",
      "cursor",
      "vscode",
      "other",
    ] as const) {
      const steps = clientSteps(client, ctx);
      expect(steps.at(-1)?.check).toBe(true);
      for (const code of steps.flatMap((s) => s.code ?? [])) {
        expect(code.text.startsWith("$")).toBe(false);
        expect(code.text.startsWith("#")).toBe(false);
      }
    }
    expect(clientSteps("claude_code", ctx).at(-1)?.text).toContain(
      "run /mcp and see mia connected",
    );
    expect(JSON.parse(clientSteps("cursor", ctx)[0]?.code?.[0]?.text ?? "")).toEqual({
      mcpServers: { mia: { url: ctx.endpoint, headers: { Authorization: "Bearer mia_t" } } },
    });
    expect(JSON.stringify(clientSteps("chatgpt", ctx))).not.toContain("mia_t");
    expect(shellQuote("a b'c")).toBe(`'a b'"'"'c'`);
    expect(shellQuote("https://mia.example/mcp")).toBe("https://mia.example/mcp");
  });

  it("puts the try-asking prompts under the line that MIA stores and the agent computes (U-01)", async () => {
    await renderPanel(new FakeMcp());
    const heading = await screen.findByRole("heading", { level: 2, name: "Try asking" });
    const section = heading.closest("section") as HTMLElement;
    expect(section).toHaveTextContent("MIA stores the data; your agent does the math.");
    expect(within(section).getAllByRole("listitem").length).toBeGreaterThanOrEqual(3);
  });

  // P24.83: a demo user's first try must be answerable from the demo data, so a finished demo install lists
  // the demo's starter questions (GET /api/setup, one source in mia.demo.questions) instead of TRY_ASKING.
  it("lists only the demo's starter questions on a finished demo install (P24.83)", async () => {
    const server = new FakeMcp();
    const questions = [
      "Why is Quill Harbor earning less than my other apps?",
      "Why is Quill Harbor earning less than my other apps, with this app's token?",
      "What's my ROAS by country and platform for Pebble Tiles over the last ninety days?",
      "Which Pebble Tiles campaign should I pause?",
      "Why did Habit Loop's refunds jump in March?",
      "How did Habit Loop do last week?",
    ];
    server.setup = {
      completed: true,
      mode: "demo",
      demo: { status: "done", error: null },
      starter_questions: questions.map((text, i) => ({
        text,
        needs: i === 0 ? "all_projects" : "project",
      })),
    };
    await renderPanel(server);
    const list = await screen.findByRole("list", { name: "Try asking" });
    await waitFor(() => {
      expect(
        within(list)
          .getAllByRole("listitem")
          .map((li) => li.textContent),
      ).toEqual(questions);
    });
    expect(list).not.toHaveTextContent("list the newest one- and two-star App Store reviews");
  });

  it("keeps the general questions on a connect install (P24.83)", async () => {
    const server = new FakeMcp();
    server.setup = {
      completed: true,
      mode: "connect",
      demo: { status: "idle", error: null },
      starter_questions: [],
    };
    await renderPanel(server);
    const list = await screen.findByRole("list", { name: "Try asking" });
    await waitFor(() => {
      expect(
        within(list)
          .getAllByRole("listitem")
          .map((li) => li.textContent),
      ).toEqual([...TRY_ASKING]);
    });
  });

  it("renders terminal blocks in the foreground-on-muted pair and wraps long lines", async () => {
    await renderPanel(new FakeMcp());
    await choose("Claude Code");
    const block = await screen.findByRole("region", { name: "Claude Code command" });
    // the rendered-contrast e2e holds foreground on muted to AA in both themes
    expect(block.className).toContain(TERMINAL_CLASS);
    expect(TERMINAL_CLASS).toContain("bg-muted");
    expect(TERMINAL_CLASS).toContain("text-foreground");
    expect(TERMINAL_CLASS).toContain("whitespace-pre-wrap");
    // P24.63: a command wraps at spaces and separators, never inside a word, and never scrolls sideways
    expect(TERMINAL_CLASS).not.toContain("break-all");
    expect(TERMINAL_CLASS).not.toContain("overflow-x-auto");
    expect(block).toHaveClass("break-words");
    expect(block).toHaveAttribute("data-copy-snippet", "command");
    expect(block).toHaveAttribute("tabindex", "0");
  });
});

describe("Agents page tokens and calls", () => {
  it("lists the tokens without the token itself", async () => {
    await renderPanel(new FakeMcp());
    await openTab("Access tokens");
    const list = await screen.findByRole("list", { name: "Tokens" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("laptop");
    expect(rows[0]).toHaveTextContent("ProjectsAll projects");
    expect(rows[0]).toHaveTextContent("TablesEvery table");
    expect(rows[1]).toHaveTextContent("PermissionsRead data, Suggest ad changes");
    expect(rows[1]).toHaveTextContent("ProjectsSnap Notes");
    expect(rows[1]).toHaveTextContent("user-level tables refused");
    expect(document.body).not.toHaveTextContent(SECRET);
  });

  it("folds header helper tokens under the Local agent entry as its sessions (P21.03, P24.80)", async () => {
    const fake = new FakeMcp();
    fake.tokens.push(
      token({
        token_id: "hlp_helper_live",
        name: "agent-header",
        scopes: ["configure", "secrets"],
        kind: "helper",
        expires_at: "2026-10-30T20:00:00Z",
      }),
      token({
        token_id: "hlp_helper_old",
        name: "agent-header",
        scopes: ["configure", "secrets"],
        kind: "helper",
        expires_at: "2026-10-29T20:00:00Z",
        active: false,
      }),
    );
    await renderPanel(fake);
    await openTab("Access tokens");
    const own = await screen.findByRole("list", { name: "Tokens" });
    expect(within(own).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByRole("heading", { name: "Tokens (2)" })).toBeInTheDocument();
    expect(screen.getByTestId("local-agent-sessions")).toHaveTextContent("Sessions: 1 live");
    const helpers = screen.getByRole("list", { name: "Session tokens" });
    expect(helpers.closest("details")).not.toHaveAttribute("open");
    expect(helpers.closest("details")).toHaveTextContent("Show the 2 session tokens");
    const rows = within(helpers).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("hlp_helper_live");
    expect(rows[0]).toHaveTextContent("StatusActive");
    expect(rows[0]).toHaveTextContent("Expires");
    expect(rows[1]).toHaveTextContent("StatusExpired");
    // only the live helper token can still be revoked
    expect(within(helpers).getAllByRole("button", { name: /Revoke/ })).toHaveLength(1);
  });

  it("shows 50 helper tokens as one Local agent entry with the grant's last call (P24.80)", async () => {
    const fake = new FakeMcp();
    fake.tokens.push(
      token({
        token_id: "grant_local",
        name: "Local agent (agent-header)",
        kind: "grant",
        scopes: ["read", "sync", "memory"],
        last_call_at: "2026-12-21T14:05:00Z",
      }),
      ...Array.from({ length: 50 }, (_, n) =>
        token({
          token_id: `hlp_${String(n).padStart(16, "0")}`,
          name: "agent-header",
          scopes: ["read", "sync", "memory"],
          kind: "helper",
          expires_at: "2027-01-01T00:00:00Z",
        }),
      ),
    );
    await renderPanel(fake);
    await openTab("Access tokens");
    const grant = await screen.findByRole("list", { name: "Local agent access" });
    expect(within(grant).getAllByRole("listitem")).toHaveLength(1);
    expect(grant).toHaveTextContent("2026-12-21");
    expect(screen.getByTestId("local-agent-sessions")).toHaveTextContent("Sessions: 50 live");
    expect(screen.queryByText(/Header helper tokens/)).not.toBeInTheDocument();
    const sessions = screen.getByRole("list", { name: "Session tokens" });
    expect(within(sessions).getAllByRole("listitem")).toHaveLength(50);
    const details = sessions.closest("details");
    expect(details).not.toBeNull();
    expect(details).not.toHaveAttribute("open");
    expect(details).toHaveTextContent("Show the 50 session tokens");
    // every helper row sits inside the collapsed details, none outside it
    for (const row of within(sessions).getAllByRole("listitem")) {
      expect(details?.contains(row)).toBe(true);
    }
  });

  // P24.59 (OPS-16): the Local agent section always renders, so an install without the grant says that
  // agent-header makes no token instead of hiding the section.
  it("always lists the local agent's access, allowed or not (P24.59)", async () => {
    const none = new FakeMcp();
    const { unmount } = await renderPanel(none);
    await openTab("Access tokens");
    expect(await screen.findByRole("heading", { name: "Local agent" })).toBeInTheDocument();
    expect(
      screen.getByText(/^Not allowed: docker exec mia agent-header makes no token/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Allow the agent on this machine" }));
    expect(await screen.findByRole("button", { name: "Allow this agent" })).toBeInTheDocument();
    unmount();

    const allowed = new FakeMcp();
    allowed.tokens.push(
      token({ token_id: "grant_local", name: "Local agent (agent-header)", kind: "grant" }),
    );
    await renderPanel(allowed);
    await openTab("Access tokens");
    const grants = await screen.findByRole("list", { name: "Local agent access" });
    expect(within(grants).getAllByRole("listitem")[0]).toHaveTextContent("grant_local");
    expect(
      screen.getByText("Used by whoever runs docker exec mia agent-header on this host."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/^Not allowed:/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Allow the agent on this machine" })).toBeNull();
  });

  it("lists the local agent grant with its scopes and Revoke, which asks first (P21.08)", async () => {
    const server = new FakeMcp();
    server.tokens.push(
      token({
        token_id: "grant_local",
        name: "Local agent (agent-header)",
        scopes: ["read", "memory", "configure"],
        projects: ["p-snap"],
        kind: "grant",
      }),
    );
    await renderPanel(server);
    await openTab("Access tokens");
    const own = await screen.findByRole("list", { name: "Tokens" });
    expect(within(own).queryByText("Local agent (agent-header)")).toBeNull();
    const grants = screen.getByRole("list", { name: "Local agent access" });
    const [row] = within(grants).getAllByRole("listitem");
    expect(row).toHaveTextContent("grant_local");
    expect(row).toHaveTextContent("PermissionsRead data, Write project memory, Change setup");
    expect(row).toHaveTextContent("ProjectsSnap Notes");
    fireEvent.click(
      within(grants).getByRole("button", { name: "Revoke Local agent (agent-header)" }),
    );
    const dialog = await screen.findByRole("alertdialog", {
      name: "Revoke Local agent (agent-header)?",
    });
    expect(dialog).toHaveTextContent("agent-header stops making tokens for it");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(server.requests).toEqual([]);
    fireEvent.click(
      within(grants).getByRole("button", { name: "Revoke Local agent (agent-header)" }),
    );
    fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", {
        name: "Revoke access",
      }),
    );
    await waitFor(() => {
      expect(server.requests).toEqual([
        { method: "POST", path: "/api/mcp/tokens/grant_local/revoke", body: null },
      ]);
    });
  });

  it("creates a token for selected projects with validation", async () => {
    const server = new FakeMcp();
    await renderPanel(server);
    const name = await screen.findByLabelText("Token name");
    fireEvent.change(name, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Give the token a name");

    fireEvent.change(name, { target: { value: "cursor" } });
    onlyRead();
    fireEvent.click(screen.getByLabelText(/^Suggest ad changes/));
    fireEvent.click(screen.getByLabelText("Selected projects only"));
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose at least one project");
    const projects = screen.getByRole("list", { name: "Projects this token may read" });
    fireEvent.click(within(projects).getByLabelText("Run Club"));
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await screen.findByText("Copy this token now. You can't view it again.");
    expect(server.requests).toEqual([
      {
        method: "POST",
        path: "/api/mcp/tokens",
        body: {
          name: "cursor",
          scopes: ["read", "propose"],
          projects: ["p-run"],
          user_level_tables: true,
          expires_in_days: 90,
        },
      },
    ]);
  });

  it("offers a sync-only permission (ADR-0039, P11.58)", async () => {
    const server = new FakeMcp();
    await renderPanel(server);
    fireEvent.change(await screen.findByLabelText("Token name"), { target: { value: "agent" } });
    const permissions = screen.getByRole("group", { name: "Permissions" });
    expect(within(permissions).getAllByRole("checkbox")).toHaveLength(7); // memory: P18.12
    onlyRead();
    fireEvent.click(within(permissions).getByLabelText(/^Read data/));
    fireEvent.click(within(permissions).getByLabelText(/^Request syncs/));
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await screen.findByText("Copy this token now. You can't view it again.");
    expect(server.requests).toEqual([
      {
        method: "POST",
        path: "/api/mcp/tokens",
        body: {
          name: "agent",
          scopes: ["sync"],
          projects: null,
          user_level_tables: true,
          expires_in_days: 90,
        },
      },
    ]);
  });

  it("offers the configure, secrets and admin permissions (ADR-0045, P16.06)", async () => {
    const server = new FakeMcp();
    await renderPanel(server);
    fireEvent.change(await screen.findByLabelText("Token name"), { target: { value: "setup" } });
    const permissions = screen.getByRole("group", { name: "Permissions" });
    onlyRead();
    fireEvent.click(within(permissions).getByLabelText(/^Read data/));
    fireEvent.click(within(permissions).getByLabelText(/^Manage agent tokens/));
    fireEvent.click(within(permissions).getByLabelText(/^Change setup/));
    fireEvent.click(within(permissions).getByLabelText(/^Send you a MIA page/));
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await screen.findByText("Copy this token now. You can't view it again.");
    expect(server.requests).toEqual([
      {
        method: "POST",
        path: "/api/mcp/tokens",
        body: {
          name: "setup",
          scopes: ["configure", "secrets", "admin"],
          projects: null,
          user_level_tables: true,
          expires_in_days: 90,
        },
      },
    ]);
  });

  it("offers the memory permission after Suggest ad changes (ADR-0051, P18.12)", async () => {
    const server = new FakeMcp();
    await renderPanel(server);
    fireEvent.change(await screen.findByLabelText("Token name"), { target: { value: "notes" } });
    const permissions = screen.getByRole("group", { name: "Permissions" });
    onlyRead();
    const labels = within(permissions)
      .getAllByRole("checkbox")
      .map((box) => box.closest("label")?.textContent ?? "");
    expect(labels.findIndex((l) => l.startsWith("Write project memory notes"))).toBe(
      labels.findIndex((l) => l.startsWith("Suggest ad changes")) + 1,
    );
    fireEvent.click(within(permissions).getByLabelText(/^Write project memory notes/));
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await screen.findByText("Copy this token now. You can't view it again.");
    expect(server.requests).toEqual([
      {
        method: "POST",
        path: "/api/mcp/tokens",
        body: {
          name: "notes",
          scopes: ["read", "memory"],
          projects: null,
          user_level_tables: true,
          expires_in_days: 90,
        },
      },
    ]);
  });

  it("opens on the Set up MIA preset with its five permissions ticked (P20.04, X-25)", async () => {
    const server = new FakeMcp();
    await renderPanel(server);
    await screen.findByLabelText("Token name");
    const presets = screen.getByRole("group", { name: "What the agent may do" });
    expect(
      within(presets)
        .getAllByRole("radio")
        .map((r) => r.closest("label")?.querySelector(".font-medium")?.textContent),
    ).toEqual(["Analyst", "Set up MIA with my agent", "Custom"]);
    expect(within(presets).getByRole("radio", { name: /^Set up MIA with my agent/ })).toBeChecked();
    // each card lists its permissions in plain words, never tool names
    expect(within(presets).getByRole("radio", { name: /^Analyst/ })).toHaveAccessibleDescription(
      "Read data, Request syncs, Write project memory",
    );
    const permissions = screen.getByRole("group", { name: "Permissions" });
    const ticked = () =>
      within(permissions)
        .getAllByRole("checkbox")
        .filter((box) => (box as HTMLInputElement).checked)
        .map((box) => box.closest("label")?.textContent.split(":")[0]);
    expect(ticked()).toEqual([
      "Read data",
      "Request syncs",
      "Write project memory notes. Changes to confirmed notes wait for your approval. Needs Read data.",
      "Change setup",
      "Send you a MIA page to type a source key. The agent never sees the key.",
    ]);
    // Analyst ticks three
    await choose("Analyst");
    expect(ticked()).toHaveLength(3);
    expect(within(permissions).getByLabelText(/^Change setup/)).not.toBeChecked();
    // unticking one switches to Custom
    await choose("Set up MIA with my agent");
    fireEvent.click(within(permissions).getByLabelText(/^Change setup/));
    expect(within(presets).getByRole("radio", { name: /^Custom/ })).toBeChecked();
    // unticking all is refused before any request
    for (const box of within(permissions).getAllByRole("checkbox"))
      if ((box as HTMLInputElement).checked) fireEvent.click(box);
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose at least one permission.");
    expect(server.requests).toEqual([]);
    // the defaults create a token that can set MIA up
    await choose("Set up MIA with my agent");
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await screen.findByText("Copy this token now. You can't view it again.");
    expect(server.requests).toEqual([
      {
        method: "POST",
        path: "/api/mcp/tokens",
        body: {
          name: "Claude Desktop on this computer",
          scopes: SETUP_SCOPES,
          projects: null,
          user_level_tables: true,
          expires_in_days: 90,
        },
      },
    ]);
  });

  it("shows why a token was refused", async () => {
    await renderPanel(new FakeMcp());
    fireEvent.change(await screen.findByLabelText("Token name"), { target: { value: "taken" } });
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("unknown project(s): p-gone");
  });

  it("revokes a token", async () => {
    const server = new FakeMcp();
    await renderPanel(server);
    await openTab("Access tokens");
    const list = await screen.findByRole("list", { name: "Tokens" });
    // revoking asks first; Cancel sends nothing (P20.04)
    fireEvent.click(within(list).getByRole("button", { name: "Revoke laptop" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Revoke laptop?" });
    expect(dialog).toHaveTextContent("stops working at its next call");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(server.requests).toEqual([]);
    fireEvent.click(within(list).getByRole("button", { name: "Revoke laptop" }));
    fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Revoke token" }),
    );
    const row = within(list).getAllByRole("listitem")[0] as HTMLElement;
    await waitFor(() => {
      expect(row).toHaveTextContent("Revoked 2026-10-31 10:00 UTC");
    });
    expect(within(row).queryByRole("button", { name: "Revoke laptop" })).toBeNull();
    expect(server.requests).toEqual([
      { method: "POST", path: "/api/mcp/tokens/tok_laptop/revoke", body: null },
    ]);
  });

  // P24.06 (ADR-0060, X-22): the raw Recent calls tab is gone; what agents did is the Activity page
  it("leaves the calls to the Activity page instead of a calls tab", async () => {
    await renderPanel(new FakeMcp());
    await openTab("Access tokens");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Activity" })).toHaveAttribute(
      "href",
      "/activity",
    );
    expect(screen.queryByRole("tab", { name: "Recent calls" })).toBeNull();
    // page sections are underline tabs (V-20)
    expect(screen.getByRole("tablist", { name: "Agents sections" })).toHaveAttribute(
      "data-variant",
      "line",
    );
  });

  it("is linked from the sidebar (P13.04)", async () => {
    await renderPanel(new FakeMcp(), "/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Agents & access" })).toHaveAttribute(
      "href",
      "/agents",
    );
  });
});

describe("Agents & access: expiry, last call, revoke, hand-over (P24.06)", () => {
  const TOKEN_SHAPE = /mia_[A-Za-z0-9_-]{20,}/;

  it("shows each token's expiry and last call from real data, and no PROPOSED label", async () => {
    const server = new FakeMcp();
    server.tokens = [
      token({ token_id: "tok_quiet", name: "never used" }),
      token({
        token_id: "tok_busy",
        name: "Агент 東京 build",
        expires_at: "2027-03-09T00:00:00Z",
        last_call_at: "2026-12-21T14:05:00Z",
      }),
      token({
        token_id: "tok_gone",
        name: "short lived",
        expires_at: "2026-12-01T00:00:00Z",
        active: false,
      }),
      token({
        token_id: "tok_old",
        name: "old laptop",
        active: false,
        revoked_at: "2026-12-02T10:16:00Z",
        last_call_at: "2026-12-02T09:00:00Z",
      }),
    ];
    await renderPanel(server);
    await openTab("Access tokens");
    const rows = within(await screen.findByRole("list", { name: "Tokens" })).getAllByRole(
      "listitem",
    );
    expect(rows[0]).toHaveTextContent("Last callNo calls yet");
    expect(rows[0]).toHaveTextContent("ExpiresNever");
    // a non-Latin token name renders whole
    expect(rows[1]).toHaveTextContent("Агент 東京 build");
    expect(rows[1]).toHaveTextContent("Last call2026-12-21 14:05 UTC");
    expect(rows[1]).toHaveTextContent("Expires2027-03-09 00:00 UTC");
    // an expired token is listed as expired, not active, and cannot be revoked again
    expect(rows[2]).toHaveTextContent("StatusExpired 2026-12-01 00:00 UTC");
    expect(within(rows[2] as HTMLElement).queryByRole("button", { name: /Revoke/ })).toBeNull();
    // a revoked token keeps its last call
    expect(rows[3]).toHaveTextContent("StatusRevoked 2026-12-02 10:16 UTC");
    expect(rows[3]).toHaveTextContent("Last call2026-12-02 09:00 UTC");
    // P24.22: the UTC time on screen, the reader's own time on hover
    expect(
      within(rows[3] as HTMLElement).getAllByTitle("Your time: 2026-12-02 09:00 GMT"),
    ).toHaveLength(1);
    expect(document.body).not.toHaveTextContent("PROPOSED");
    expect(document.body.textContent).not.toMatch(TOKEN_SHAPE);
  });

  it("asks before revoking, names the last call and the clients that stop, Cancel focused", async () => {
    const server = new FakeMcp();
    server.tokens = [
      token({ last_call_at: "2026-12-20T18:34:00Z" }),
      token({ token_id: "tok_new", name: "fresh" }),
    ];
    await renderPanel(server);
    await openTab("Access tokens");
    const list = await screen.findByRole("list", { name: "Tokens" });
    fireEvent.click(within(list).getByRole("button", { name: "Revoke laptop" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Revoke laptop?" });
    expect(dialog).toHaveTextContent("Last call 2026-12-20 18:34 UTC.");
    expect(dialog).toHaveTextContent(
      "Every client set up with this token stops working at its next call",
    );
    expect(dialog).toHaveTextContent("This cannot be undone");
    await waitFor(() => {
      expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
    });
    // Escape cancels and sends nothing
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(server.requests).toEqual([]);
    // a token never used says so
    fireEvent.click(within(list).getByRole("button", { name: "Revoke fresh" }));
    expect(await screen.findByRole("alertdialog", { name: "Revoke fresh?" })).toHaveTextContent(
      "No calls yet.",
    );
  });

  it("opens the create form on Set up MIA with my agent", async () => {
    await renderPanel(new FakeMcp());
    await screen.findByLabelText("Token name");
    const presets = screen.getByRole("group", { name: "What the agent may do" });
    expect(within(presets).getByRole("radio", { name: /^Set up MIA with my agent/ })).toBeChecked();
  });

  it("copies a hand-over prompt that names the MCP URL and the client, never a token", async () => {
    const server = remoteServer();
    await renderPanel(server);
    await screen.findByLabelText("Token name");
    await choose("Codex");
    await createToken("ci box");
    fireEvent.click(screen.getByRole("button", { name: "Copy hand-over prompt" }));
    await waitFor(() => {
      expect(copied).toHaveLength(1);
    });
    const prompt = copied[0] ?? "";
    expect(prompt).toContain("https://mia.example/mcp");
    expect(prompt).toContain("Client: Codex");
    expect(prompt).not.toContain(SECRET);
    expect(prompt).not.toMatch(TOKEN_SHAPE);
    expect(handOverPrompt("chatgpt", "https://mia.example/mcp")).toContain("Client: ChatGPT");
    for (const client of [
      "claude_desktop",
      "claude_code",
      "codex",
      "cursor",
      "vscode",
      "other",
    ] as const)
      expect(handOverPrompt(client, LOCAL)).not.toMatch(/mia_/);
  });
});

describe("Token expiry from the create form (P24.42, P24.60)", () => {
  it("starts on In 90 days and sends 90; Never stays a choice and sends none (P24.60)", async () => {
    // P24.60 (OPS-03, owner decision a): replaces the P24.42 "Never by default" expectation
    const server = new FakeMcp();
    await renderPanel(server);
    fireEvent.change(await screen.findByLabelText("Token name"), { target: { value: "quarter" } });
    onlyRead();
    const expires = screen.getByLabelText("Expires");
    expect(expires).toHaveValue("90");
    expect(within(expires).getByRole("option", { name: "In 90 days" })).toHaveProperty(
      "selected",
      true,
    );
    expect(
      within(expires)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Never", "In 7 days", "In 30 days", "In 90 days", "In 1 year"]);
    expect(
      screen.getByText("A token that expires stops working on that date; make a new one then."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await screen.findByText("Copy this token now. You can't view it again.");
    expect(server.requests).toEqual([
      {
        method: "POST",
        path: "/api/mcp/tokens",
        body: {
          name: "quarter",
          scopes: ["read"],
          projects: null,
          user_level_tables: true,
          expires_in_days: 90,
        },
      },
    ]);
  });

  it("sends nothing for Never", async () => {
    const server = new FakeMcp();
    await renderPanel(server);
    fireEvent.change(await screen.findByLabelText("Token name"), { target: { value: "forever" } });
    onlyRead();
    fireEvent.change(screen.getByLabelText("Expires"), { target: { value: "never" } });
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await screen.findByText("Copy this token now. You can't view it again.");
    expect(server.requests).toEqual([
      {
        method: "POST",
        path: "/api/mcp/tokens",
        body: { name: "forever", scopes: ["read"], projects: null, user_level_tables: true },
      },
    ]);
  });

  it("sends expires_in_days for a chosen expiry", async () => {
    const server = new FakeMcp();
    await renderPanel(server);
    fireEvent.change(await screen.findByLabelText("Token name"), { target: { value: "month" } });
    onlyRead();
    const expires = screen.getByLabelText("Expires");
    fireEvent.change(expires, { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Create token" }));
    await screen.findByText("Copy this token now. You can't view it again.");
    expect(server.requests).toEqual([
      {
        method: "POST",
        path: "/api/mcp/tokens",
        body: {
          name: "month",
          scopes: ["read"],
          projects: null,
          user_level_tables: true,
          expires_in_days: 30,
        },
      },
    ]);
  });

  it("marks an active token that never expires, and no grant or helper row (P24.60)", async () => {
    const server = new FakeMcp();
    server.tokens = [
      token({ token_id: "tok_forever", name: "forever" }),
      token({ token_id: "tok_dated", name: "dated", expires_at: "2027-06-01T00:00:00Z" }),
      token({
        token_id: "tok_gone",
        name: "gone",
        active: false,
        revoked_at: "2026-12-02T10:16:00Z",
      }),
      token({ token_id: "tok_grant", name: "local agent", kind: "grant" }),
      token({
        token_id: "tok_helper",
        name: "helper",
        kind: "helper",
        expires_at: "2027-01-01T00:00:00Z",
      }),
    ];
    await renderPanel(server);
    await openTab("Access tokens");
    const rows = within(await screen.findByRole("list", { name: "Tokens" })).getAllByRole(
      "listitem",
    );
    expect(rows[0]).toHaveTextContent("ExpiresNeverNever expires");
    expect(within(rows[0] as HTMLElement).getByText("Never expires")).toHaveAttribute(
      "data-never-expires",
    );
    expect(rows[1]).not.toHaveTextContent("Never expires");
    expect(rows[2]).not.toHaveTextContent("Never expires");
    const grant = await screen.findByRole("list", { name: "Local agent access" });
    expect(grant).toHaveTextContent("ExpiresNever");
    expect(grant).not.toHaveTextContent("Never expires");
    expect(screen.getByRole("list", { name: "Session tokens" })).not.toHaveTextContent(
      "Never expires",
    );
    expect(document.querySelectorAll("[data-never-expires]")).toHaveLength(1);
  });

  it("lists a token expiring within 30 days with how many days are left", async () => {
    const server = new FakeMcp();
    const now = Date.now();
    server.tokens = [
      token({
        token_id: "tok_soon",
        name: "soon",
        expires_at: new Date(now + 5 * 86_400_000).toISOString().replace(/\.\d{3}Z$/, "Z"),
      }),
      token({
        token_id: "tok_later",
        name: "later",
        expires_at: new Date(now + 90 * 86_400_000).toISOString().replace(/\.\d{3}Z$/, "Z"),
      }),
      token({ token_id: "tok_never", name: "never" }),
    ];
    await renderPanel(server);
    await openTab("Access tokens");
    const rows = within(await screen.findByRole("list", { name: "Tokens" })).getAllByRole(
      "listitem",
    );
    expect(rows[0]).toHaveTextContent(/Expires\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC \(in 5 days\)/);
    expect(rows[1]).not.toHaveTextContent("(in ");
    expect(rows[2]).toHaveTextContent("ExpiresNever");
  });
});

describe("MCP tab OAuth section (P10.02)", () => {
  it("shows one line instead of the registration form while OAuth is off (V-16)", async () => {
    await renderPanel(new FakeMcp());
    await openTab("Access tokens");
    const line = await screen.findByText(/^Using claude\.ai or ChatGPT\?/);
    expect(line).toHaveTextContent(
      "Using claude.ai or ChatGPT? They connect with sign-in instead of a token once you set up remote access.",
    );
    expect(within(line).getByRole("link", { name: "Set up remote access" })).toHaveAttribute(
      "href",
      "/settings/general",
    );
    expect(screen.queryByLabelText("Client name")).toBeNull();
    expect(screen.queryByLabelText("Redirect URIs")).toBeNull();
    expect(screen.queryByText(/Advanced: register an OAuth client manually/)).toBeNull();
  });

  it("puts manual registration under an Advanced disclosure while OAuth is on (V-16)", async () => {
    await renderPanel(remoteServer());
    await openTab("Access tokens");
    const summary = await screen.findByText("Advanced: register an OAuth client manually");
    expect(summary.closest("details")).not.toHaveAttribute("open");
  });

  it("lists registered clients as text and the connected clients", async () => {
    await renderPanel(remoteServer());
    await openTab("Access tokens");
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
    const server = remoteServer();
    await renderPanel(server);
    await openTab("Access tokens");
    await openAdvanced();
    fireEvent.click(await screen.findByRole("button", { name: "Register client" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Give the client a name");
    fireEvent.change(screen.getByLabelText("Client name"), { target: { value: "Claude" } });
    fireEvent.click(screen.getByRole("button", { name: "Register client" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("redirect URIs");
    fireEvent.change(screen.getByLabelText("Redirect URIs"), {
      target: { value: "https://claude.ai/api/mcp/auth_callback\n\n" },
    });
    fireEvent.click(screen.getByLabelText(/^Confidential client/));
    fireEvent.click(screen.getByRole("button", { name: "Register client" }));
    await screen.findByText(/Copy this client secret now/);
    // P24.63: the shared copy box, named by its label; a secret wraps anywhere
    const secret = screen.getByRole("region", { name: "Client secret" });
    expect(secret).toHaveTextContent(CLIENT_SECRET);
    expect(secret).toHaveClass("break-all");
    expect(screen.getByRole("region", { name: "Client ID" })).toHaveTextContent("mia_client_new");
    expect(screen.getByRole("button", { name: "Copy Client secret" })).toBeInTheDocument();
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
    await renderPanel(remoteServer());
    await openTab("Access tokens");
    await openAdvanced();
    fireEvent.change(await screen.findByLabelText("Client name"), { target: { value: "bad" } });
    fireEvent.change(screen.getByLabelText("Redirect URIs"), {
      target: { value: "http://evil.example/cb" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Register client" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("a redirect URI must be https");
  });

  it("revokes a client and a connection, and switches DCR", async () => {
    const server = remoteServer();
    await renderPanel(server);
    await openTab("Access tokens");
    const clients = await screen.findByRole("list", { name: "Registered clients" });
    fireEvent.click(
      within(clients).getByRole("button", { name: "Revoke client Dynamic <i>Agent</i>" }),
    );
    await waitFor(() => {
      expect(clients).toHaveTextContent("Revoked 2026-10-31 11:00 UTC");
    });
    fireEvent.click(screen.getByRole("button", { name: `Revoke access for ${CIMD_ID}` }));
    await screen.findByText("No client has access.");
    const dcr = screen.getByLabelText(/Allow apps to register themselves/);
    expect(dcr).not.toBeChecked();
    fireEvent.click(dcr);
    await waitFor(() => {
      expect(screen.getByLabelText(/Allow apps to register themselves/)).toBeChecked();
    });
    expect(server.requests).toEqual([
      { method: "POST", path: "/api/mcp/oauth/clients/mia_client_dyn/revoke", body: null },
      { method: "POST", path: "/api/mcp/oauth/grants/g1/revoke", body: null },
      { method: "PUT", path: "/api/mcp/oauth/dcr", body: { enabled: true } },
    ]);
  });
});

describe("MCP tab accessibility (P2.10)", () => {
  it("has no critical or serious axe findings on every tab", async () => {
    await renderPanel(new FakeMcp());
    await screen.findByRole("heading", { level: 2, name: "Try asking" });
    await expectAccessible();
    await openTab("Access tokens");
    await screen.findByRole("list", { name: "Tokens" });
    await expectAccessible();
  });

  it("has no critical or serious axe findings with a client secret shown", async () => {
    await renderPanel(remoteServer());
    await openTab("Access tokens");
    await openAdvanced();
    fireEvent.change(await screen.findByLabelText("Client name"), { target: { value: "x" } });
    fireEvent.change(screen.getByLabelText("Redirect URIs"), {
      target: { value: "https://x.example/cb" },
    });
    fireEvent.click(screen.getByLabelText(/^Confidential client/));
    fireEvent.click(screen.getByRole("button", { name: "Register client" }));
    await screen.findByText(/Copy this client secret now/);
    await expectAccessible();
  });

  it("has no critical or serious axe findings with a token shown", async () => {
    await renderPanel(new FakeMcp());
    await createToken("x");
    await expectAccessible();
  });
});

describe("An agent's link asks for Suggest ad changes (P24.79)", () => {
  const ASKED =
    "Your agent asked to suggest ad changes. Each change still waits for your approval; agent-header never gets this permission.";

  function withGrant(): FakeMcp {
    const server = new FakeMcp();
    server.tokens = [
      ...server.tokens,
      token({
        token_id: "grant_local",
        name: "Local agent (agent-header)",
        kind: "grant",
        scopes: ["read", "sync", "memory"],
      }),
    ];
    return server;
  }

  it("opens the form on Custom with the grant's permissions plus Suggest ad changes; nothing is sent first", async () => {
    const server = withGrant();
    await renderPanel(server, "/agents?section=connect&permissions=propose");
    await choose("Claude Code");
    expect(await screen.findByText(ASKED)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /^Custom/ })).toBeChecked();
    const ticked = (label: RegExp) =>
      screen.getByRole<HTMLInputElement>("checkbox", { name: label }).checked;
    expect(ticked(/^Read data/)).toBe(true);
    expect(ticked(/^Request syncs/)).toBe(true);
    expect(ticked(/^Write project memory/)).toBe(true);
    expect(ticked(/^Suggest ad changes/)).toBe(true);
    expect(ticked(/^Change setup/)).toBe(false);
    expect(ticked(/^Manage agent tokens/)).toBe(false);
    // the link grants nothing: no POST until the human presses Create token
    expect(server.requests.filter((r) => r.path === "/api/mcp/tokens")).toEqual([]);
    expect(
      screen.getByText(/Replace the agent-header entry of your client with this line\./),
    ).toBeInTheDocument();

    await createToken("Claude Code suggestions");
    const posted = server.requests.filter((r) => r.path === "/api/mcp/tokens");
    expect(posted).toHaveLength(1);
    expect((posted[0]?.body as { scopes: string[] }).scopes).toEqual([
      "read",
      "sync",
      "propose",
      "memory",
    ]);
    const line = screen.getByRole("region", { name: "Claude Code command" }).textContent;
    expect(line.startsWith("claude mcp remove mia && claude mcp add")).toBe(true);
    expect(line).toContain(SECRET);
  });

  it("starts from Read data plus Suggest ad changes without a grant", async () => {
    await renderPanel(new FakeMcp(), "/agents?section=connect&permissions=propose");
    await screen.findByText(ASKED);
    const ticked = (label: RegExp) =>
      screen.getByRole<HTMLInputElement>("checkbox", { name: label }).checked;
    expect(ticked(/^Read data/)).toBe(true);
    expect(ticked(/^Suggest ad changes/)).toBe(true);
    expect(ticked(/^Request syncs/)).toBe(false);
  });

  it("keeps the usual form and command without the parameter", async () => {
    await renderPanel(withGrant(), "/agents?section=connect");
    await choose("Claude Code");
    await screen.findByLabelText("Token name");
    expect(screen.queryByText(ASKED)).toBeNull();
    expect(screen.getByRole("radio", { name: /^Set up MIA with my agent/ })).toBeChecked();
    expect(screen.getByRole("region", { name: "Claude Code command" }).textContent).toMatch(
      /^claude mcp add/,
    );
  });
});
