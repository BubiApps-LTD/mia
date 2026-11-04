// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/app";
import {
  type AuthStatus,
  createApiClient,
  CSRF_HEADER,
  getCsrfToken,
  type SetupState,
  setCsrfToken,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { resumeStep } from "@/setup/steps";
import { expectAccessible } from "@/test/axe";

const PASSWORD = "correct horse battery staple";
const KEY_BYTES = new Uint8Array(32).fill(7);

/** An in-memory stand-in for the panel API of P2.02/P2.03, enough to drive the wizard. */
class FakePanel {
  passwordSet = false;
  signedIn = false;
  totpEnabled = false;
  keyGenerated = true;
  keyDownloads = 0;
  mode: "demo" | "connect" | null = null;
  demo: SetupState["demo"]["status"] = "idle";
  projectId: string | null = null;
  completed = false;
  tokens = 0;
  tokenRequests: unknown[] = [];
  apps: { platform: "ios" | "android"; name: string; bundle_id?: string; package_name?: string }[] =
    [];
  csrfMissing: string[] = [];
  connections: {
    connection_id: string;
    display_name: string;
    level: "project";
    owner_project_id: string;
    status: string;
    credential_set: boolean;
  }[] = [];
  github: {
    connection_id: string;
    display_name: string;
    status: string;
    expires_at: string | null;
    credential_set: boolean;
  }[] = [];
  repos: {
    repo: string;
    connection_id: string;
    connection_name: string;
    default_branch: string;
    paths: string[];
    role: "app" | "backend" | "shared";
    created_at: string;
  }[] = [];

  project() {
    return {
      project: {
        project_id: "p-abc",
        name: "Snap Notes",
        aliases: ["notes", "snap"],
        description: null,
        reporting_currency_hint: null,
        created_at: "2026-10-31T12:00:00Z",
        apps: this.apps.map((app, index) => ({
          app_id: `a-${String(index)}`,
          name: app.name,
          platform: app.platform,
          bundle_id: app.bundle_id ?? null,
          package_name: app.package_name ?? null,
          apple_adam_id: null,
          connection_id: null,
        })),
      },
      bindings: [],
      connections: [],
    };
  }

  auth(): AuthStatus {
    return {
      setup_required: !this.passwordSet,
      authenticated: this.signedIn,
      totp_enabled: this.totpEnabled,
      csrf_token: this.signedIn ? "csrf-1" : null,
    };
  }

  setup(): SetupState {
    return {
      master_key: {
        key_id: "mk_0123456789abcdef",
        generated: this.keyGenerated,
        served_at: this.keyDownloads > 0 ? "2026-10-31T12:00:00Z" : null,
        downloadable: this.keyGenerated && this.keyDownloads === 0,
        downloaded_at: this.keyDownloads > 0 ? "2026-10-31T12:00:00Z" : null,
      },
      mode: this.mode,
      demo: { status: this.demo, error: null },
      project_id: this.projectId,
      completed: this.completed,
      completed_at: this.completed ? "2026-10-31T12:05:00Z" : null,
    };
  }

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const path = new URL(request.url).pathname;
    const route = `${request.method} ${path}`;
    const body: unknown = request.method === "POST" ? await request.text().then(parse) : null;
    if (
      request.method === "POST" &&
      !["/api/auth/setup", "/api/auth/login"].includes(path) &&
      request.headers.get(CSRF_HEADER) !== "csrf-1"
    ) {
      this.csrfMissing.push(path);
    }
    switch (route) {
      case "GET /api/auth/status":
        return json(this.auth());
      case "POST /api/auth/setup":
        expect(body).toEqual({ password: PASSWORD });
        this.passwordSet = true;
        this.signedIn = true;
        return json(this.auth(), 201);
      case "POST /api/auth/login":
        this.signedIn = (body as { password: string }).password === PASSWORD;
        return this.signedIn ? json(this.auth()) : json({ detail: "wrong password or code" }, 401);
      case "POST /api/auth/totp/setup":
        return json({ secret: "JBSWY3DPEHPK3PXP", otpauth_uri: "otpauth://totp/MIA:admin" });
      case "POST /api/auth/totp/enable":
        this.totpEnabled = true;
        return new Response(null, { status: 204 });
      case "GET /api/setup":
        if (this.demo === "running") {
          const answer = json(this.setup());
          this.demo = "done"; // the next poll sees the loaded demo data
          return answer;
        }
        return json(this.setup());
      case "POST /api/setup/master-key":
        if (!this.keyGenerated || this.keyDownloads > 0) return json({ detail: "gone" }, 410);
        this.keyDownloads += 1;
        return new Response(KEY_BYTES, {
          headers: { "Content-Type": "application/octet-stream" },
        });
      case "POST /api/setup/mode":
        this.mode = (body as { mode: "demo" | "connect" }).mode;
        if (this.mode === "demo") this.demo = "running";
        return json(this.setup());
      case "POST /api/setup/project":
        expect(body).toEqual({ name: "Snap Notes", aliases: ["notes", "snap"] });
        this.projectId = "p-abc";
        return json(this.setup(), 201);
      case "GET /api/sources":
        return json([
          {
            source: "example_revenue",
            display_name: "Example Revenue",
            category: "revenue",
            connection_level: "project",
            auth_type: "api_key",
            notice: null,
            guide: [{ text: "Create a secret key.", url: "https://console.example.com/keys" }],
            guides: ["https://docs.example.com/keys"],
            credential_fields: [
              {
                name: "key",
                title: "Secret key",
                description: null,
                required: true,
                multiline: false,
                secret: true,
                options: null,
              },
            ],
            connections: this.connections,
          },
        ]);
      case "POST /api/sources/example_revenue/connections":
        expect(body).toEqual({
          display_name: "Example Revenue",
          values: { key: "sk_test_1" },
          project_id: "p-abc",
        });
        this.connections.push({
          connection_id: "conn-rev",
          display_name: "Example Revenue",
          level: "project",
          owner_project_id: "p-abc",
          status: "untested",
          credential_set: true,
        });
        return json({ connection: { connection_id: "conn-rev" } }, 201);
      case "POST /api/connections/conn-rev/test":
        return json({ ok: true, message: "Reached 1 project.", error: null, status: "active" });
      case "GET /api/projects/p-abc":
        return json(this.project());
      case "GET /api/projects/p-abc/repos":
        return json(this.repos);
      case "GET /api/github/connections":
        return json(this.github);
      case "POST /api/github/connections":
        expect(body).toEqual({ token: "github_pat_11ACME_synthetic", display_name: null });
        this.github.push({
          connection_id: "github-1",
          display_name: "GitHub (octo-owner)",
          status: "active",
          expires_at: "2027-01-31T00:00:00Z",
          credential_set: true,
        });
        return json(this.github[0], 201);
      case "GET /api/github/connections/github-1/repos":
        return json([
          {
            full_name: "acme/notes-ios",
            default_branch: "main",
            private: true,
            archived: false,
            projects: [],
          },
        ]);
      case "POST /api/projects/p-abc/repos":
        expect(body).toEqual({
          connection_id: "github-1",
          repo: "acme/notes-ios",
          role: "app",
          paths: ["apps/ios"],
        });
        this.repos.push({
          repo: "acme/notes-ios",
          connection_id: "github-1",
          connection_name: "GitHub (octo-owner)",
          default_branch: "main",
          paths: ["apps/ios"],
          role: "app",
          created_at: "2026-10-31T12:04:00Z",
        });
        return json(this.repos, 201);
      case "POST /api/projects/p-abc/apps":
        this.apps.push(body as FakePanel["apps"][number]);
        return json(this.project(), 201);
      case "GET /api/mcp":
        return json({
          endpoint: "http://127.0.0.1:8080/mcp",
          public_url: null,
          tokens: [],
          projects: [{ project_id: "p-abc", name: "Snap Notes" }],
        });
      case "POST /api/mcp/tokens":
        this.tokens += 1;
        this.tokenRequests.push(body);
        return json(
          {
            info: {
              token_id: "tok_1",
              name: "setup wizard",
              scopes: ["read"],
              projects: null,
              tables: null,
              user_level_tables: true,
              created_at: "2026-10-31T09:00:00Z",
              revoked_at: null,
              active: true,
            },
            token: "mia_secret_token",
            endpoint: "http://127.0.0.1:8080/mcp",
            public_url: null,
            snippets: {
              claude_code: "claude mcp add --transport http mia http://127.0.0.1:8080/mcp",
              cursor: "# .cursor/mcp.json",
              codex: "# ~/.codex/config.toml",
              gemini_cli: "# .gemini/settings.json",
            },
          },
          201,
        );
      case "POST /api/setup/complete":
        this.completed = true;
        return json(this.setup());
      default:
        return json({ detail: `unexpected ${route}` }, 500);
    }
  };
}

