// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
import { KEY_LOSS_LINE } from "@/lib/key-loss";
import { createAppRouter } from "@/router";
import { forgetFinishLater } from "@/setup/finish-later";
import {
  demoWindowLabel,
  FOUNDER_QUESTION,
  HEALTH_QUESTION,
  previousStep,
  resumeStep,
  shownStep,
} from "@/setup/steps";
import { expectAccessible } from "@/test/axe";

const PASSWORD = "correct horse battery staple";
/** The code `mia setup-token` printed (P16.15): step 2 sends it with the password. */
const SETUP_CODE = "mia_setup_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA";
const KEY_BYTES = new Uint8Array(32).fill(7);
/**
 * P22.08: starter questions as the backend returns them after a done demo load. The panel shows the texts it
 * gets, so these stand in with made-up app names; the real ones are built from the demo name constants in
 * `mia.demo.questions` and tested there (P22 root cause: no test spells a demo name).
 */
const DEMO_QUESTIONS: SetupState["starter_questions"] = [
  { text: "Why is Quill Harbor earning less than my other apps?", needs: "all_projects" },
  { text: "Which Pebble Tiles campaign should I pause?", needs: "project" },
];

/** An in-memory stand-in for the panel API of P2.02/P2.03, enough to drive the wizard. */
class FakePanel {
  passwordSet = false;
  signedIn = false;
  totpEnabled = false;
  keyGenerated = true;
  keyServed = false;
  keyConfirmed = false;
  keyDownloads = 0;
  keyRequests: unknown[] = [];
  /** The next key download fails: "network" rejects like a dropped connection, a number answers with it. */
  failNextDownload: "network" | number | null = null;
  mode: "demo" | "connect" | null = null;
  demo: SetupState["demo"]["status"] = "idle";
  projectId: string | null = null;
  /** The first project's name; the agent may give any script (P24.11). */
  projectName = "Snap Notes";
  completed = false;
  /** What GET /api/setup lists once the demo load is done (P22.08); always empty on the connect path. */
  starterQuestions: SetupState["starter_questions"] = DEMO_QUESTIONS;
  /** Whether the connections report synced data (R-23: Done asks the founder's question then). */
  hasData = false;
  tokens = 0;
  /** Tokens agent-header minted (P21.03): setup principals that die at completion, never a reason to finish. */
  helperTokens = 0;
  /** Whether the local agent grant (P21.08) is live. */
  grant = false;
  /** The panel's public HTTPS URL; null keeps remote agents (and ChatGPT) blocked. */
  publicUrl: string | null = null;
  /** Every POST /api/setup/project, whatever its body. */
  projectPosts = 0;
  /** The MCP call log: empty until the agent's first call arrives. */
  calls: { called_at: string; token_name: string; local?: boolean }[] = [];
  signOuts = 0;
  /** While set, GET /api/auth/status waits for this promise (a slow auth status refresh). */
  authHold: Promise<void> | null = null;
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
    needs_sign_in: boolean;
    expires_at: string | null;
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
        name: this.projectName,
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
      // the project's own (project-only) connections, as the backend lists them (R-01)
      connections: this.connections.map((c) => ({
        connection_id: c.connection_id,
        source: "example_revenue",
        level: c.level,
        display_name: c.display_name,
        status: c.status,
      })),
    };
  }

  /** GET /api/mcp: the panel's own tokens, then the helper tokens and the local agent grant (P24.59). */
  mcpTab() {
    const info = (id: string, kind: "token" | "helper" | "grant") => ({
      token_id: id,
      name: kind === "grant" ? "Local agent (agent-header)" : "setup wizard",
      scopes: ["read"],
      projects: null,
      tables: null,
      user_level_tables: true,
      created_at: "2026-10-31T09:00:00Z",
      revoked_at: null,
      active: true,
      kind,
      expires_at: kind === "helper" ? "2026-10-31T21:00:00Z" : null,
      last_call_at: null,
    });
    return {
      endpoint: "http://127.0.0.1:8080/mcp",
      public_url: this.publicUrl,
      tokens: [
        ...Array.from({ length: this.tokens }, (_, index) =>
          info(`tok_${String(index + 1)}`, "token"),
        ),
        ...Array.from({ length: this.helperTokens }, (_, index) =>
          info(`helper_${String(index + 1)}`, "helper"),
        ),
        ...(this.grant ? [info("grant_local", "grant")] : []),
      ],
      projects: [{ project_id: "p-abc", name: "Snap Notes" }],
      presets: [
        { id: "analyst", label: "Analyst", scopes: ["read", "sync", "memory"] },
        {
          id: "setup",
          label: "Set up MIA with my agent",
          scopes: ["read", "sync", "memory", "configure", "secrets"],
        },
      ],
      default_preset: "setup",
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
        served_at: this.keyServed ? "2026-10-31T12:00:00Z" : null,
        downloadable: this.keyGenerated && !this.keyConfirmed && !this.completed,
        downloaded_at: this.keyConfirmed ? "2026-10-31T12:01:00Z" : null,
      },
      mode: this.mode,
      // P20.06: the first demo load fixes the window the panel shows
      demo:
        this.demo === "idle"
          ? { status: this.demo, error: null, window_start: null, window_end: null }
          : {
              status: this.demo,
              error: null,
              window_start: "2025-12-21",
              window_end: "2026-12-20",
            },
      project_id: this.projectId,
      completed: this.completed,
      completed_at: this.completed ? "2026-10-31T12:05:00Z" : null,
      starter_questions: this.mode === "demo" && this.demo === "done" ? this.starterQuestions : [],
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
        if (this.authHold !== null) await this.authHold;
        return json(this.auth());
      case "POST /api/auth/setup":
        expect(body).toEqual({ password: PASSWORD, code: SETUP_CODE });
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
      case "POST /api/setup/master-key": {
        // contract B (ADR-0034): served until confirmed; a download after the first serve re-authenticates
        this.keyRequests.push(body);
        if (!this.keyGenerated || this.keyConfirmed || this.completed) {
          return json({ detail: "gone" }, 410);
        }
        const failure = this.failNextDownload;
        this.failNextDownload = null;
        if (failure === "network") throw new TypeError("Failed to fetch");
        if (failure !== null) return json({ detail: "the panel had a problem" }, failure);
        const reauth = body as { password?: string; totp_code?: string } | null;
        if (this.keyServed && reauth?.password !== PASSWORD) {
          return json({ detail: "this action needs re-authentication" }, 403);
        }
        this.keyServed = true;
        this.keyDownloads += 1;
        return new Response(KEY_BYTES, {
          headers: { "Content-Type": "application/octet-stream" },
        });
      }
      case "POST /api/setup/master-key/confirm":
        if (!this.keyGenerated || this.keyConfirmed) return json({ detail: "gone" }, 410);
        this.keyConfirmed = true;
        return json(this.setup());
      case "POST /api/auth/logout":
        this.signedIn = false;
        this.signOuts += 1;
        return new Response(null, { status: 204 });
      case "POST /api/setup/mode":
        // P13.22: the choice comes right after the key; demo mode needs no project of the owner's
        this.mode = (body as { mode: "demo" | "connect" }).mode;
        if (this.mode === "demo") this.demo = "running";
        return json(this.setup());
      case "POST /api/setup/project":
        this.projectPosts += 1;
        if (this.mode === "demo") return json({ detail: "demo mode brings its own projects" }, 409);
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
            verification: "account",
            syncs: true,
            auth_type: "api_key",
            notice: null,
            setup_minutes: 2,
            guide: [{ text: "Create a secret key.", url: "https://console.example.com/keys" }],
            guides: [{ title: "Example docs: API keys", url: "https://docs.example.com/keys" }],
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
      // P11.17 review: "Test and save" is one call that saves the key only once it works
      case "POST /api/sources/example_revenue/connect":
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
          status: "active",
          credential_set: true,
          needs_sign_in: false,
          expires_at: null,
        });
        return json({
          ok: true,
          message: "Reached 1 project.",
          error: null,
          connection_id: "conn-rev",
        });
      case "GET /api/connections":
        return json(
          this.connections.map((c) => ({
            ...c,
            source: "example_revenue",
            writes_available: false,
            writes_enabled: false,
            projects: [],
            streams_on: 1,
            streams_total: 1,
            last_sync_at: null,
            sync: {
              activity: "idle",
              has_data: this.hasData,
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
          })),
        );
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
        return json(this.mcpTab());
      case "PUT /api/mcp/agent-grant":
        this.grant = true;
        return json(this.mcpTab());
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
      case "GET /api/mcp/calls":
        return json({
          calls: this.calls
            .filter(
              (c) =>
                !(
                  c.local === true &&
                  new URL(request.url).searchParams.get("without_local_agent") === "true"
                ),
            )
            .map((call, index) => ({
              call_id: index + 1,
              called_at: call.called_at,
              token_id: "tok_1",
              token_name: call.token_name,
              tool: "projects_list",
              arguments: "{}",
              duration_ms: 10,
              row_count: 1,
              error: null,
            })),
          limit: 50,
        });
      // the Projects page, where "Finish later" leads (P11.18)
      case "GET /api/projects":
        return json(this.projectId === null ? [] : [this.project().project]);
      case "GET /api/actions":
        return json({ pending_approval: 0, proposals: [] });
      case "GET /api/unassigned":
        return json({
          campaigns: [],
          store_apps: [],
          ad_units: [],
          projects: [],
          generation: 1,
          published_at: null,
          truncated: false,
        });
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
  const router = createAppRouter({ initialPath: path });
  render(<App router={router} client={client} />);
  return router;
}

