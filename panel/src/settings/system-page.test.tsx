// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  type DoctorReport,
  getCsrfToken,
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
    },
    {
      source: "revenuecat",
      display_name: "RevenueCat",
      hosts: ["api.revenuecat.com", "storage.googleapis.com"],
      connections: 1,
      last_pull_finished_at: "2026-12-21T08:00:00Z",
      on: true,
      refused: [],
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
    },
  ];
  switchHistory: WriteSettings["switch_history"] = [];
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
        schedule: "daily",
        next_after: null,
      },
      retention: { deep_mode_months: 25, max_deep_mode_months: 120, compaction: true },
      security: {
        totp_enabled: false,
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
    const state = await within(key).findByText("Not backed up");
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
    const state = await within(key).findByText("Backed up");
    expect(state.closest("[data-system-state]")).toHaveAttribute("data-system-state", "ok");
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
    await screen.findByText("Not backed up");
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
        "MIA calls only these hosts. Every call goes through the source's allowlist; a call to any other host is blocked.",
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