function parse(text: string): unknown {
  return text === "" ? null : JSON.parse(text);
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(panel: FakePanel, path = "/setup") {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: panel.fetch,
    csrfToken: getCsrfToken,
  });
  render(<App router={createAppRouter({ initialPath: path })} client={client} />);
}

// Every wizard step is audited with axe on arrival (P2.10).
async function step(name: string, timeout = 3000) {
  const heading = await screen.findByRole("heading", { level: 1, name }, { timeout });
  await expectAccessible();
  return heading;
}

function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole("button", { name }));
}

function type(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

let saved: Blob[] = [];
const writeText = vi.fn<(text: string) => Promise<void>>(() => Promise.resolve());

beforeEach(() => {
  setCsrfToken(null);
  saved = [];
  URL.createObjectURL = vi.fn((blob: Blob) => {
    saved.push(blob);
    return "blob:mia";
  });
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText },
    configurable: true,
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("setup wizard", () => {
  it("completes all nine steps end to end in demo mode", async () => {
    const panel = new FakePanel();
    renderPanel(panel);

    // 1. welcome: what MIA does and does not do, in three points
    await step("Welcome");
    expect(screen.getAllByRole("listitem").length).toBeGreaterThanOrEqual(3);
    expect(screen.getByText(/MIA does not compute metrics/)).toBeInTheDocument();
    click("Start setup");

    // 2. admin password, then the optional two-factor sign-in
    await step("Admin password");
    type("Password", "short");
    type("Repeat the password", "short");
    click("Save password");
    expect(await screen.findByRole("alert")).toHaveTextContent("at least 12 characters");
    type("Password", PASSWORD);
    type("Repeat the password", PASSWORD);
    click("Save password");
    await screen.findByText("The password is saved and you are signed in.");
    click("Set up two-factor sign-in");
    await screen.findByText("JBSWY3DPEHPK3PXP");
    type("Code from the app", "123456");
    click("Turn on two-factor sign-in");
    await screen.findByText(/Two-factor sign-in is on/);
    expect(panel.totpEnabled).toBe(true);
    click("Continue");

    // 3. master key: the backup warning and the one-time download
    await step("Master key");
    expect(
      screen.getByText(
        "Back up this key; if you lose it, you will have to re-enter your credentials.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue" })).toBeDisabled();
    click("Download the master key");
    await screen.findByText(/This was the only download/);
    expect(panel.keyDownloads).toBe(1);
    expect(saved).toHaveLength(1);
    const [file] = saved;
    expect(file).toBeDefined();
    expect(new Uint8Array(await (file as Blob).arrayBuffer())).toEqual(KEY_BYTES);
    expect(screen.queryByRole("button", { name: "Download the master key" })).toBeNull();
    fireEvent.click(screen.getByLabelText("I have stored the key file in a safe place"));
    click("Continue");

    // 4. demo or source: demo data loads in the background, then the project steps are skipped
    await step("Demo or source");
    click("Try with demo data");
    await screen.findByText(/Loading the demo data/);
    await screen.findByText(/The demo data is loaded/, {}, { timeout: 4000 });
    click("Continue");

    // 8. connect your agent: a token and the client snippets, shown once
    await step("Connect your agent");
    const progress = screen.getByRole("navigation", { name: "Setup progress" });
    expect(progress).toHaveTextContent("(skipped in demo mode)");
    expect(progress.querySelector('[aria-current="step"]')).toHaveTextContent(
      "8. Connect your agent",
    );
    // the same token flow as the MCP tab (P2.12): name, scopes, all or selected projects
    expect(await screen.findByLabelText("Token name")).toHaveValue("setup wizard");
    click("Create a token");
    await screen.findByText(/shown only now/);
    expect(panel.tokenRequests).toEqual([
      { name: "setup wizard", scopes: ["read"], projects: null, user_level_tables: true },
    ]);
    for (const label of ["Claude Code", "Cursor", "Codex", "Gemini CLI"]) {
      expect(screen.getByRole("heading", { level: 4, name: label })).toBeInTheDocument();
    }
    click("Copy the Claude Code configuration");
    expect(writeText).toHaveBeenCalledWith(
      "claude mcp add --transport http mia http://127.0.0.1:8080/mcp",
    );
    expect(screen.getByRole("heading", { name: "claude.ai and ChatGPT" })).toBeInTheDocument();
    click("Finish setup");

    // 9. done
    await step("Done");
    expect(
      screen.getByText("What's connected in MIA and how fresh is the data?"),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the panel" })).toHaveAttribute("href", "/");
    expect(panel.completed).toBe(true);
    expect(panel.mode).toBe("demo");
    expect(panel.csrfMissing).toEqual([]);
  });

  it("creates the first project with its apps in connect mode and walks the source and GitHub steps", async () => {
    const panel = new FakePanel();
    panel.passwordSet = true;
    panel.signedIn = true;
    panel.keyGenerated = false; // the owner supplied the key file
    renderPanel(panel);

    await step("Master key");
    expect(screen.getByText(/You supplied the master key/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Download the master key" })).toBeNull();
    click("Continue");

    await step("Demo or source");
    click("Connect a source");
    await step("First project");
    type("Project name", "Snap Notes");
    type("Aliases", "notes, snap");
    click("Create the project");

    // still step 5: the project's apps, with the same editor as the project's Apps tab
    await screen.findByRole("form", { name: "Add an app" });
    expect(screen.getByRole("heading", { level: 1, name: "First project" })).toBeInTheDocument();
    expect(screen.getByLabelText("App name")).toHaveValue("Snap Notes");
    type("Bundle ID", "com.example.snapnotes");
    click("Add the app");
    expect(await screen.findByText("com.example.snapnotes")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Android"));
    type("Package name", "com.example.snapnotes.android");
    click("Add the app");
    expect(await screen.findByText("com.example.snapnotes.android")).toBeInTheDocument();
    expect(panel.apps).toEqual([
      { platform: "ios", name: "Snap Notes", bundle_id: "com.example.snapnotes" },
      { platform: "android", name: "Snap Notes", package_name: "com.example.snapnotes.android" },
    ]);
    click("Continue");

    await step("Sources");
    // the same source cards as the project's Sources tab, in category order
    const categories = await screen.findByRole("list", { name: "Source categories" });
    expect(
      within(categories)
        .getAllByRole("heading", { level: 2 })
        .map((h) => h.textContent),
    ).toEqual(["Revenue", "Store", "Ads", "Analytics", "Ad revenue", "MMP"]);
    expect(within(categories).getAllByText("No connector in this build yet.")).toHaveLength(5);
    const card = screen.getByRole("article", { name: "Example Revenue" });
    expect(within(card).getByRole("link", { name: /Open the console/ })).toHaveAttribute(
      "href",
      "https://console.example.com/keys",
    );
    type("Secret key", "sk_test_1");
    click("Save the connection");
    fireEvent.click(await screen.findByRole("button", { name: "Test the connection" }));
    expect(await screen.findByText(/Connection works\. Reached 1 project\./)).toBeInTheDocument();
    click("Continue");

    // step 7: the same editor as the project's Repos tab; skippable until a repository is added
    await step("GitHub");
    expect(await screen.findByText("No GitHub token is connected yet.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Skip for now" })).toBeInTheDocument();
    type("Token", "github_pat_11ACME_synthetic");
    click("Connect the token");
    const tokens = await screen.findByRole("list", { name: "GitHub tokens" });
    expect(tokens).toHaveTextContent("GitHub (octo-owner) · expires 2027-01-31");
    expect(screen.getByLabelText("Token")).toHaveValue("");
    click("List the token's repositories");
    expect(await screen.findByText("The token reads 1 repository.")).toBeInTheDocument();
    expect(screen.getByLabelText("Repository")).toHaveValue("acme/notes-ios");
    type("Paths", "apps/ios");
    click("Add the repository");
    const table = await screen.findByRole("table", { name: "Repositories of this project" });
    expect(within(table).getByText("acme/notes-ios")).toBeInTheDocument();
    expect(within(table).getByText("apps/ios")).toBeInTheDocument();
    click("Continue");
    await step("Connect your agent");
    click("Finish setup");
    await step("Done");
    expect(panel.projectId).toBe("p-abc");
    expect(panel.tokens).toBe(0);
    expect(panel.completed).toBe(true);
  });

  it("asks a signed-out owner to sign in, then resumes where the setup stands", async () => {
    const panel = new FakePanel();
    panel.passwordSet = true;
    panel.mode = "demo";
    panel.demo = "done";
    renderPanel(panel);

    await step("Sign in to continue the setup");
    type("Password", PASSWORD);
    click("Sign in");
    await step("Connect your agent");
  });

  it("sends the home page to the wizard until the setup is complete", async () => {
    const panel = new FakePanel();
    renderPanel(panel, "/");
    await step("Welcome");
  });
});

describe("resumeStep", () => {
  const auth: AuthStatus = {
    setup_required: false,
    authenticated: true,
    totp_enabled: false,
    csrf_token: "x",
  };
  const base = new FakePanel().setup();

  it("maps the server's progress to a step", () => {
    expect(resumeStep({ ...auth, setup_required: true }, null)).toBe(1);
    expect(resumeStep(auth, base)).toBe(3);
    expect(
      resumeStep(auth, { ...base, mode: "demo", demo: { status: "running", error: null } }),
    ).toBe(4);
    expect(
      resumeStep(auth, { ...base, mode: "demo", demo: { status: "failed", error: "x" } }),
    ).toBe(4);
    expect(resumeStep(auth, { ...base, mode: "demo", demo: { status: "done", error: null } })).toBe(
      8,
    );
    expect(resumeStep(auth, { ...base, mode: "connect" })).toBe(5);
    expect(resumeStep(auth, { ...base, mode: "connect", project_id: "p-1" })).toBe(6);
    expect(resumeStep(auth, { ...base, completed: true })).toBe(9);
  });
});