// Every wizard step is audited with axe on arrival (P2.10).
async function step(name: string, timeout = 3000) {
  const heading = await screen.findByRole("heading", { level: 1, name }, { timeout });
  await expectAccessible();
  return heading;
}

function button(name: string | RegExp) {
  return screen.getByRole("button", { name });
}

function click(name: string | RegExp) {
  fireEvent.click(button(name));
}

function type(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

const KEY_BOX = "I saved the key file somewhere other than this server";
const CHOICE = "Let your agent set up MIA";

/** The names of the buttons in the step's button row, left to right (V-24: Back first). */
function actionRow(): string[] {
  const rows = document.querySelectorAll("[data-step-actions]");
  expect(rows).toHaveLength(1);
  return Array.from((rows[0] as HTMLElement).querySelectorAll("button, a")).map(
    (b) => b.textContent,
  );
}

/** A signed-in owner whose password is set; the wizard starts at the encryption key step. */
/** P22.08: the starter questions as a list with one copy button each, and the token each one needs. */
function expectStarterQuestions() {
  const list = screen.getByRole("list", { name: "Ask your agent" });
  const items = within(list).getAllByRole("listitem");
  expect(items.map((item) => item.querySelector("q")?.textContent)).toEqual(
    DEMO_QUESTIONS.map((q) => q.text),
  );
  expect(items[0]).toHaveTextContent("needs a token for all projects");
  expect(items[1]).toHaveTextContent("needs a token for its project");
  for (const q of DEMO_QUESTIONS) {
    expect(within(list).getByRole("button", { name: `Copy: ${q.text}` })).toBeInTheDocument();
  }
}

function signedInPanel() {
  const panel = new FakePanel();
  panel.passwordSet = true;
  panel.signedIn = true;
  return panel;
}

/** A signed-in owner whose key is backed up and whose first project exists. */
function projectPanel() {
  const panel = signedInPanel();
  panel.keyServed = true;
  panel.keyConfirmed = true;
  panel.projectId = "p-abc";
  return panel;
}

let saved: Blob[] = [];
const revoke = vi.fn<(url: string) => void>();
const writeText = vi.fn<(text: string) => Promise<void>>(() => Promise.resolve());

beforeEach(() => {
  setCsrfToken(null);
  window.sessionStorage.clear();
  window.localStorage.clear(); // the key download is remembered per browser (P24.95)
  forgetFinishLater(); // the page view's own "Finish later" step outlives a cleared storage
  saved = [];
  URL.createObjectURL = vi.fn((blob: Blob) => {
    saved.push(blob);
    return "blob:mia";
  });
  revoke.mockClear();
  URL.revokeObjectURL = revoke;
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
    const router = renderPanel(panel);

    // 1. welcome: what MIA does and does not do, in three points; no Back on the first step (V-24)
    await step("Welcome");
    expect(screen.getByText(/MIA does not compute metrics/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Back" })).toBeNull();
    expect(actionRow()).toEqual(["Start setup"]);
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
    click("Start setup");

    // 2. admin password, then the optional two-factor sign-in
    await step("Admin password");
    expect(router.state.location.search).toEqual({ step: 2 });
    type("Password", "1234567");
    type("Repeat the password", "1234567");
    click("Save password");
    // P16.15: the step needs the code mia setup-token printed; the install is not first-come
    expect(await screen.findByRole("alert")).toHaveTextContent("setup code");
    type("Setup code", SETUP_CODE);
    click("Save password");
    expect(await screen.findByRole("alert")).toHaveTextContent("at least 8 characters");
    type("Password", PASSWORD);
    type("Repeat the password", PASSWORD);
    click("Save password");
    await screen.findByText("The password is saved and you are signed in.");
    // U-16: the two-factor sub-step has its own heading; setting it up is the primary action, Skip secondary
    await step("Secure your account");
    expect(actionRow()).toEqual(["Back", "Set up two-factor sign-in", "Skip for now"]);
    expect(button("Skip for now").className).not.toMatch(/bg-primary/);
    expect(button("Set up two-factor sign-in").className).toMatch(/bg-primary/);
    click("Set up two-factor sign-in");
    await screen.findByText("JBSWY3DPEHPK3PXP");
    type("Code from the app", "123456");
    click("Turn on two-factor sign-in");
    await screen.findByText(/Two-factor sign-in is on/);
    expect(panel.totpEnabled).toBe(true);
    click("Continue");

    // 3. encryption key (contract B): download, tick, Continue confirms on the server
    await step("Encryption key");
    expect(button("Continue")).toBeDisabled();
    expect(screen.getByLabelText(KEY_BOX)).toBeDisabled();
    expect(screen.queryByText(/32 bytes/)).toBeNull();
    // V-09: the canonical key-loss line, shared with Settings, as a warning
    expect(screen.getByRole("note")).toHaveTextContent(KEY_LOSS_LINE);
    expect(KEY_LOSS_LINE).toBe(
      "If you lose it, your data and backups are safe, but you'll need to re-enter every source key, on this server or a new one.",
    );
    expect(actionRow()).toEqual(["Back", "Continue", "Skip backup…"]);
    click("Download key file");
    await screen.findByText(/to your browser as a download\. Keep it somewhere safe/);
    // P13.28 (R-21): no claim about where the browser saved the file
    expect(screen.queryByText(/Downloads/)).toBeNull();
    // after a download there is nothing left to skip (V-23)
    expect(screen.queryByRole("button", { name: "Skip backup…" })).toBeNull();
    expect(panel.keyDownloads).toBe(1);
    expect(saved).toHaveLength(1);
    expect(new Uint8Array(await (saved[0] as Blob).arrayBuffer())).toEqual(KEY_BYTES);
    // the object URL outlives the click, so the browser can start the download first
    expect(revoke).not.toHaveBeenCalled();
    expect(button("Continue")).toBeDisabled();
    fireEvent.click(screen.getByLabelText(KEY_BOX));
    click("Continue");

    // 4. how to start comes right after the key (V-13); demo data loads in the background
    await step(CHOICE);
    expect(panel.keyConfirmed).toBe(true);
    expect(
      screen.getByText(
        "Three sample app projects with ads, revenue and store data. Ask your agent questions in a couple of minutes.",
      ),
    ).toBeInTheDocument();
    // P24.11 (X-31): agent first; the demo is one choice and the by-hand steps sit collapsed
    expect(screen.getByRole("heading", { level: 2, name: "Explore the demo" })).toBeInTheDocument();
    expect(screen.getByText("Set up by hand").closest("details")).not.toHaveAttribute("open");
    click("Try with demo data");
    // P13.27 (R-24): a spinner and the time it takes; Back waits until the load is done
    const loading = await screen.findByText("Loading demo data… about a minute.");
    expect(loading.querySelector("svg.animate-spin")).not.toBeNull();
    expect(button("Back")).toBeDisabled();
    await screen.findByText(/The demo data is loaded/);
    // P20.06: step 4's loaded state says which dates the demo covers
    expect(screen.getByText("Demo data: 2025-12-21 – 2026-12-20 (UTC)")).toBeInTheDocument();
    // P22.08: the demo-ready screen lists the API's starter questions, each with its own copy button
    expectStarterQuestions();
    expect(screen.queryByText(FOUNDER_QUESTION)).toBeNull();
    expect(button("Back")).toBeEnabled();
    click("Continue");

    // 8. connect your agent: the project and source steps are skipped in demo mode
    await step("Keep your agent connected");
    const progress = screen.getByRole("navigation", { name: "Setup progress" });
    // R-24: greyed with the reason, never struck through
    expect(within(progress).getAllByText("Not needed for the demo")).toHaveLength(3);
    for (const skipped of progress.querySelectorAll("[data-demo-skipped]")) {
      expect(skipped.className).not.toMatch(/line-through/);
    }
    expect(progress.querySelector('[aria-current="step"]')).toHaveTextContent("Agent access");
    // P13.21, P20.04: the same flow as the Agents page: client, place, a token named after both, the steps
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "This machine (Claude Code, Codex)",
      "Allow this agent",
      "Other clients (optional)",
      "1. Pick your client",
      "2. Where does it run?",
      "3. Create an access token",
      "4. Set up Claude Desktop",
    ]);
    expect(await screen.findByLabelText("Token name")).toHaveValue(
      "Claude Desktop on this computer",
    );
    fireEvent.click(screen.getByRole("radio", { name: "Claude Code" }));
    expect(screen.getByLabelText("Token name")).toHaveValue("Claude Code on this computer");
    expect(button("Copy Claude Code command")).toBeDisabled();
    expect(button("Finish setup")).toBeDisabled();
    click("Create token");
    await screen.findByText("Copy this token now. You can't view it again.");
    expect(panel.tokenRequests).toEqual([
      {
        name: "Claude Code on this computer",
        // P20.04 (X-25): the form's default preset can set MIA up
        scopes: ["read", "sync", "memory", "configure", "secrets"],
        projects: null,
        user_level_tables: true,
        // P24.60 (OPS-03): the form starts on 90 days
        expires_in_days: 90,
      },
    ]);
    click("Copy Claude Code command");
    expect(writeText).toHaveBeenCalledWith(
      "claude mcp add --transport http mia http://127.0.0.1:8080/mcp --header 'Authorization: Bearer mia_secret_token'",
    );
    // no leftover remote-clients block that talks about an endpoint before it exists (U-14)
    expect(screen.queryByRole("heading", { name: "claude.ai and ChatGPT" })).toBeNull();
    expect(button("Finish setup")).toBeEnabled();
    click("Finish setup");

    // 9. done: one checklist from the real state; a token is not yet a connected agent (V-06); the demo
    // path created no empty project of the owner's (V-13)
    await step("Done");
    expect(screen.getByText("You're set up.")).toBeInTheDocument();
    expect(screen.getByText("Demo data: 2025-12-21 – 2026-12-20 (UTC)")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "What the setup created" })).toBeNull();
    const checklist = screen.getByRole("region", { name: "Setup checklist" });
    expect(checklist).toHaveTextContent("Encryption key saved");
    expect(checklist).toHaveTextContent("Demo data: three sample projects");
    expect(
      await within(checklist).findByText("Token created · waiting for your agent's first call"),
    ).toBeInTheDocument();
    expect(within(checklist).queryByText(/Snap Notes/)).toBeNull();
    expect(within(checklist).queryByRole("link", { name: "Connect a source" })).toBeNull();
    expect(panel.projectId).toBeNull();
    // P22.08: in demo mode Done lists the starter questions instead of the founder's question; no Back
    expectStarterQuestions();
    expect(screen.queryByText(FOUNDER_QUESTION)).toBeNull();
    click(`Copy: ${DEMO_QUESTIONS[0]?.text ?? ""}`);
    // P13.32: one label for the questions
    expect(screen.queryByText(/Question for your agent/)).toBeNull();
    expect(writeText).toHaveBeenCalledWith(DEMO_QUESTIONS[0]?.text);
    expect(await screen.findByText("Question copied")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Back" })).toBeNull();
    expect(screen.getByRole("link", { name: "Go to projects" })).toHaveAttribute(
      "href",
      "/projects",
    );
    expect(screen.getByRole("link", { name: "Open Agents" })).toHaveAttribute("href", "/agents");
    expect(panel.completed).toBe(true);
    expect(panel.mode).toBe("demo");
    expect(panel.csrfMissing).toEqual([]);
  }, 60_000); // nine steps and the demo-load wait: twice the suite budget, for a loaded host

  it("walks the project, source and GitHub steps in connect mode with a supplied key", async () => {
    const panel = signedInPanel();
    panel.keyGenerated = false; // the owner supplied the key file
    renderPanel(panel, "/setup?step=3");

    await step("Encryption key");
    expect(screen.getByText(/You supplied the encryption key file yourself/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Download key file" })).toBeNull();
    click("Continue");

    await step(CHOICE);
    // P24.11: today's steps 5-7 sit under the collapsed "Set up by hand"
    fireEvent.click(screen.getByText("Set up by hand"));
    click("Set up my apps");

    await step("First project");
    expect(panel.mode).toBe("connect");
    type("Project name", "Snap Notes");
    type("Other project names (optional)", "notes, snap");
    click("Create project");

    // still step 5: the project's apps, with the same editor as the project's Apps tab (V-32 copy)
    expect(await screen.findByText("Snap Notes created.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Add your apps" })).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Add app" }));
    expect(
      screen.getByRole("heading", { level: 1, name: "First project", hidden: true }),
    ).toBeInTheDocument();
    await screen.findByRole("dialog", { name: "Add app" });
    type("App name", "Snap Notes");
    type("Bundle ID", "com.example.snapnotes");
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Add app" }));
    expect(await screen.findByText("com.example.snapnotes")).toBeInTheDocument();
    expect(panel.apps).toEqual([
      { platform: "ios", name: "Snap Notes", bundle_id: "com.example.snapnotes" },
    ]);
    click("Continue");

    await step("Sources");
    // V-25: where most studios start; with nothing connected the button reads "Skip for now"
    expect(
      screen.getByText("Most studios start with RevenueCat and App Store Connect."),
    ).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Skip for now" })).toHaveAccessibleDescription(
      "You can connect sources later from the project.",
    );
    expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
    // P13.07: the catalog; a tile opens that provider's dialog, which tests on save
    await screen.findByRole("searchbox", { name: "Search sources" });
    expect(
      within(screen.getByRole("group", { name: "Categories" }))
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["All2", "Revenue1"]);
    click(/^Connect Example Revenue/);
    const dialog = await screen.findByRole("dialog", { name: "Connect Example Revenue" });
    fireEvent.click(within(dialog).getByRole("button", { name: /How to get the key/ }));
    expect(within(dialog).getByRole("link", { name: /Open Example Revenue/ })).toHaveAttribute(
      "href",
      "https://console.example.com/keys",
    );
    type("Secret key", "sk_test_1");
    click("Test and save");
    // P13.20: a project-only source belongs to the project, so Connect → Done without Assign;
    // P11.17: one click shows "Connected · key works", then the dialog closes by itself
    expect(await screen.findByText("Connected · key works")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    // P13.25: the tile reads the one status model, never "Connected"
    const tile = await screen.findByRole("button", { name: /^Manage Example Revenue/ });
    await waitFor(() => {
      expect(tile).toHaveTextContent("Key verified");
    });
    expect(tile).not.toHaveTextContent("Connected");
    click("Continue");

    // step 7: the same editor as the project's Repos tab; skippable until a repository is added
    await step("GitHub");
    expect(await screen.findByText("No GitHub token is connected yet")).toBeInTheDocument();
    type("Token", "github_pat_11ACME_synthetic");
    click("Connect token");
    await screen.findByRole("list", { name: "GitHub tokens" });
    click("List the token's repositories");
    expect(await screen.findByText("The token reads 1 repository.")).toBeInTheDocument();
    type("Paths", "apps/ios");
    click("Add repository");
    await screen.findByRole("table", { name: "Repositories of this project" });
    click("Continue");

    await step("Keep your agent connected");
    await screen.findByLabelText("Token name");
    click("Create token");
    await screen.findByText(/Copy this token now/);
    click("Finish setup");
    await step("Done");
    expect(panel.mode).toBe("connect");
    expect(panel.completed).toBe(true);
  });

  // Regression (R-01, P13.25): step 5 cached the project, the connect refreshed only the sources, and
  // Done said "Sources: none connected yet" with the rail marking Sources skipped.
  it("counts the source connected on step 6 on Done and on the rail", async () => {
    const panel = projectPanel();
    panel.mode = "connect";
    panel.tokens = 1;
    renderPanel(panel, "/setup?step=5");
    await step("First project");
    expect(await screen.findByText("Snap Notes created.")).toBeInTheDocument();
    click("Continue");
    await step("Sources");
    click(/^Connect Example Revenue/);
    await screen.findByRole("dialog", { name: "Connect Example Revenue" });
    type("Secret key", "sk_test_1");
    click("Test and save");
    expect(await screen.findByText("Connected · key works")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    await screen.findByRole("button", { name: /^Manage Example Revenue/ });
    click("Continue");
    await step("GitHub");
    click("Skip for now");
    await step("Keep your agent connected");
    const progress = screen.getByRole("navigation", { name: "Setup progress" });
    await waitFor(() => {
      expect(within(progress).getAllByText("(skipped)")).toHaveLength(1);
    });
    expect(within(progress).getByRole("link", { name: /^Sources/ })).not.toHaveTextContent(
      "(skipped)",
    );
    await waitFor(() => {
      expect(button("Finish setup")).toBeEnabled();
    });
    click("Finish setup");
    await step("Done");
    const checklist = within(screen.getByRole("region", { name: "Setup checklist" }));
    const sources = await checklist.findByText(/^Example Revenue connected · /);
    expect(sources).toHaveTextContent(
      "Example Revenue connected · Waiting for Example Revenue's first sync",
    );
    expect(sources.closest("li")).toHaveTextContent("(done)");
    expect(checklist.queryByText("Sources: none connected yet")).toBeNull();
    expect(screen.queryByText(/Connect a source so your agent has data/)).toBeNull();
    // R-23: no data yet, so Done asks the health check, not the founder's question
    expect(screen.getByRole("region", { name: "Ask your agent" })).toHaveTextContent(
      HEALTH_QUESTION,
    );
  });

  // Regression (O-02, E-01): the checkbox alone never enabled Continue on the key step.
  it("never lets the checkbox alone pass the key step", async () => {
    const panel = signedInPanel();
    renderPanel(panel);
    await step("Encryption key");
    const box = screen.getByLabelText(KEY_BOX);
    expect(box).toBeDisabled();
    fireEvent.click(box);
    expect(box).not.toBeChecked();
    expect(button("Continue")).toBeDisabled();
    // V-23: one disabled reason, next to the disabled Continue, said once
    expect(button("Continue")).toHaveAccessibleDescription("Download the key file to continue.");
    expect(screen.getAllByText(/Download the key file (first|to continue)/)).toHaveLength(1);
    expect(box).not.toHaveAccessibleDescription();
    expect(panel.keyConfirmed).toBe(false);
  });

  it("shows a dropped download with Retry, and keeps the gate closed until a download arrives", async () => {
    const panel = signedInPanel();
    panel.failNextDownload = "network";
    renderPanel(panel);
    await step("Encryption key");
    click("Download key file");
    expect(await screen.findByText(/the connection dropped/)).toBeInTheDocument();
    expect(saved).toHaveLength(0);
    expect(screen.getByLabelText(KEY_BOX)).toBeDisabled();
    click("Retry");
    await screen.findByText(/to your browser as a download\. Keep it somewhere safe/);
    expect(saved).toHaveLength(1);
    expect(screen.getByLabelText(KEY_BOX)).toBeEnabled();
  });

  it("asks for the password before it downloads the key again", async () => {
    const panel = signedInPanel();
    renderPanel(panel);
    await step("Encryption key");
    click("Download key file");
    await screen.findByText(/to your browser as a download\. Keep it somewhere safe/);
    click("Download again");
    const first = await screen.findByRole("dialog", { name: "Download key file again" });
    await expectAccessible();
    // V-23: plain copy and a way out
    expect(first).toHaveTextContent(
      "You've already downloaded this file. Enter your password to download it again.",
    );
    fireEvent.click(within(first).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    click("Download again");
    const dialog = await screen.findByRole("dialog", { name: "Download key file again" });
    fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: "wrong" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Download key file" }));
    expect(await within(dialog).findByText(/was not accepted/)).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Password"), { target: { value: PASSWORD } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Download key file" }));
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(saved).toHaveLength(2);
    expect(panel.keyRequests).toEqual([null, { password: "wrong" }, { password: PASSWORD }]);
  });

  it("marks the key step done only once the backup is confirmed (P24.95)", async () => {
    // the agent chose the mode before the human downloaded the key: the wizard opens past step 3
    const panel = signedInPanel();
    panel.mode = "connect";
    renderPanel(panel);
    const progress = await screen.findByRole("navigation", { name: "Setup progress" });
    const keyLink = await within(progress).findByRole("link", { name: /^Encryption key/ });
    // red before P24.95: "Encryption key (completed)" with a tick before any download
    expect(keyLink).not.toHaveTextContent("(completed)");
    expect(keyLink.querySelector("[data-step-marker] svg")).toBeNull();
    fireEvent.click(keyLink);
    await step("Encryption key");
    expect(button("Download key file")).toBeInTheDocument();
  });

  it("keeps a download across a reload or a second tab of this browser (P24.95)", async () => {
    const panel = signedInPanel();
    const first = renderPanel(panel);
    await step("Encryption key");
    click("Download key file");
    await screen.findByText(/to your browser as a download\. Keep it somewhere safe/);
    expect(first.state.location.search).toEqual({ step: 3 });
    cleanup();
    window.sessionStorage.clear(); // a second tab starts with its own session storage

    renderPanel(panel, "/setup?step=3");
    await step("Encryption key");
    // red before P24.95: the download was forgotten and the box stayed disabled until a second download
    await screen.findByText(/to your browser as a download\. Keep it somewhere safe/);
    const box = screen.getByLabelText(KEY_BOX);
    expect(box).toBeEnabled();
    fireEvent.click(box);
    click("Continue");
    await waitFor(() => {
      expect(panel.keyConfirmed).toBe(true);
    });
    expect(panel.keyRequests).toEqual([null]); // one download, no password-protected second one
  });

  it("asks before continuing without a backup; Cancel stays on the key step", async () => {
    const panel = signedInPanel();
    renderPanel(panel);
    await step("Encryption key");
    click("Skip backup…");
    const alert = await screen.findByRole("alertdialog", { name: "Continue without a backup?" });
    fireEvent.click(within(alert).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    expect(screen.getByRole("heading", { level: 1, name: "Encryption key" })).toBeInTheDocument();
    click("Skip backup…");
    fireEvent.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", {
        name: "Continue without a backup",
      }),
    );
    await step(CHOICE);
    expect(panel.keyConfirmed).toBe(false);
    expect(panel.keyDownloads).toBe(0);
  });

  // Regression (O-02, E-03): the wizard had no Back, and browser Back left /setup.
  it("goes back on every step without deleting anything, and keeps the step in the URL", async () => {
    const panel = projectPanel();
    panel.mode = "connect";
    const router = renderPanel(panel);

    await step("Sources");
    fireEvent.click(await screen.findByRole("button", { name: "Skip for now" }));
    await step("GitHub");
    expect(router.state.location.pathname).toBe("/setup");
    expect(router.state.location.search).toEqual({ step: 7 });
    // V-24: Back sits left of the primary button and says its reassurance once, as its tooltip
    expect(button("Back")).toHaveAccessibleDescription("Going back doesn't delete what you saved.");
    expect(button("Back")).toHaveAttribute("title", "Going back doesn't delete what you saved.");
    expect(screen.getAllByText("Going back doesn't delete what you saved.")).toHaveLength(1);
    expect(actionRow()[0]).toBe("Back");

    // browser Back stays in the wizard
    router.history.back();
    await step("Sources");
    expect(router.state.location.pathname).toBe("/setup");

    const expected = ["First project", CHOICE, "Encryption key", "Admin password"];
    for (const name of expected) {
      click("Back");
      await step(name);
    }
    // the password step only shows that the password is set; nothing was undone on the server
    expect(screen.getByText("Your admin password is set.")).toBeInTheDocument();
    click("Back");
    await step("Welcome");
    expect(screen.queryByRole("button", { name: "Back" })).toBeNull();
    expect(panel.projectId).toBe("p-abc");
    expect(panel.keyConfirmed).toBe(true);
    expect(panel.mode).toBe("connect");

    // completed steps are links in the grouped stepper; future steps are not
    const progress = screen.getByRole("navigation", { name: "Setup progress" });
    expect(within(progress).getByRole("list", { name: "Set up your server" })).toBeInTheDocument();
    // P24.11 (X-31): agent-first order, the by-hand steps last
    expect(
      within(progress)
        .getAllByRole("list")
        .map((list) => list.getAttribute("aria-labelledby")),
    ).toHaveLength(3);
    expect(
      within(progress)
        .getAllByRole("list")
        .map(
          (list) =>
            document.getElementById(list.getAttribute("aria-labelledby") ?? "")?.textContent,
        ),
    ).toEqual(["Set up your server", "Let your agent do the rest", "Or set up by hand"]);
    expect(within(progress).queryByRole("link", { name: /Connect your agent/ })).toBeNull();
    const projectLink = within(progress).getByRole("link", { name: /^First project/ });
    expect(projectLink).toHaveTextContent("First project (completed)");
    // P24.67 (ADR-0057): a completed step is a success wash with its tick, never a brass fill
    const done = projectLink.querySelector("[data-step-marker]") as HTMLElement;
    expect(done.className).toContain("bg-success-soft");
    expect(done.className).not.toMatch(/bg-primary/);
    fireEvent.click(projectLink);
    await step("First project");
    expect(router.state.location.search).toEqual({ step: 5 });
    // V-24: the shown step is a number in a ring, never a tick, even though it was completed before
    const current = within(progress).getByText("First project").closest("li") as HTMLElement;
    expect(current).toHaveAttribute("aria-current", "step");
    expect(current).not.toHaveTextContent("(completed)");
    // P24.36: a by-hand step's ring holds a dot, not a number on the agent path's count
    const ring = current.querySelector("[data-step-marker]") as HTMLElement;
    expect(ring.querySelector("svg")).toBeNull();
    expect(ring.textContent).toBe("");
    expect(current).toHaveTextContent("(instead of step 4)");
  });

  // Regression (P13 review r1): Back sat inside the step's form without type="button" and submitted it.
  it("goes back from a filled-in form without submitting it", async () => {
    const panel = signedInPanel();
    panel.keyServed = true;
    panel.keyConfirmed = true;
    panel.mode = "connect";
    renderPanel(panel, "/setup?step=5");
    await step("First project");
    type("Project name", "Snap Notes");
    type("Other project names (optional)", "notes, snap");
    expect(button("Back")).toHaveAttribute("type", "button");
    click("Back");
    await step(CHOICE);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(panel.projectPosts).toBe(0);
    expect(panel.projectId).toBeNull();
  });

  // Regression (P13 review r1): Skip sat inside the two-factor form without type="button" and submitted it.
  it("skips two-factor sign-in from its form without turning it on", async () => {
    const panel = new FakePanel();
    renderPanel(panel);
    await step("Welcome");
    click("Start setup");
    await step("Admin password");
    type("Setup code", SETUP_CODE);
    type("Password", PASSWORD);
    type("Repeat the password", PASSWORD);
    click("Save password");
    await step("Secure your account");
    click("Set up two-factor sign-in");
    await screen.findByText("JBSWY3DPEHPK3PXP");
    type("Code from the app", "123456");
    expect(button("Skip for now")).toHaveAttribute("type", "button");
    click("Skip for now");
    await step("Encryption key");
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(panel.totpEnabled).toBe(false);
  });

  // Regression (P17 K2 smoke): Skip clicked before the auth status refresh after the password save answered
  // capped the wizard at step 2 and wrote ?step=2 into the URL, so it stayed on the password step for good.
  it("goes on to the key when two-factor is skipped before the auth status refresh answers", async () => {
    const panel = new FakePanel();
    renderPanel(panel);
    await step("Welcome");
    click("Start setup");
    await step("Admin password");
    let release = () => {};
    panel.authHold = new Promise<void>((resolve) => {
      release = resolve;
    });
    type("Setup code", SETUP_CODE);
    type("Password", PASSWORD);
    type("Repeat the password", PASSWORD);
    click("Save password");
    await step("Secure your account");
    click("Skip for now");
    await new Promise((resolve) => setTimeout(resolve, 0));
    panel.authHold = null;
    release();
    await step("Encryption key");
  });

  it("shows the health question in demo mode when the API lists no starter question", async () => {
    const panel = projectPanel();
    panel.projectId = null;
    panel.mode = "demo";
    panel.demo = "done";
    panel.completed = true;
    panel.starterQuestions = [];
    renderPanel(panel, "/setup?step=9");
    await step("Done");
    expect(screen.getByRole("region", { name: "Ask your agent" })).toHaveTextContent(
      HEALTH_QUESTION,
    );
    expect(screen.queryByText(FOUNDER_QUESTION)).toBeNull();
  });

  it("keeps the founder's question on the connect path once data exists", async () => {
    const panel = projectPanel();
    panel.mode = "connect";
    panel.completed = true;
    panel.hasData = true;
    panel.connections = [
      {
        connection_id: "c-1",
        display_name: "Example Revenue",
        level: "project",
        owner_project_id: "p-abc",
        status: "ok",
        credential_set: true,
        needs_sign_in: false,
        expires_at: null,
      },
    ];
    renderPanel(panel, "/setup?step=9");
    await step("Done");
    await waitFor(() => {
      expect(screen.getByRole("region", { name: "Ask your agent" })).toHaveTextContent(
        FOUNDER_QUESTION,
      );
    });
    expect(screen.queryByText(DEMO_QUESTIONS[0]?.text ?? "")).toBeNull();
  });

  it("goes back from the agent step to the choice in demo mode", async () => {
    const panel = projectPanel();
    panel.mode = "demo";
    panel.demo = "done";
    renderPanel(panel);
    await step("Keep your agent connected");
    click("Back");
    await step(CHOICE);
    expect(screen.getByText(/The demo data is loaded/)).toBeInTheDocument();
  });

  // P24.11 (X-31): the admin setup page (P16.15) did the password and the key; the wizard keeps only what a
  // human must do and shows the agent's steps as progress read from the setup state (setup_status).
  it("keeps only the human steps once the admin setup page did them, agent first", async () => {
    const panel = signedInPanel();
    panel.keyServed = true;
    panel.keyConfirmed = true;
    renderPanel(panel);
    await step(CHOICE);
    const progress = screen.getByRole("navigation", { name: "Setup progress" });
    expect(within(progress).queryByText("Admin password")).toBeNull();
    expect(within(progress).queryByText("Encryption key")).toBeNull();
    expect(screen.queryByLabelText("Password")).toBeNull();
    // connect the agent first: token-less helper lines, the same as the first-start banner prints
    const sections = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(sections.slice(0, 3)).toEqual([
      "1. Connect your agent",
      "2. Ask your agent",
      "What your agent does",
    ]);
    click("Copy Claude Code command");
    expect(writeText).toHaveBeenLastCalledWith(
      `claude mcp add-json mia '{"type": "http", "url": "http://127.0.0.1:8080/mcp", "headersHelper": "docker exec mia agent-header"}'`,
    );
    click("Copy Codex config");
    expect(writeText).toHaveBeenLastCalledWith(
      '# ~/.codex/config.toml\n[mcp_servers.mia]\nurl = "http://127.0.0.1:8080/mcp"\nhttp_headers_helper = "docker exec mia agent-header"',
    );
    expect(screen.queryByText(/mia_secret_token/)).toBeNull();
    click("Copy What to ask your agent");
    expect(writeText).toHaveBeenLastCalledWith("Set up MIA for my apps.");
    // nothing done yet: every agent step waits, each with what to ask in plain words
    const list = screen.getByRole("list", { name: "What your agent does" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((row) => row.dataset.agentStep)).toEqual([
      "mode",
      "first_project",
      "apps",
      "sources",
      "repository",
    ]);
    expect(rows.map((row) => row.dataset.state)).toEqual([
      "waiting",
      "waiting",
      "waiting",
      "waiting",
      "waiting",
    ]);
    expect(rows[0]).toHaveTextContent(
      "Waiting for your agent · Ask your agent to set up MIA for your apps, or to load the demo data.",
    );
    expect(rows[3]).toHaveTextContent("You type each key on a MIA page it opens for you.");
    expect(list).not.toHaveTextContent(/setup_step|connection_create|project_repo_add/);
    expect(button("Continue")).toBeDisabled();
    expect(button("Continue")).toHaveAccessibleDescription(
      "Continue opens once your agent has created the first project.",
    );

    // the agent works over MCP: the list follows the setup state without a reload
    panel.mode = "connect";
    panel.projectId = "p-abc";
    panel.projectName = "Проект 東京";
    panel.apps.push({ platform: "ios", name: "東京", bundle_id: "com.example.tokyo" });
    await waitFor(
      () => {
        expect(
          within(list)
            .getAllByRole("listitem")
            .map((row) => row.dataset.state),
        ).toEqual(["done", "done", "done", "waiting", "waiting"]);
      },
      { timeout: 12_000 },
    );
    // the project's name renders whole, as text
    const project = list.querySelector('[data-agent-step="first_project"]') as HTMLElement;
    expect(project).toHaveTextContent("First project: Проект 東京");
    expect(button("Continue")).toBeEnabled();
    click("Continue");
    await step("Keep your agent connected");
  }, 30_000);

  // KARAR review r1: a connection the agent made whose key the human has not saved yet is no source; the
  // Sources line keeps waiting (with what to ask) until the key is saved on the page the agent opened.
  it("keeps Sources waiting while the agent's connection still waits for its key", async () => {
    const panel = signedInPanel();
    panel.keyServed = true;
    panel.keyConfirmed = true;
    panel.mode = "connect";
    panel.projectId = "p-abc";
    panel.apps.push({ platform: "ios", name: "Notes", bundle_id: "com.example.notes" });
    panel.connections = [
      {
        connection_id: "c-1",
        display_name: "Example Revenue",
        level: "project",
        owner_project_id: "p-abc",
        status: "active",
        credential_set: false,
        needs_sign_in: false,
        expires_at: null,
      },
    ];
    renderPanel(panel, "/setup?step=4");
    await step(CHOICE);
    const list = screen.getByRole("list", { name: "What your agent does" });
    const sources = () => list.querySelector('[data-agent-step="sources"]') as HTMLElement;
    await waitFor(() => {
      expect(list.querySelector('[data-agent-step="apps"]')).toHaveAttribute("data-state", "done");
    });
    // the project and its connections have answered: still waiting for the key
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(sources()).toHaveAttribute("data-state", "waiting");
    expect(sources()).toHaveTextContent("Ask your agent to connect your sources.");

    // the human saves the key: the next poll marks Sources done
    const [connection] = panel.connections;
    if (connection !== undefined) connection.credential_set = true;
    await waitFor(
      () => {
        expect(sources()).toHaveAttribute("data-state", "done");
      },
      { timeout: 12_000 },
    );
  }, 30_000);

  it("keeps today's steps 5-7 reachable under Set up by hand", async () => {
    const panel = projectPanel();
    panel.projectId = null;
    renderPanel(panel);
    await step(CHOICE);
    const byHand = screen.getByText("Set up by hand").closest("details") as HTMLElement;
    expect(byHand).not.toHaveAttribute("open");
    fireEvent.click(screen.getByText("Set up by hand"));
    expect(byHand).toHaveAttribute("open");
    click("Set up my apps");
    await step("First project");
    expect(panel.mode).toBe("connect");
    const progress = screen.getByRole("navigation", { name: "Setup progress" });
    expect(within(progress).getByRole("list", { name: "Or set up by hand" })).toHaveTextContent(
      "First project",
    );
  });

  // P24.36 (INDIE-12, OPS-15): the stepper numbers the agent path 1-6 and the by-hand path apart.
  it("numbers the agent path Welcome 1 to Done 6 and gives the by-hand steps no digit", async () => {
    // a fresh install: every step ahead shows its number, Welcome to Done read 1 to 6 in order
    renderPanel(new FakePanel());
    await step("Welcome");
    const agentMarkers = () =>
      Array.from(
        screen
          .getByRole("navigation", { name: "Setup progress" })
          .querySelectorAll<HTMLElement>('[data-step-marker][data-path="agent"]'),
      );
    expect(agentMarkers().map((m) => m.textContent)).toEqual(["1", "2", "3", "4", "5", "6"]);
    cleanup();
    // on step 4 (the password and key done on the admin page, so hidden) the agent steps keep their place
    const panel = projectPanel();
    panel.projectId = null;
    renderPanel(panel, "/setup?step=4");
    await step(CHOICE);
    const progress = screen.getByRole("navigation", { name: "Setup progress" });
    expect(agentMarkers().map((m) => m.dataset.position)).toEqual(["1", "4", "5", "6"]);
    expect(
      agentMarkers()
        .map((m) => m.textContent)
        .slice(1),
    ).toEqual(["4", "5", "6"]);
    const byHand = within(progress).getByRole("list", { name: "Or set up by hand" });
    expect(within(byHand).getAllByRole("listitem")).toHaveLength(3);
    expect(byHand.querySelectorAll("[data-step-marker]")).toHaveLength(3);
    for (const marker of byHand.querySelectorAll<HTMLElement>("[data-step-marker]"))
      expect(marker.textContent).not.toMatch(/\d/);
    expect(byHand).toHaveTextContent("(instead of step 4)");
  });

  it("names the step in the header by the path the human is on", async () => {
    const agent = projectPanel();
    agent.mode = "demo";
    agent.demo = "done";
    renderPanel(agent, "/setup?step=8");
    await step("Keep your agent connected");
    expect(screen.getByText("MIA setup · Step 5 of 6")).toBeInTheDocument();
    cleanup();
    const byHand = projectPanel();
    byHand.projectId = null;
    byHand.mode = "connect";
    renderPanel(byHand, "/setup?step=5");
    await step("First project");
    expect(screen.getByText("MIA setup · Set up by hand · 1 of 3")).toBeInTheDocument();
  });

  it("keeps each agent step's icon beside its text, never wrapped above it", async () => {
    const panel = projectPanel();
    panel.projectId = null;
    renderPanel(panel, "/setup?step=4");
    await step(CHOICE);
    const rows = document.querySelectorAll<HTMLElement>("[data-agent-step]");
    expect(rows.length).toBeGreaterThan(0);
    for (const row of rows) {
      expect(row.className).not.toMatch(/flex-wrap/);
      expect(row.querySelector("svg")?.getAttribute("class")).toMatch(/\bshrink-0\b/);
    }
  });

  it("lists the demo load as the agent's step and the project steps as not needed", async () => {
    const panel = projectPanel();
    panel.projectId = null;
    panel.mode = "demo";
    panel.demo = "failed";
    renderPanel(panel, "/setup?step=4");
    await step(CHOICE);
    const list = screen.getByRole("list", { name: "What your agent does" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((row) => [row.dataset.agentStep, row.dataset.state])).toEqual([
      ["mode", "done"],
      ["demo_load", "failed"],
      ["first_project", "not_needed"],
      ["apps", "not_needed"],
      ["sources", "not_needed"],
      ["repository", "not_needed"],
    ]);
    expect(rows[1]).toHaveTextContent(
      "Failed; ask your agent to try again · Ask your agent to load the demo data.",
    );
    expect(button("Try the demo data again")).toBeInTheDocument();
  });

  it("opens a step from the URL, never past where the setup stands", async () => {
    const panel = signedInPanel();
    renderPanel(panel, "/setup?step=8");
    await step("Encryption key");
  });

  // P24.59 (INDIE-07): step 4 is the one "Connect your agent"; step 8 says what keeps the agent connected.
  it("names step 8 Agent access, headed Keep your agent connected", async () => {
    const panel = projectPanel();
    panel.mode = "demo";
    panel.demo = "done";
    renderPanel(panel, "/setup?step=8");
    await step("Keep your agent connected");
    const progress = screen.getByRole("navigation", { name: "Setup progress" });
    expect(progress.querySelector('[aria-current="step"]')).toHaveTextContent("Agent access");
    expect(progress).not.toHaveTextContent("Connect your agent");
  });

  // P24.59 (INDIE-07): a helper token is a setup principal that dies at completion, so it never lets the
  // owner finish; the local agent grant or a kind "token" token does.
  it("finishes step 8 only with the local agent allowed or a token, never a helper token", async () => {
    const panel = projectPanel();
    panel.mode = "demo";
    panel.demo = "done";
    panel.helperTokens = 1;
    renderPanel(panel, "/setup?step=8");
    await step("Keep your agent connected");
    const machine = await screen.findByRole("region", {
      name: "This machine (Claude Code, Codex)",
    });
    expect(
      within(machine).getByText(
        "After setup, agent-header makes a token only if you allow it here.",
      ),
    ).toBeInTheDocument();
    expect(within(machine).getByRole("button", { name: "Allow this agent" })).toBeInTheDocument();
    const others = screen.getByRole("region", { name: "Other clients (optional)" });
    expect(within(others).getByLabelText("Token name")).toBeInTheDocument();
    expect(button("Finish setup")).toBeDisabled();
    // allowing the agent here is enough to finish
    fireEvent.click(within(machine).getByRole("button", { name: "Allow this agent" }));
    expect(await within(machine).findByText(/^Allowed: Read data/)).toBeInTheDocument();
    await waitFor(() => {
      expect(button("Finish setup")).toBeEnabled();
    });
    expect(panel.tokenRequests).toEqual([]);
  });

  it("finishes step 8 with a live grant and no token", async () => {
    const panel = projectPanel();
    panel.mode = "demo";
    panel.demo = "done";
    panel.grant = true;
    renderPanel(panel, "/setup?step=8");
    await step("Keep your agent connected");
    const machine = await screen.findByRole("region", {
      name: "This machine (Claude Code, Codex)",
    });
    expect(await within(machine).findByText("Allowed: Read data")).toBeInTheDocument();
    expect(within(machine).queryByRole("button", { name: "Allow this agent" })).toBeNull();
    await waitFor(() => {
      expect(button("Finish setup")).toBeEnabled();
    });
  });

  // Regression (E-06): "Finish setup" was enabled before any token existed.
  it("enables Finish setup only after a token exists", async () => {
    const panel = projectPanel();
    panel.mode = "connect";
    renderPanel(panel, "/setup?step=6");
    await step("Sources");
    fireEvent.click(await screen.findByRole("button", { name: "Skip for now" }));
    await step("GitHub");
    click("Skip for now");
    await step("Keep your agent connected");
    await screen.findByLabelText("Token name");
    expect(button("Finish setup")).toBeDisabled();
    expect(button("Finish setup")).toHaveAccessibleDescription(
      "Allow the agent on this machine or create a token: after setup your agent can't reach MIA without one.",
    );
    fireEvent.click(button("Finish setup"));
    expect(panel.completed).toBe(false);
    click("Create token");
    await screen.findByText(/Copy this token now/);
    expect(button("Finish setup")).toBeEnabled();
  });

  // Regression (P13 review r1): ChatGPT signs in with OAuth and gets no token to create, yet Finish setup
  // waited for a panel token, so an OAuth-only agent could not finish the setup.
  it("enables Finish setup for an agent that signs in with OAuth instead of a token", async () => {
    const panel = projectPanel();
    panel.mode = "demo";
    panel.demo = "done";
    panel.publicUrl = "https://mia.example.com";
    // its call arrives with its OAuth token, which the panel's token list never shows
    panel.calls = [{ called_at: new Date().toISOString(), token_name: "ChatGPT" }];
    renderPanel(panel);
    await step("Keep your agent connected");
    await screen.findByLabelText("Token name");
    expect(button("Finish setup")).toBeDisabled();
    fireEvent.click(screen.getByRole("radio", { name: "ChatGPT" }));
    expect(screen.queryByLabelText("Token name")).toBeNull();
    expect(await screen.findByText(/signs in to MIA with your panel password/)).toBeInTheDocument();
    expect(button("Finish setup")).toBeEnabled();
    expect(panel.tokenRequests).toEqual([]);
    click("Finish setup");
    await step("Done");
    expect(panel.completed).toBe(true);
    const checklist = screen.getByRole("region", { name: "Setup checklist" });
    expect(await within(checklist).findByText(/^Agent connected · last call/)).toBeInTheDocument();
    expect(within(checklist).queryByText("Agent: no token yet")).toBeNull();
  });

  it("enables Finish setup for a token made earlier", async () => {
    const panel = projectPanel();
    panel.mode = "demo";
    panel.demo = "done";
    panel.tokens = 1;
    renderPanel(panel);
    await step("Keep your agent connected");
    await waitFor(() => {
      expect(button("Finish setup")).toBeEnabled();
    });
  });

  it("says the agent is connected on Done once its first call arrives (V-06)", async () => {
    const panel = projectPanel();
    panel.mode = "demo";
    panel.demo = "done";
    panel.completed = true;
    panel.tokens = 1;
    panel.calls = [
      { called_at: new Date().toISOString(), token_name: "Claude Code on this computer" },
    ];
    renderPanel(panel, "/setup?step=9");
    await step("Done");
    const checklist = screen.getByRole("region", { name: "Setup checklist" });
    expect(await within(checklist).findByText(/^Agent connected · last call/)).toBeInTheDocument();
    expect(within(checklist).queryByText(/waiting for your agent/)).toBeNull();
  });

  it("does not call the setup-time helper a connected agent before the human allowed it (P12.09)", async () => {
    const panel = projectPanel();
    panel.mode = "demo";
    panel.demo = "done";
    panel.completed = true;
    panel.calls = [
      { called_at: new Date().toISOString(), token_name: "agent-header", local: true },
    ];
    renderPanel(panel, "/setup?step=9");
    await step("Done");
    const checklist = screen.getByRole("region", { name: "Setup checklist" });
    expect(await within(checklist).findByText("Agent: no token yet")).toBeInTheDocument();
    expect(within(checklist).queryByText(/^Agent connected/)).toBeNull();
  });

  it("does not tick optional steps the owner skipped on the rail (V-06)", async () => {
    const panel = projectPanel();
    panel.mode = "connect";
    renderPanel(panel, "/setup?step=6");
    await step("Sources");
    fireEvent.click(await screen.findByRole("button", { name: "Skip for now" }));
    await step("GitHub");
    click("Skip for now");
    await step("Keep your agent connected");
    const progress = screen.getByRole("navigation", { name: "Setup progress" });
    await waitFor(() => {
      expect(within(progress).getAllByText("(skipped)")).toHaveLength(2);
    });
    for (const name of ["Sources", "GitHub"]) {
      const link = within(progress).getByRole("link", { name: new RegExp(`^${name}`) });
      expect(link).toHaveTextContent(`${name} (skipped)`);
      expect(link).not.toHaveTextContent("(completed)");
    }
    expect(within(progress).getByRole("link", { name: /^First project/ })).toHaveTextContent(
      "(completed)",
    );
  });

  // Regression (E-10): Sign out showed only on the last step because the auth status stayed cached.
  it("shows Sign out right after the password is saved", async () => {
    const panel = new FakePanel();
    renderPanel(panel, "/setup?step=2");
    await step("Admin password");
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
    type("Setup code", SETUP_CODE);
    type("Password", PASSWORD);
    type("Repeat the password", PASSWORD);
    click("Save password");
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeInTheDocument();
    // the step keeps its state: the two-factor offer is still there
    expect(screen.getByText("The password is saved and you are signed in.")).toBeInTheDocument();
    click("Skip for now");
    await step("Encryption key");
    expect(button("Sign out")).toBeInTheDocument();
  });

  // Regression (P11.18, owner's pilot run): "Save and exit" signed out, so signing in again only
  // reopened the same step. "Finish later" keeps the session and opens the panel instead.
  it("finishes later: keeps the session and opens Projects with Continue setup", async () => {
    const panel = projectPanel();
    panel.mode = "connect";
    const router = renderPanel(panel);
    await step("Sources");
    expect(screen.queryByRole("button", { name: "Save and exit" })).toBeNull();
    click("Skip for now");
    await step("GitHub");
    // Sign out stays in the wizard's frame; "Finish later" is not a sign-out
    expect(button("Sign out")).toBeInTheDocument();
    expect(button("Finish later")).toHaveAccessibleDescription(
      "Your progress is saved. Continue setup from the Projects page whenever you like.",
    );
    click("Finish later");

    expect(await screen.findByRole("heading", { level: 1, name: "Projects" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/projects");
    expect(panel.signOuts).toBe(0);
    expect(panel.signedIn).toBe(true);
    await expectAccessible();
    // "Continue setup" is the first item of the checklist and returns to the step the owner left
    const checklist = await screen.findByRole("list", { name: "Setup steps" });
    const [first] = within(checklist).getAllByRole("listitem");
    if (first === undefined) throw new Error("the setup checklist is empty");
    expect(first).toHaveTextContent("Setup wizard: set up by hand, 3 of 3, GitHub");
    const resume = within(first).getByRole("link", { name: "Continue setup" });
    expect(resume).toHaveAttribute("href", "/setup?step=7");
    fireEvent.click(resume);
    await step("GitHub");
    expect(router.state.location.search).toEqual({ step: 7 });
  });

  it("sends the home page back to the wizard once the owner continued the setup", async () => {
    const panel = projectPanel();
    panel.mode = "connect";
    const router = renderPanel(panel);
    await step("Sources");
    click("Finish later");
    await screen.findByRole("link", { name: "Continue setup" });
    fireEvent.click(screen.getByRole("link", { name: "Continue setup" }));
    await step("Sources");
    // back in the wizard, the home page sends an unfinished setup to the wizard again
    void router.navigate({ to: "/" });
    await step("Sources");
    expect(router.state.location.pathname).toBe("/setup");
  });

  it("asks a signed-out owner to sign in, then resumes where the setup stands", async () => {
    const panel = projectPanel();
    panel.signedIn = false;
    panel.mode = "demo";
    panel.demo = "done";
    renderPanel(panel);

    await step("Sign in to continue the setup");
    type("Password", PASSWORD);
    click("Sign in");
    await step("Keep your agent connected");
  });

  it("sends the home page to the wizard until the setup is complete", async () => {
    const panel = new FakePanel();
    renderPanel(panel, "/");
    await step("Welcome");
  });
});

// P24.64 (XF-05, XF-16): on a phone the stepper is one row; the focused heading has no box; links underline.
describe("setup wizard on a phone", () => {
  function narrowScreen() {
    vi.stubGlobal(
      "matchMedia",
      vi.fn(
        (query: string) =>
          ({
            matches: query === "(max-width: 767px)",
            media: query,
            addEventListener: () => undefined,
            removeEventListener: () => undefined,
          }) as unknown as MediaQueryList,
      ),
    );
  }
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("folds the stepper into one row that opens the full list", async () => {
    narrowScreen();
    const panel = projectPanel();
    panel.projectId = null;
    renderPanel(panel, "/setup?step=4");
    await step(CHOICE);
    const compact = document.querySelectorAll<HTMLDetailsElement>("details[data-stepper-compact]");
    expect(compact).toHaveLength(1);
    const row = compact[0] as HTMLDetailsElement;
    expect(row.open).toBe(false);
    const summary = row.querySelector("summary");
    expect(summary?.querySelector("[data-stepper-summary]")).toHaveTextContent(
      /^Step 4 of 6 · Your agent sets up$/,
    );
    expect(summary).toHaveTextContent("Show all steps");
    const navs = screen.getAllByRole("navigation", { name: "Setup progress", hidden: true });
    expect(navs).toHaveLength(1);
    expect(row.contains(navs[0] as HTMLElement)).toBe(true);
    fireEvent.click(summary as HTMLElement);
    expect(row.open).toBe(true);
    // Finish later stays under the row as the phone's way out
    expect(row.contains(button("Finish later"))).toBe(false);
  });

  it("names a by-hand step in the row by its own path", async () => {
    narrowScreen();
    const panel = projectPanel();
    panel.mode = "connect";
    renderPanel(panel, "/setup?step=6");
    await step("Sources");
    expect(document.querySelector("[data-stepper-summary]")).toHaveTextContent(
      /^Set up by hand · 2 of 3 · Sources$/,
    );
  });

  it("keeps the full list open, with no row, on a wide screen", async () => {
    const panel = projectPanel();
    panel.projectId = null;
    renderPanel(panel, "/setup?step=4");
    await step(CHOICE);
    expect(document.querySelector("details[data-stepper-compact]")).toBeNull();
    expect(document.querySelector("[data-stepper-summary]")).toBeNull();
    expect(screen.getByRole("navigation", { name: "Setup progress" })).toBeVisible();
  });

  it("moves focus to the new step's heading, which draws no focus box", async () => {
    renderPanel(new FakePanel());
    await step("Welcome");
    click("Start setup");
    const heading = await step("Admin password");
    await waitFor(() => {
      expect(document.activeElement).toBe(heading);
    });
    expect(heading.id).toBe("setup-step-heading");
    expect(heading.className).toContain("focus:outline-none");
  });

  it("underlines the link to Agents on the Done step", async () => {
    const panel = projectPanel();
    panel.mode = "demo";
    panel.demo = "done";
    panel.completed = true;
    renderPanel(panel, "/setup?step=9");
    await step("Done");
    const link = await screen.findByRole("link", { name: "Create token" });
    expect(link).toHaveAttribute("href", "/agents");
    expect(link).toHaveClass("underline");
    expect(link.className).not.toContain("hover:underline");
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
  const closed = { ...base, master_key: { ...base.master_key, downloadable: false } };
  const project = { ...closed, project_id: "p-1" };

  it("maps the server's progress to a step", () => {
    expect(resumeStep({ ...auth, setup_required: true }, null)).toBe(1);
    expect(resumeStep(auth, base)).toBe(3);
    // P13.22: the choice comes right after the key
    expect(resumeStep(auth, closed)).toBe(4);
    expect(
      resumeStep(auth, { ...closed, mode: "demo", demo: { status: "running", error: null } }),
    ).toBe(4);
    expect(
      resumeStep(auth, { ...closed, mode: "demo", demo: { status: "failed", error: "x" } }),
    ).toBe(4);
    expect(
      resumeStep(auth, { ...closed, mode: "demo", demo: { status: "done", error: null } }),
    ).toBe(8);
    expect(resumeStep(auth, { ...closed, mode: "connect" })).toBe(5);
    expect(resumeStep(auth, { ...project, mode: "connect" })).toBe(6);
    expect(resumeStep(auth, { ...base, completed: true })).toBe(9);
  });

  it("keeps installs from the older step orders", () => {
    // P13.06 order: a project before the choice resumes at the choice
    expect(resumeStep(auth, project)).toBe(4);
    expect(
      resumeStep(auth, { ...project, mode: "demo", demo: { status: "done", error: null } }),
    ).toBe(8);
  });
});

describe("previousStep and shownStep", () => {
  it("skips the source steps in demo mode and never goes before step 1", () => {
    expect(previousStep(1, false)).toBeNull();
    expect(previousStep(8, false)).toBe(7);
    expect(previousStep(8, true)).toBe(4);
    // P13.27 (R-23): Done is the end of the wizard, without Back
    expect(previousStep(9, false)).toBeNull();
    expect(previousStep(9, true)).toBeNull();
    expect(previousStep(5, false)).toBe(4);
    expect(shownStep(undefined, 6, false)).toBe(6);
    expect(shownStep(9, 6, false)).toBe(6);
    expect(shownStep(6, 8, true)).toBe(8);
    expect(shownStep(5, 4, true)).toBe(4);
    expect(shownStep(2, 8, false)).toBe(2);
  });
});

describe("demoWindowLabel", () => {
  it("shows the UTC days the demo covers, and nothing before the window is fixed", () => {
    expect(demoWindowLabel({ window_start: "2025-12-21", window_end: "2026-12-20" })).toBe(
      "Demo data: 2025-12-21 – 2026-12-20 (UTC)",
    );
    expect(demoWindowLabel({ window_start: "2027-03-01", window_end: "2028-02-29" })).toBe(
      "Demo data: 2027-03-01 – 2028-02-29 (UTC)",
    );
    expect(demoWindowLabel({ window_start: null, window_end: null })).toBeNull();
    expect(demoWindowLabel({})).toBeNull();
    expect(demoWindowLabel(undefined)).toBeNull();
    expect(demoWindowLabel({ window_start: "2026-13-01", window_end: "2026-12-20" })).toBeNull();
  });
});
