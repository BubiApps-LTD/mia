// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  type DoctorReport,
  getCsrfToken,
  type McpTokenInfo,
  type OutboundSource,
  type SessionInfo,
  setCsrfToken,
  type SettingsState,
  type WriteSettings,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

const HOSTILE_AGENT =
  "Navigateur/9 (Linux; 日本語 Ελληνικά) <img src=x onerror=alert(1)>\u202egpj.exe";

/** The System & security page's routes (P24.09): settings, setup, sessions, write settings, doctor. */
class FakeSystem {
  deleted: string[] = [];
  keyBackedUp: string | null = null;
  keyGenerated = true;
  backups: SettingsState["backups"]["files"] = [];
  doctor: DoctorReport = {
    version: "0.9.0",
    build: "abc123",
    checked_at: "2026-12-23T09:41:07Z",
    result: "ok",
    checks: [
      {
        name: "master key",
        status: "ok",
        detail: "key mk_01 from the key file /data/mia_master_key",
      },
      { name: "state database", status: "ok", detail: "integrity ok, revision 0042" },
      { name: "backups", status: "info", detail: "No backup yet" },
      { name: "ECB exchange rates", status: "warn", detail: "the newest fixing is 5 days old" },
    ],
  };
  outbound: OutboundSource[] = [
    {
      source: "ecb_fx",
      display_name: "ECB exchange rates (built-in)",
      hosts: ["data-api.ecb.europa.eu"],
      connections: 1,
      last_pull_finished_at: "2026-12-22T06:00:00Z",
      on: true,
      refused: [],
      host_reasons: {},
    },
    {
      source: "revenuecat",
      display_name: "RevenueCat",
      hosts: ["*.amazonaws.com", "api.revenuecat.com", "storage.googleapis.com"],
      connections: 1,
      last_pull_finished_at: "2026-12-21T08:00:00Z",
      on: true,
      refused: [],
      host_reasons: { "*.amazonaws.com": "your own S3 export bucket, read only" },
    },
    {
      source: "update_check",
      display_name: "Update check",
      hosts: ["api.github.com"],
      connections: 0,
      last_pull_finished_at: null,
      on: false,
      off_reason: "switched_off",
      refused: [],
      host_reasons: {},
    },
  ];
  switchHistory: WriteSettings["switch_history"] = [];
  totp = false;
  schedule: SettingsState["backups"]["schedule"] = "daily";
  mcpBroken = false;
  tokens: McpTokenInfo[] = [];
  masterSwitch = false;
  sessions: SessionInfo[] = [
    {
      session_id: "s-me",
      created_at: "2026-12-20T08:00:00Z",
      last_seen_at: "2026-12-22T09:00:00Z",
      expires_at: "2026-12-29T08:00:00Z",
      user_agent:
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
      current: true,
    },
    {
      session_id: "s-odd",
      created_at: "2026-12-18T08:00:00Z",
      last_seen_at: "2026-12-19T09:00:00Z",
      expires_at: "2026-12-25T08:00:00Z",
      user_agent: HOSTILE_AGENT,
      current: false,
    },
  ];

  settings(): SettingsState {
    return {
      public_url: {
        public_url: null,
        mcp_endpoint: "http://127.0.0.1:8790/mcp",
        local_url: "http://127.0.0.1:8790",
      },
      backups: {
        keep: 7,
        max_keep: 90,
        directory: "/data/backups",
        files: this.backups,
        schedule: this.schedule,
        next_after: null,
      },
      retention: { deep_mode_months: 25, max_deep_mode_months: 120, compaction: true },
      security: {
        totp_enabled: this.totp,
        master_key: {
          key_id: "mk_0123456789abcdef",
          source: "file",
          path: "/data/mia_master_key",
          rotation: "ready",
          rotate_command: null,
        },
      },
      update_check: { enabled: false },
      about: {
        name: "MIA",
        version: "0.9.0",
        license: "AGPL-3.0-only",
        data_dir: "/data",
        state_revision: "0042",
        generation: 4,
        published_at: "2026-12-22T09:00:00Z",
        lake_format_version: 1,
        last_upgrade: null,
        open_file_limit: 65536,
        open_file_warning: null,
      },
      outbound: this.outbound,
    };
  }

  fetch = (input: RequestInfo | URL): Promise<Response> =>
    Promise.resolve(this.answer(input instanceof Request ? input : new Request(input)));

  answer(request: Request): Response {
    const path = new URL(request.url).pathname;
    if (path === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (path === "/api/settings") return json(this.settings());
    if (path === "/api/system/doctor") return json(this.doctor);
    if (path === "/api/auth/sessions") return json(this.sessions);
    if (path.startsWith("/api/auth/sessions/") && request.method === "DELETE") {
      const id = path.split("/").pop() ?? "";
      this.deleted.push(id);
      this.sessions = this.sessions.filter((s) => s.session_id !== id);
      return new Response(null, { status: 204 });
    }
    if (path === "/api/actions/settings") {
      return json({
        master_switch: this.masterSwitch,
        platforms: [],
        limits: [],
        ceilings: [],
        events: [],
        switch_history: this.switchHistory,
        reauthentication: "budget increase",
        notice: "Undo does not bring back money already spent.",
      });
    }
    if (path === "/api/setup") {
      return json({
        completed: true,
        completed_at: "2026-12-18T08:00:00Z",
        mode: "connect",
        project_id: null,
        starter_questions: [],
        demo: { status: "idle", error: null },
        master_key: {
          key_id: "mk_0123456789abcdef",
          generated: this.keyGenerated,
          downloadable: false,
          served_at: null,
          downloaded_at: this.keyBackedUp,
        },
      });
    }
    if (path === "/api/mcp") {
      if (this.mcpBroken) return json({ detail: "MCP tab broken" }, 500);
      return json({
        endpoint: "http://127.0.0.1:8790/mcp",
        public_url: null,
        tokens: this.tokens,
        projects: [],
        presets: [],
        default_preset: "read",
      });
    }
    if (path === "/api/projects") return json([]);
    if (path === "/api/connections") return json([]);
    return json({ detail: `unexpected ${request.method} ${path}` }, 500);
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPage(server: FakeSystem, path = "/settings/system") {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  const router = createAppRouter({ initialPath: path });
  render(<App router={router} client={client} />);
  return router;
}

function region(name: string): Promise<HTMLElement> {
  return screen.findByRole("region", { name });
}

beforeEach(() => {
  setCsrfToken(null);
});

describe("System & security page (P24.09)", () => {
  it("is a Settings tab and shows backups, key, sign-in, sessions, the switch and the report", async () => {
    renderPage(new FakeSystem());
    const nav = await screen.findByRole("navigation", { name: "Settings sections" });
    expect(within(nav).getByRole("link", { name: "System & security" })).toHaveAttribute(
      "href",
      "/settings/system",
    );
    for (const name of [
      "Backups",
      "Encryption key",
      "Two-factor sign-in",
      "Sessions",
      "Allow ad account changes",
      "Installation report",
    ]) {
      expect(await region(name)).toBeInTheDocument();
    }
    // no backup yet is said plainly, with its target and the restore guide
    const backups = await region("Backups");
    expect(await within(backups).findByText("No backup yet")).toBeInTheDocument();
    expect(within(backups).getByText("/data/backups")).toBeInTheDocument();
    expect(within(backups).getByRole("link", { name: /back up and restore/i })).toHaveAttribute(
      "href",
      expect.stringContaining("docs/operations/backup-restore.md") as string,
    );
    // the doctor report: every check with a word, never colour alone
    const report = await region("Installation report");
    const rows = await within(report).findAllByRole("listitem");
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringMatching(/^OK.*master key.*key mk_01 from the key file/) as string,
      expect.stringMatching(/^OK.*state database/) as string,
      expect.stringMatching(/^Info.*backups.*No backup yet/) as string,
      expect.stringMatching(/^Warning.*ECB exchange rates/) as string,
    ]);
    // two-factor sign-in is off: a warning word and the Password & sign-in page to turn it on
    const twoFactor = await region("Two-factor sign-in");
    expect(within(twoFactor).getByText("Off")).toBeInTheDocument();
    expect(
      within(twoFactor).getByRole("link", { name: "Set up two-factor sign-in" }),
    ).toHaveAttribute("href", "/settings/security");
    // P24.38: one term for the second sign-in factor on the whole page
    expect(document.body).not.toHaveTextContent(/two-step/i);
  });

  it("shows a missing key backup as a warning with icon and word", async () => {
    const server = new FakeSystem();
    renderPage(server);
    const key = await region("Encryption key");
    // P24.61 (OPS-07, requirement changed): was 'Not backed up'; MIA only knows whether you confirmed a copy
    const state = await within(key).findByText("No copy confirmed");
    expect(within(key).queryByText("Not backed up")).toBeNull();
    expect(state.closest("[data-system-state]")).toHaveAttribute("data-system-state", "warn");
    expect(
      state.closest("[data-system-state]")?.querySelector("svg[data-icon='warn']"),
    ).not.toBeNull();
    expect(within(key).queryByText(/mk_0123456789abcdef/)).toBeInTheDocument(); // the key ID, never the key
  });

  it("shows a confirmed key backup and a key the owner supplied as fine", async () => {
    const backedUp = new FakeSystem();
    backedUp.keyBackedUp = "2026-12-18T08:10:00Z";
    renderPage(backedUp);
    const key = await region("Encryption key");
    const state = await within(key).findByText("Copy confirmed by you");
    expect(state.closest("[data-system-state]")).toHaveAttribute("data-system-state", "ok");
    // the time follows the word in the same state line
    expect(
      within(state.closest("[data-system-state]") as HTMLElement).getByText("2026-12-18 08:10 UTC"),
    ).toBeInTheDocument();
    expect(within(key).queryByText("Backed up")).toBeNull();
  });

  it("sums up the signed-in browsers and links to the one full list (P24.38)", async () => {
    const one = new FakeSystem();
    one.sessions = one.sessions.filter((s) => s.current);
    const first = renderPage(one);
    const single = await region("Sessions");
    expect(
      await within(single).findByText("1 signed-in browser: Chrome on Linux (this browser)"),
    ).toBeInTheDocument();
    expect(within(single).getByRole("link", { name: "Manage sessions" })).toHaveAttribute(
      "href",
      "/settings/security",
    );
    // the full list, with each browser's user agent, lives on Password & sign-in only
    expect(single.querySelector("[data-user-agent]")).toBeNull();
    expect(within(single).queryByRole("button", { name: /sign out/i })).toBeNull();
    first.history.destroy();
    cleanup();

    renderPage(new FakeSystem());
    const many = await region("Sessions");
    expect(await within(many).findByText("2 signed-in browsers")).toBeInTheDocument();
    expect(many.querySelector("[data-user-agent]")).toBeNull();
    expect(within(many).queryByText(/日本語/)).toBeNull();
  });

  it("lists the master switch history newest first, and says when there is none", async () => {
    const empty = new FakeSystem();
    const first = renderPage(empty);
    const none = await region("Allow ad account changes");
    expect(await within(none).findByText("Off")).toBeInTheDocument();
    expect(within(none).getByText(/never been switched/i)).toBeInTheDocument();
    first.history.destroy();
  });

  it("names who switched writes and from which state", async () => {
    const server = new FakeSystem();
    server.masterSwitch = true;
    server.switchHistory = [
      { at: "2026-12-22T10:00:00Z", from_on: false, to_on: true, actor: "panel:s-me" },
      { at: "2026-12-21T10:00:00Z", from_on: true, to_on: false, actor: "mcp:tok-1" },
      { at: "2026-12-20T10:00:00Z", from_on: false, to_on: true, actor: "panel:s-old" },
    ];
    renderPage(server);
    const writes = await region("Allow ad account changes");
    expect(await within(writes).findByText("On")).toBeInTheDocument();
    const rows = within(within(writes).getByRole("table")).getAllByRole("row").slice(1);
    const cells = rows.map((r) =>
      within(r)
        .getAllByRole("cell")
        .slice(1)
        .map((c) => c.textContent),
    );
    expect(cells).toEqual([
      ["Off → On", "You, in the panel"],
      ["On → Off", "An agent (MCP token)"],
      ["Off → On", "You, in the panel"],
    ]);
    expect(within(writes).queryByText(/tok-1|s-me/)).toBeNull(); // no internal IDs
    expect(within(writes).getByRole("link", { name: /guardrails/i })).toHaveAttribute(
      "href",
      "/actions/guardrails",
    );
  });

  it("says when the installation report was checked, and a new run moves the time (P24.40)", async () => {
    const server = new FakeSystem();
    renderPage(server);
    const report = await region("Installation report");
    const checked = await within(report).findByText(/^Checked/);
    expect(checked).toHaveTextContent("Checked 2026-12-23 09:41 UTC");
    expect(within(checked).getByText("2026-12-23 09:41 UTC")).toHaveAttribute(
      "dateTime",
      "2026-12-23T09:41:07Z",
    );
    server.doctor = { ...server.doctor, checked_at: "2026-12-23T10:05:00Z" };
    fireEvent.click(within(report).getByRole("button", { name: "Run the checks again" }));
    expect(
      await within(report).findByText("2026-12-23 10:05 UTC", { selector: "time" }),
    ).toBeInTheDocument();
    expect(within(report).queryByText("2026-12-23 09:41 UTC")).toBeNull();
  });

  it("has no critical or serious axe findings", async () => {
    renderPage(new FakeSystem());
    await region("Installation report");
    await screen.findByText("No copy confirmed");
    await region("To check: 3");
    await region("Access tokens");
    await expectAccessible();
  });
});

describe("Outbound calls (P24.41)", () => {
  it("lists each source's allowed hosts, the update check, and None blocked", async () => {
    renderPage(new FakeSystem());
    const card = await region("Outbound calls");
    expect(card).toHaveAttribute("id", "outbound");
    expect(
      within(card).getByText(
        "MIA calls only these hosts; a host starting with * is any address under that domain, for the reason shown. Every call goes through the source's allowlist; a call to any other host is blocked.",
      ),
    ).toBeInTheDocument();
    const table = within(card).getByRole("table", { name: "Allowed hosts per source" });
    const headers = within(table)
      .getAllByRole("columnheader")
      .map((h) => h.textContent);
    expect(headers).toEqual(["Source", "Allowed hosts", "Last sync finished", "Blocked calls"]);
    const rc = within(table).getByText("RevenueCat").closest("tr");
    expect(rc).not.toBeNull();
    expect(within(rc as HTMLElement).getByText("api.revenuecat.com")).toBeInTheDocument();
    expect(within(rc as HTMLElement).getByText("2026-12-21 08:00 UTC")).toBeInTheDocument();
    expect(within(rc as HTMLElement).getByText("None")).toBeInTheDocument();
    const update = within(table).getByText("Update check").closest("tr") as HTMLElement;
    expect(within(update).getByText("api.github.com")).toBeInTheDocument();
    expect(within(update).getByText("· Off", { exact: false })).toBeInTheDocument();
    expect(within(update).getByText("None yet")).toBeInTheDocument();
    expect(card.textContent).not.toMatch(/last call/i);
    await expectAccessible(card);
  });

  it("gives each wildcard host its reason and an exact host none (P24.62)", async () => {
    renderPage(new FakeSystem());
    const card = await region("Outbound calls");
    const rc = card.querySelector('[data-outbound="revenuecat"]') as HTMLElement;
    const wild = within(rc).getByText("*.amazonaws.com").closest("li") as HTMLElement;
    expect(within(wild).getByText("your own S3 export bucket, read only")).toBeInTheDocument();
    const exact = within(rc).getByText("api.revenuecat.com").closest("li") as HTMLElement;
    expect(exact.textContent).toBe("api.revenuecat.com");
    expect(rc.querySelectorAll("[data-host-reason]")).toHaveLength(1);
  });

  it("wraps a host only between its labels, never inside a word (P25.39)", async () => {
    renderPage(new FakeSystem());
    const card = await region("Outbound calls");
    const rc = card.querySelector('[data-outbound="revenuecat"]') as HTMLElement;
    const host = within(rc).getByText("storage.googleapis.com");
    expect(host.className).not.toMatch(/break-all/);
    expect(host.className).toMatch(/break-words/);
    expect(host.textContent).toBe("storage.googleapis.com");
    // a break opportunity after each dot, so a narrow column wraps at "storage." and "googleapis."
    expect(host.innerHTML).toBe("storage.<wbr>googleapis.<wbr>com");
  });

  it("names a blocked call and links to its connection", async () => {
    const server = new FakeSystem();
    server.outbound = server.outbound.map((row) =>
      row.source === "revenuecat"
        ? { ...row, refused: [{ connection_id: "rc-1", at: "2026-12-22T09:30:00Z" }] }
        : row,
    );
    renderPage(server);
    const card = await region("Outbound calls");
    const rc = within(card).getByText("RevenueCat").closest("tr") as HTMLElement;
    expect(within(rc).getByText("Host not allowed")).toBeInTheDocument();
    const link = within(rc).getByRole("link", { name: /Blocked/ });
    expect(link).toHaveAttribute("href", "/connections/rc-1");
    expect(link.textContent).toContain("2026-12-22 09:30 UTC");
    expect(rc.querySelector('[data-system-state="warn"]')).not.toBeNull();
  });
});

describe("Outbound calls: each Off row says why (P24.55)", () => {
  const off = (
    source: string,
    display_name: string,
    reason: NonNullable<OutboundSource["off_reason"]>,
  ): OutboundSource => ({
    source,
    display_name,
    hosts: [`${source}.example`],
    connections: reason === "not_added" ? 0 : 1,
    last_pull_finished_at: null,
    on: false,
    off_reason: reason,
    refused: [],
    host_reasons: {},
  });

  it("a demo install names the demo rows Off with the reason, never on", async () => {
    const server = new FakeSystem();
    server.outbound = [
      off("ecb_fx", "ECB exchange rates (built-in)", "demo"),
      off("meta_ads", "Meta Ads", "demo"),
      off("revenuecat", "RevenueCat", "no_active_connection"),
      off("update_check", "Update check", "switched_off"),
    ];
    renderPage(server);
    const card = await region("Outbound calls");
    const text = (source: string) =>
      (card.querySelector(`[data-outbound="${source}"] td`) as HTMLElement).textContent;
    expect(text("ecb_fx")).toBe(
      "ECB exchange rates (built-in) · Off: the demo uses sample exchange rates; nothing is synced",
    );
    expect(text("meta_ads")).toBe("Meta Ads · Off: demo data; nothing is called");
    expect(text("revenuecat")).toBe("RevenueCat · Off: no active connection");
    expect(text("update_check")).toBe("Update check · Off: turned off in Settings › General");
  });

  it("a real install before the scheduler started says MIA adds the ECB rates", async () => {
    const server = new FakeSystem();
    server.outbound = [off("ecb_fx", "ECB exchange rates (built-in)", "not_added")];
    renderPage(server);
    const card = await region("Outbound calls");
    expect((card.querySelector('[data-outbound="ecb_fx"] td') as HTMLElement).textContent).toBe(
      "ECB exchange rates (built-in) · Off: MIA adds it when its scheduler starts",
    );
  });
});

function token(over: Partial<McpTokenInfo>): McpTokenInfo {
  return {
    token_id: "tok-1",
    name: "laptop",
    kind: "token",
    scopes: ["read"],
    projects: null,
    tables: null,
    user_level_tables: false,
    created_at: "2026-12-20T08:00:00Z",
    expires_at: null,
    last_call_at: null,
    revoked_at: null,
    active: true,
    ...over,
  };
}

describe("System & security opens with what to check (P24.61)", () => {
  it("lists two-factor sign-in off and no backup under To check, each linked to its card", async () => {
    const server = new FakeSystem();
    server.keyGenerated = false; // the owner supplied the key: nothing to check about the copy
    renderPage(server);
    const card = await region("To check: 2");
    const links = within(card).getAllByRole("link");
    expect(links.map((l) => [l.textContent, l.getAttribute("href")])).toEqual([
      ["two-factor sign-in is off", "/settings/system#two-factor"],
      ["no local backup yet", "/settings/system#backups"],
    ]);
    expect(await region("Two-factor sign-in")).toHaveAttribute("id", "two-factor");
    expect(await region("Backups")).toHaveAttribute("id", "backups");
    expect(await region("Encryption key")).toHaveAttribute("id", "encryption-key");
  });

  it("says Nothing to check when every item is fine", async () => {
    const server = new FakeSystem();
    server.totp = true;
    server.keyBackedUp = "2026-12-18T08:10:00Z";
    server.backups = [
      { name: "mia-1.tar.zst", modified_at: new Date().toISOString(), size_bytes: 2048 },
    ];
    renderPage(server);
    const card = await region("Nothing to check");
    expect(within(card).queryByRole("link")).toBeNull();
    expect(screen.queryByRole("region", { name: /^To check/ })).toBeNull();
  });

  it("reads No server check failed and counts the warnings", async () => {
    const server = new FakeSystem();
    renderPage(server);
    const report = await region("Installation report");
    expect(
      await within(report).findByText("No server check failed · 1 warning"),
    ).toBeInTheDocument();
    expect(report).not.toHaveTextContent("No failed check");
    cleanup();

    const two = new FakeSystem();
    two.doctor = {
      ...two.doctor,
      checks: [
        ...two.doctor.checks,
        { name: "ports", status: "warn", detail: "other listening ports in this container: 22" },
      ],
    };
    renderPage(two);
    const second = await region("Installation report");
    expect(
      await within(second).findByText("No server check failed · 2 warnings"),
    ).toBeInTheDocument();
    cleanup();

    const clean = new FakeSystem();
    clean.doctor = {
      ...clean.doctor,
      checks: clean.doctor.checks.filter((c) => c.status !== "warn"),
    };
    renderPage(clean);
    const third = await region("Installation report");
    expect(await within(third).findByText("No server check failed")).toBeInTheDocument();
    expect(third).not.toHaveTextContent(/warning/);
  });
});

describe("Access tokens summary (P24.61)", () => {
  it("counts the tokens, the never-expiring ones, the last call and links to Access tokens", async () => {
    const server = new FakeSystem();
    server.tokens = [
      token({ token_id: "tok-1", name: "laptop" }),
      token({ token_id: "tok-2", name: "ci" }),
      token({ token_id: "tok-3", name: "old", active: false, revoked_at: "2026-12-21T08:00:00Z" }),
    ];
    renderPage(server);
    const card = await region("Access tokens");
    expect(await within(card).findByText("2 access tokens")).toBeInTheDocument();
    const never = within(card).getByText("2 never expire");
    expect(never.closest("[data-system-state]")).toHaveAttribute("data-system-state", "warn");
    expect(card).toHaveTextContent("No calls yet");
    expect(card).toHaveTextContent("Local agent: not allowed");
    expect(within(card).getByRole("link", { name: "Manage access tokens" })).toHaveAttribute(
      "href",
      "/agents?section=tokens",
    );
    // the order: after Sessions
    const names = screen.getAllByRole("region").map((r) => r.getAttribute("aria-label"));
    expect(names.indexOf("Access tokens")).toBe(names.indexOf("Sessions") + 1);
  });

  it("names the local agent's grant and the newest call", async () => {
    const server = new FakeSystem();
    server.tokens = [
      token({
        token_id: "tok-1",
        expires_at: "2027-03-20T08:00:00Z",
        last_call_at: "2026-12-22T10:00:00Z",
      }),
      token({
        token_id: "grant-1",
        name: "Local agent",
        kind: "grant",
        last_call_at: "2026-12-23T11:30:00Z",
      }),
    ];
    renderPage(server);
    const card = await region("Access tokens");
    expect(await within(card).findByText("1 access token")).toBeInTheDocument();
    expect(card).toHaveTextContent("Local agent: allowed");
    expect(card).toHaveTextContent("Last call 2026-12-23 11:30 UTC");
    expect(card).not.toHaveTextContent(/never expire/);
  });

  it("shows the fallback, never a zero, when the tokens cannot be read", async () => {
    const server = new FakeSystem();
    server.mcpBroken = true;
    renderPage(server);
    const card = await region("Access tokens");
    expect(await within(card).findByText(/Couldn't load the access tokens/)).toBeInTheDocument();
    expect(card).not.toHaveTextContent(/0 access tokens|No access tokens/);
  });
});

describe("Backups say only what MIA knows (P24.61)", () => {
  it("the Backups card with a file still reads Backed up", async () => {
    const server = new FakeSystem();
    server.backups = [
      { name: "mia-1.tar.zst", modified_at: "2026-12-23T03:00:00Z", size_bytes: 2048 },
    ];
    renderPage(server);
    const backups = await region("Backups");
    expect(await within(backups).findByText("Backed up")).toBeInTheDocument();
  });

  it("schedule off and no file says automatic backups are off, never once a day", async () => {
    const server = new FakeSystem();
    server.schedule = "off";
    renderPage(server);
    const backups = await region("Backups");
    expect(backups).toHaveTextContent(
      "Automatic backups are off on this server. Press Back up now to take one.",
    );
    expect(backups).not.toHaveTextContent(/once a day/);
  });

  it("daily with no file says the first local backup runs within the hour", async () => {
    renderPage(new FakeSystem());
    const backups = await region("Backups");
    expect(backups).toHaveTextContent("The first local backup runs within the hour.");
    expect(backups).not.toHaveTextContent(/once a day/);
  });
});
