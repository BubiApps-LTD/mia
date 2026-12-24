// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  getCsrfToken,
  type LogList,
  type SessionInfo,
  setCsrfToken,
  type SettingsState,
} from "@/api/client";
import { copyKeyCommand, KEY_LOSS_LINE } from "@/lib/key-loss";
import { describeUserAgent } from "@/lib/user-agent";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

const HOSTILE = "<img src=x onerror=alert(1)>";
const HOSTILE_AGENT =
  "Navigateur/9 (Linux; 日本語 Ελληνικά) <img src=x onerror=alert(1)>\u202egpj.exe";

/** An in-memory stand-in for the P2.09 Settings API and the auth routes it uses. */
class FakeSettings {
  requests: { method: string; path: string; body: unknown; csrf: string | null }[] = [];
  totp = false;
  backupRun: { status: number } & Record<string, unknown> = {
    status: 200,
    queued: true,
    generation: 4,
    job: {
      id: "job-panel",
      status: "queued",
      generation: 4,
      requested_by: "panel",
      queued_at: "2026-10-31T09:00:00Z",
    },
    note: "queued in MIA's writer process; backups_list shows its progress",
  };
  /** P24 review r1: the job each GET /api/settings/backups answers, in order (the last one repeats). */
  jobReads: (Record<string, unknown> & { status: string; file?: string })[] = [];
  /** P24.47: the states GET /api/settings/backups?job=<id> answers per job id, in order (the last repeats). */
  jobsById: Record<string, (Record<string, unknown> & { status: string })[]> = {};
  state: SettingsState = {
    public_url: {
      public_url: null,
      mcp_endpoint: "http://127.0.0.1:8790/mcp",
      local_url: "http://127.0.0.1:8790",
    },
    backups: {
      keep: 7,
      max_keep: 90,
      directory: "/data/backups",
      files: [
        { name: "mia-2026-10-30.tar", size_bytes: 2048, modified_at: "2026-10-30T03:00:00Z" },
      ],
      schedule: "daily",
      next_after: "2026-10-31T03:00:00Z",
    },
    retention: { deep_mode_months: 25, max_deep_mode_months: 120, compaction: true },
    security: {
      totp_enabled: false,
      master_key: {
        key_id: "mk_0123456789abcdef",
        source: "file",
        path: "/run/secrets/mia_master_key",
        rotation: "ready",
        rotate_command:
          "docker exec mia mia rotate-key --keep-old-key --new-key-file /data/mia_master_key.new",
      },
    },
    update_check: { enabled: false },
    about: {
      name: "MIA",
      version: "0.0.0",
      license: "AGPL-3.0-only",
      data_dir: "/data",
      state_revision: "0012",
      generation: 4,
      published_at: "2026-10-31T09:00:00Z",
      lake_format_version: 1,
      last_upgrade: null,
      open_file_limit: 65536,
      open_file_warning: null,
    },
    outbound: [],
  };
  sessions: SessionInfo[] = [
    {
      session_id: "s-me",
      created_at: "2026-10-31T08:00:00Z",
      last_seen_at: "2026-10-31T09:00:00Z",
      expires_at: "2026-11-07T08:00:00Z",
      user_agent:
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
      current: true,
    },
    {
      session_id: "s-old",
      created_at: "2026-10-29T08:00:00Z",
      last_seen_at: "2026-10-30T09:00:00Z",
      expires_at: "2026-11-05T08:00:00Z",
      user_agent:
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
      current: false,
    },
  ];

  denyExtra: string[] = [];
  /** The setup state's key copy (P24.38): MIA made the key and no copy is confirmed by default. */
  keyCopy: { generated: boolean; downloaded_at: string | null } = {
    generated: true,
    downloaded_at: null,
  };

  logs(level: string): LogList {
    const all = [
      {
        seq: 2,
        time: "2026-12-23T18:42:51.123456Z",
        level: "ERROR",
        logger: "mia.sync",
        message: `pull failed: ${HOSTILE}`,
      },
      {
        seq: 1,
        time: "2026-10-31T09:00:00.000000Z",
        level: "WARNING",
        logger: "mia.vault",
        message: "key file readable by group",
      },
    ];
    return { records: level === "ERROR" ? all.slice(0, 1) : all, capacity: 1000 };
  }

  addArchive(name: string): void {
    const file = { name, size_bytes: 4096, modified_at: "2026-10-31T09:01:00Z" };
    if (!this.state.backups.files.some((f) => f.name === file.name))
      this.state.backups = { ...this.state.backups, files: [file, ...this.state.backups.files] };
  }

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    const path = url.pathname;
    if (request.method !== "GET") {
      this.requests.push({
        method: request.method,
        path,
        body,
        csrf: request.headers.get("X-CSRF-Token"),
      });
    }
    if (path === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: this.totp,
        csrf_token: "c",
      });
    }
    if (path === "/api/settings") return json(this.state);
    if (path === "/api/settings/logs") {
      this.requests.push({ method: "GET", path: path + url.search, body: null, csrf: null });
      return json(this.logs(url.searchParams.get("level") ?? "INFO"));
    }
    if (path === "/api/settings/public-url") {
      const value = (body as { public_url: string | null }).public_url;
      if (value !== null && !value.startsWith("https://")) {
        return json(
          { detail: "server.public_url must use https:// (S-09: remote access is HTTPS only)" },
          422,
        );
      }
      this.state.public_url = {
        public_url: value,
        mcp_endpoint: value === null ? "http://127.0.0.1:8790/mcp" : `${value}/mcp`,
        local_url: "http://127.0.0.1:8790",
      };
      return json(this.state.public_url);
    }
    if (path === "/api/settings/backups" && request.method === "GET") {
      // P24.47: the page asks for its own job by id; the fake answers it from jobsById, null when unknown
      const asked = new URL(request.url).searchParams.get("job");
      if (asked !== null) {
        const reads = this.jobsById[asked] ?? [];
        const own = reads.length > 1 ? reads.shift() : reads[0];
        if (own?.status === "done" && typeof own.file === "string") this.addArchive(own.file);
        return json({ generation: 4, backups: this.state.backups, job: own ?? null });
      }
      // P24 review r1: backups_list's read; each read takes the next job state the test planned
      const job = this.jobReads.length > 1 ? this.jobReads.shift() : this.jobReads[0];
      if (job?.status === "done" && job.file) this.addArchive(job.file);
      return json({ generation: 4, backups: this.state.backups, job: job ?? null });
    }
    if (path === "/api/settings/backups") {
      this.state.backups = { ...this.state.backups, keep: (body as { keep: number }).keep };
      return json(this.state.backups);
    }
    if (path === "/api/settings/backups/run" && request.method === "POST") {
      const { status: code, ...answer } = this.backupRun;
      return json(answer, code);
    }
    if (path === "/api/settings/retention") {
      this.state.retention = { ...this.state.retention, ...(body as object) };
      return json(this.state.retention);
    }
    if (path === "/api/settings/update-check") {
      this.state.update_check = body as { enabled: boolean };
      return json(this.state.update_check);
    }
    if (path === "/api/github/read-deny") {
      if (request.method === "PUT") this.denyExtra = (body as { extra: string[] }).extra;
      return json({ built_in: [".env", "*.pem"], extra: this.denyExtra });
    }
    if (path === "/api/auth/sessions") return json(this.sessions);
    if (path === "/api/auth/sessions/s-old" && request.method === "DELETE") {
      this.sessions = this.sessions.filter((s) => s.session_id !== "s-old");
      return new Response(null, { status: 204 });
    }
    if (path === "/api/auth/password") {
      const change = body as { current_password: string };
      if (change.current_password !== "old password long")
        return json({ detail: "wrong password" }, 403);
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "fresh",
      });
    }
    if (path === "/api/auth/totp/setup") {
      return json({ secret: "JBSWY3DPEHPK3PXP", otpauth_uri: "otpauth://totp/MIA?secret=JBSW" });
    }
    if (path === "/api/auth/totp/enable") {
      this.totp = true;
      this.state.security.totp_enabled = true;
      return new Response(null, { status: 204 });
    }
    if (path === "/api/projects") return json([]);
    if (path === "/api/setup") {
      return json({
        completed: true,
        completed_at: "2026-10-30T08:00:00Z",
        mode: "connect",
        project_id: null,
        starter_questions: [],
        demo: { status: "idle", error: null, window_start: null, window_end: null },
        master_key: {
          key_id: "mk_0123456789abcdef",
          downloadable: false,
          served_at: null,
          ...this.keyCopy,
        },
      });
    }
    return json({ detail: `unexpected ${request.method} ${path}` }, 500);
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(server: FakeSettings, path = "/settings/general") {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  const router = createAppRouter({ initialPath: path });
  render(<App router={router} client={client} />);
  return router;
}

/** A session row's text without its raw user-agent line. */
function words(row: HTMLElement): string {
  const raw = row.querySelector("[data-user-agent]")?.textContent ?? "";
  return row.textContent.replace(raw, "");
}

function section(name: string): Promise<HTMLElement> {
  return screen.findByRole("region", { name });
}

beforeEach(() => {
  setCsrfToken(null);
});

describe("settings sub-pages (P13.12)", () => {
  it("opens General from /settings and links every sub-page in order", async () => {
    const router = renderPanel(new FakeSettings(), "/settings");
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/settings/general");
    });
    const nav = await screen.findByRole("navigation", { name: "Settings sections" });
    const links = within(nav).getAllByRole("link");
    expect(links.map((l) => [l.textContent, l.getAttribute("href")])).toEqual([
      ["General", "/settings/general"],
      ["System & security", "/settings/system"],
      ["Password & sign-in", "/settings/security"],
      ["Backups", "/settings/backups"],
      ["Repositories", "/settings/repos"],
      ["Logs", "/settings/logs"],
      ["About", "/settings/about"],
    ]);
    expect(within(nav).getByRole("link", { name: "General" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    // one sub-page at a time
    await section("Public URL");
    expect(screen.queryByRole("region", { name: "About" })).toBeNull();
    // P24.38: the tab is named for what it holds; no second tab says "Security" for the same things
    expect(within(nav).queryByRole("link", { name: "Security" })).toBeNull();
    fireEvent.click(within(nav).getByRole("link", { name: "Password & sign-in" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/settings/security");
    });
    expect(await section("Encryption key")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Public URL" })).toBeNull();
  });

  it("quotes a key file path a shell would split in the copy command (P13.32)", () => {
    expect(copyKeyCommand("/data/mia_master_key")).toBe(
      "scp you@your-server:/data/mia_master_key ./mia_master_key",
    );
    expect(copyKeyCommand("/srv/my keys/it's.key")).toBe(
      "scp 'you@your-server:/srv/my keys/it'\\''s.key' './it'\\''s.key'",
    );
  });

  it("copies a Docker Compose secret through the container, not by its in-container path (P13.33)", () => {
    // /run/secrets/... exists only inside the container; the host file sits next to compose.yaml and
    // belongs to the container user, so a scp of the in-container path fails on the host
    const command = copyKeyCommand("/run/secrets/mia_master_key");
    expect(command).toBe(
      'mia_tmp=$(mktemp ./.mia_master_key.XXXXXX) && ssh you@your-server \'docker exec mia cat /run/secrets/mia_master_key\' > "$mia_tmp" && mv -f "$mia_tmp" ./mia_master_key || { rm -f "$mia_tmp"; false; }',
    );
    expect(command).not.toMatch(/^scp /);
    // P21.10: compose fixes container_name: mia (P20.03) and the one-liner uses --name mia, so one
    // `docker exec mia` line serves both install paths; `docker compose -p` misses the one-liner
    expect(command).not.toContain("docker compose");
    expect(copyKeyCommand("/run/secrets/my key")).toBe(
      "mia_tmp=$(mktemp './.my key.XXXXXX') && ssh you@your-server 'docker exec mia cat '\\''/run/secrets/my key'\\''' > \"$mia_tmp\" && mv -f \"$mia_tmp\" './my key' || { rm -f \"$mia_tmp\"; false; }",
    );
  });

  it("shows the master key file path and how to copy it off the server", async () => {
    renderPanel(new FakeSettings(), "/settings/security");
    const key = await section("Encryption key");
    expect(key).toHaveTextContent("Key file path/run/secrets/mia_master_key");
    expect(
      within(key).getByRole("heading", { name: "Copy key file off the server" }),
    ).toBeInTheDocument();
    // P13.32/P13.33: the copy command uses the path shown above it, read through the container
    expect(key).toHaveTextContent(
      'mia_tmp=$(mktemp ./.mia_master_key.XXXXXX) && ssh you@your-server \'docker exec mia cat /run/secrets/mia_master_key\' > "$mia_tmp" && mv -f "$mia_tmp" ./mia_master_key || { rm -f "$mia_tmp"; false; }',
    );
    expect(key).not.toHaveTextContent("scp you@your-server:/run/secrets/");
    expect(key).not.toHaveTextContent("/path/to/");
    // P13.28 (R-21): plain words for where the key lives and how to copy it
    expect(key).toHaveTextContent("Kept inA key file on this server");
    expect(key).toHaveTextContent(
      "This path is inside the MIA container. On the server the file sits next to compose.yaml (or where MIA_MASTER_KEY_FILE points). Run this on your computer to copy it (mia is the container name; if you named the container differently, use that name):",
    );
    expect(key).not.toHaveTextContent(/The path is where|SourceKey file/);
    // P13.22 (V-09): the one key-loss line, the same as the wizard's key step; a restore needs no key
    expect(within(key).getByText(KEY_LOSS_LINE)).toBeInTheDocument();
    expect(key).not.toHaveTextContent(/can.t be restored/);
  });

  it("reads a key on the key volume through the container (P21.01)", async () => {
    const server = new FakeSettings();
    server.state.security.master_key = {
      ...server.state.security.master_key,
      path: "/keys/mia_master_key",
    };
    renderPanel(server, "/settings/security");
    const key = await section("Encryption key");
    expect(key).toHaveTextContent("Key file path/keys/mia_master_key");
    expect(key).toHaveTextContent(
      "This path is inside the MIA container. On the server the file lives in the Docker volume mia-keys, so read it through the container. Run this on your computer to copy it",
    );
    expect(key).toHaveTextContent("docker exec mia cat /keys/mia_master_key");
    expect(key).not.toHaveTextContent("docker compose");
    expect(key).toHaveTextContent("if you named the container differently, use that name");
    expect(key).not.toHaveTextContent("scp you@your-server:/keys/");
    expect(key).not.toHaveTextContent("next to compose.yaml");
  });

  it("has no file to copy when the key comes from the environment", async () => {
    const server = new FakeSettings();
    server.state.security.master_key = {
      ...server.state.security.master_key,
      source: "environment",
      path: null,
      rotation: "environment",
      rotate_command: null,
    };
    renderPanel(server, "/settings/security");
    const key = await section("Encryption key");
    expect(key).toHaveTextContent("MIA_MASTER_KEY environment variable");
    expect(key).not.toHaveTextContent("Key file path");
    expect(within(key).queryByRole("heading", { name: /Copy key file/ })).toBeNull();
  });

  it("warns on Backups that the master key is not in a backup and links to Security", async () => {
    renderPanel(new FakeSettings(), "/settings/backups");
    const backups = await section("Backups");
    expect(within(backups).getByRole("note")).toHaveTextContent(
      "Backups don't include your encryption key.",
    );
    expect(within(backups).getByRole("note")).toHaveTextContent(KEY_LOSS_LINE);
    expect(backups).not.toHaveTextContent(/can.t be restored/);
    expect(
      within(backups).getByRole("link", { name: "Where's my encryption key?" }),
    ).toHaveAttribute("href", "/settings/security");
  });
});

describe("Backups warns about the key only while no copy is confirmed (P24.38)", () => {
  const warning = (region: HTMLElement) => region.querySelector("[data-slot='alert'].text-warning");

  it("keeps the warning with the key-loss line while MIA's key has no confirmed copy", async () => {
    renderPanel(new FakeSettings(), "/settings/backups");
    const backups = await section("Backups");
    expect(warning(backups)).not.toBeNull();
    expect(within(backups).getByRole("note")).toHaveTextContent(KEY_LOSS_LINE);
    expect(backups).not.toHaveTextContent("Your copy was confirmed");
  });

  it("says plainly when the copy was confirmed, with no warning", async () => {
    const server = new FakeSettings();
    server.keyCopy = { generated: true, downloaded_at: "2026-10-30T08:10:00Z" };
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    await waitFor(() => {
      expect(backups).toHaveTextContent("Your copy was confirmed 2026-10-30 08:10 UTC.");
    });
    expect(backups).toHaveTextContent("Backups don't include your encryption key.");
    expect(warning(backups)).toBeNull();
    expect(backups).not.toHaveTextContent(KEY_LOSS_LINE);
  });

  it("says the owner supplied the key, with no warning", async () => {
    const server = new FakeSettings();
    server.keyCopy = { generated: false, downloaded_at: null };
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    expect(
      await within(backups).findByText(/You supplied this key; keep your copy safe\./),
    ).toBeInTheDocument();
    expect(warning(backups)).toBeNull();
  });
});

describe("Password & sign-in holds the one full sessions list (P24.38)", () => {
  it("shows each browser's user agent as escaped text and signs one out", async () => {
    const server = new FakeSettings();
    server.sessions[1] = { ...(server.sessions[1] as SessionInfo), user_agent: HOSTILE_AGENT };
    renderPanel(server, "/settings/security");
    const sessions = await section("Sessions");
    const raw = await within(sessions).findByText((text) => text.includes("日本語 Ελληνικά"));
    expect(raw).toHaveAttribute("data-user-agent");
    expect(raw.textContent).toContain("<img src=x onerror=alert(1)>");
    expect(raw.textContent).toContain("\\u{202E}gpj.exe"); // the direction override is shown, not obeyed
    expect(raw.textContent).not.toContain("\u202e");
    expect(document.body.querySelector("img[src='x']")).toBeNull();
    expect(sessions.querySelectorAll("[data-user-agent]")).toHaveLength(2);
    fireEvent.click(
      within(sessions).getByRole("button", {
        name: `Sign out ${describeUserAgent(HOSTILE_AGENT)}`,
      }),
    );
    await waitFor(() => {
      expect(server.requests.some((r) => r.method === "DELETE")).toBe(true);
    });
  });
});

describe("settings page", () => {
  it("refuses an http public URL and saves an https one", async () => {
    const server = new FakeSettings();
    renderPanel(server);
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    const publicUrl = await section("Public URL");
    const input = within(publicUrl).getByLabelText("Public URL");
    // P20.03: the read-only loopback address MIA_LOCAL_URL names, with no field to change it
    expect(publicUrl).toHaveTextContent("On this server: http://127.0.0.1:8790");
    expect(publicUrl).toHaveTextContent("MIA_LOCAL_URL");
    expect(within(publicUrl).getAllByRole("textbox")).toHaveLength(1);

    fireEvent.change(input, { target: { value: "http://mia.example.com" } });
    fireEvent.click(within(publicUrl).getByRole("button", { name: "Save public URL" }));
    expect(await within(publicUrl).findByRole("alert")).toHaveTextContent("https://");

    fireEvent.change(input, { target: { value: "https://mia.example.com" } });
    fireEvent.click(within(publicUrl).getByRole("button", { name: "Save public URL" }));
    expect(await within(publicUrl).findByText("Public URL saved.")).toBeInTheDocument();
    expect(publicUrl).toHaveTextContent("https://mia.example.com/mcp");
    expect(server.requests.at(-1)).toMatchObject({
      method: "PUT",
      path: "/api/settings/public-url",
      body: { public_url: "https://mia.example.com" },
      csrf: "c",
    });

    fireEvent.click(within(publicUrl).getByRole("button", { name: "Clear" }));
    expect(await within(publicUrl).findByText("Public URL cleared.")).toBeInTheDocument();
    expect(server.requests.at(-1)?.body).toEqual({ public_url: null });
  });

  it("saves the backup count and retention and lists the local backups", async () => {
    const server = new FakeSettings();
    renderPanel(server, "/settings/backups");
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    const backups = await section("Backups");
    expect(within(backups).getByRole("list", { name: "Local backups" })).toHaveTextContent(
      "2026-10-30 03:00 UTC · 2.0 KB · mia-2026-10-30.tar",
    );
    fireEvent.change(within(backups).getByLabelText("Local backups to keep"), {
      target: { value: "14" },
    });
    fireEvent.click(within(backups).getByRole("button", { name: "Save" }));
    await within(backups).findByText("Backup setting saved.");
    expect(server.requests.at(-1)).toMatchObject({
      path: "/api/settings/backups",
      body: { keep: 14 },
    });

    const retention = await section("Data retention");
    fireEvent.change(within(retention).getByLabelText("Firebase raw events: months to keep"), {
      target: { value: "13" },
    });
    fireEvent.click(
      within(retention).getByRole("switch", { name: /Compact older months to save disk space/ }),
    );
    fireEvent.click(within(retention).getByRole("button", { name: "Save retention" }));
    await within(retention).findByText("Retention saved.");
    expect(server.requests.at(-1)).toMatchObject({
      path: "/api/settings/retention",
      body: { deep_mode_months: 13, compaction: false },
    });
  });

  it("tells the real backup schedule and the next backup time (P24.39)", async () => {
    const server = new FakeSettings();
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    // P24.61: one schedule sentence (BackupScheduleText), was "Next local backup: after …"
    expect(backups).toHaveTextContent("Next local backup after 2026-10-31 03:00 UTC");
    expect(backups).not.toHaveTextContent(/save a schedule/i);
    expect(backups).not.toHaveTextContent("Automatic backups are off");
  });

  it("says the first local backup runs within the hour (P24.39, P24.61)", async () => {
    const server = new FakeSettings();
    server.state.backups = { ...server.state.backups, files: [], next_after: null };
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    // P24.61 (P24.45, requirement changed): the empty state says the real schedule, not "once a day"
    expect(backups).toHaveTextContent("The first local backup runs within the hour.");
    expect(backups).not.toHaveTextContent(/once a day/);
    expect(backups).toHaveTextContent("Local backups are kept in /data/backups.");
    expect(backups).not.toHaveTextContent(/save a schedule/i);
  });

  it("schedule off and no file promise no daily backup (P24.45, P24.61)", async () => {
    const server = new FakeSettings();
    server.state.backups = {
      ...server.state.backups,
      files: [],
      schedule: "off",
      next_after: null,
    };
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    expect(backups).toHaveTextContent(
      "Automatic backups are off on this server. Press Back up now to take one.",
    );
    expect(backups).not.toHaveTextContent(/once a day/);
    expect(backups).not.toHaveTextContent("Daily local backups");
  });

  it("says when automatic backups are off on this server (P24.39)", async () => {
    const server = new FakeSettings();
    server.state.backups = { ...server.state.backups, schedule: "off", next_after: null };
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    expect(backups).toHaveTextContent("Automatic backups are off on this server");
    expect(backups).not.toHaveTextContent("Next local backup");
  });

  it("starts a backup with Back up now and shows the outcome (P24.39)", async () => {
    const server = new FakeSettings();
    server.jobsById = { "job-panel": [{ ...(server.backupRun.job as object), status: "queued" }] };
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    fireEvent.click(within(backups).getByRole("button", { name: "Back up now" }));
    expect(await within(backups).findByText("Backup queued")).toBeInTheDocument();
    expect(server.requests.at(-1)).toMatchObject({
      method: "POST",
      path: "/api/settings/backups/run",
      csrf: "c",
    });

    server.backupRun = {
      status: 200,
      queued: false,
      generation: 4,
      job: {
        status: "done",
        generation: 4,
        requested_by: null,
        queued_at: null,
        finished_at: "2026-10-31T09:01:00Z",
        file: "mia-backup-20261031T090100Z.tar",
      },
      note: "the newest local backup holds this generation already; nothing was queued",
    };
    fireEvent.click(within(backups).getByRole("button", { name: "Back up now" }));
    expect(
      await within(backups).findByText("Done: mia-backup-20261031T090100Z.tar"),
    ).toBeInTheDocument();

    server.backupRun = { status: 503, detail: "the panel is starting" };
    fireEvent.click(within(backups).getByRole("button", { name: "Back up now" }));
    expect(await within(backups).findByText(/the panel is starting/)).toBeInTheDocument();
  });

  it("follows a Back up now job to its end and lists the new archive (P24 review r1)", async () => {
    const server = new FakeSettings();
    const job = {
      id: "job-panel",
      generation: 4,
      requested_by: "panel",
      queued_at: "2026-10-31T09:00:00Z",
    };
    server.jobsById = {
      "job-panel": [
        { ...job, status: "running" },
        { ...job, status: "done", file: "mia-backup-20261031T090100Z.tar" },
      ],
    };
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    fireEvent.click(within(backups).getByRole("button", { name: "Back up now" }));
    expect(
      await within(backups).findByText("Done: mia-backup-20261031T090100Z.tar"),
    ).toBeInTheDocument();
    const list = within(backups).getByRole("list", { name: "Local backups" });
    expect(await within(list).findByText("mia-backup-20261031T090100Z.tar")).toBeInTheDocument();
  });

  it("shows the error of a Back up now job that failed later (P24 review r1)", async () => {
    const server = new FakeSettings();
    const job = {
      id: "job-panel",
      generation: 4,
      requested_by: "panel",
      queued_at: "2026-10-31T09:00:00Z",
    };
    server.jobsById = {
      "job-panel": [{ ...job, status: "failed", error: "no space left on the backup disk" }],
    };
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    fireEvent.click(within(backups).getByRole("button", { name: "Back up now" }));
    expect(
      await within(backups).findByText(/no space left on the backup disk/),
    ).toBeInTheDocument();
    expect(within(backups).queryByText("Backup queued")).toBeNull();
  });

  it("follows the job Back up now started, not a newer job an agent queued (P24.47)", async () => {
    const server = new FakeSettings();
    const job = { generation: 4, requested_by: "panel", queued_at: "2026-10-31T09:00:00Z" };
    server.backupRun = { ...server.backupRun, job: { ...job, id: "job-panel", status: "queued" } };
    // the newest job is an agent's retry that succeeded; the panel's own job failed before it
    server.jobReads = [
      {
        ...job,
        id: "job-agent",
        requested_by: "mcp:tok-admin",
        status: "done",
        file: "mia-backup-20261031T090200Z.tar",
      },
    ];
    server.jobsById = {
      "job-panel": [
        { ...job, id: "job-panel", status: "running" },
        { ...job, id: "job-panel", status: "failed", error: "no space left on the backup disk" },
      ],
    };
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    fireEvent.click(within(backups).getByRole("button", { name: "Back up now" }));
    expect(
      await within(backups).findByText(/no space left on the backup disk/),
    ).toBeInTheDocument();
    expect(within(backups).queryByText(/Done: mia-backup-20261031T090200Z\.tar/)).toBeNull();
    expect(server.jobsById["job-panel"]).toHaveLength(1); // both planned reads of the own job were taken
  });

  it("says so when the server no longer knows the job Back up now started (P24.47)", async () => {
    const server = new FakeSettings();
    server.backupRun = {
      ...server.backupRun,
      job: {
        generation: 4,
        requested_by: "panel",
        queued_at: null,
        id: "job-gone",
        status: "queued",
      },
    };
    renderPanel(server, "/settings/backups");
    const backups = await section("Backups");
    fireEvent.click(within(backups).getByRole("button", { name: "Back up now" }));
    expect(
      await within(backups).findByText(/MIA no longer knows this backup job/),
    ).toBeInTheDocument();
  });

  it("shows the built-in repo read deny list and saves the owner's patterns", async () => {
    const server = new FakeSettings();
    renderPanel(server, "/settings/repos");
    const region = await section("Files agents cannot access");
    // V-35: each built-in pattern is its own chip, so a pattern never breaks mid-word
    const built = await within(region).findByRole("list", { name: "Built-in protected files" });
    expect(
      within(built)
        .getAllByRole("listitem")
        .map((li) => li.textContent),
    ).toEqual([".env", "*.pem"]);
    for (const chip of within(built).getAllByRole("listitem")) {
      expect(chip.className).toContain("whitespace-nowrap");
    }
    const box = within(region).getByRole("textbox");
    fireEvent.change(box, { target: { value: "*.secret\n\n config/prod/* " } });
    fireEvent.click(within(region).getByRole("button", { name: "Save patterns" }));
    expect(await within(region).findByText("Protected files saved.")).toBeInTheDocument();
    expect(server.requests.at(-1)).toMatchObject({
      method: "PUT",
      path: "/api/github/read-deny",
      body: { extra: ["*.secret", "config/prod/*"] },
    });
  });

  it("keeps the update check off until the owner turns it on", async () => {
    const server = new FakeSettings();
    renderPanel(server);
    const box = await screen.findByRole("switch", { name: "Check for new MIA versions" });
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    await waitFor(() => {
      expect(screen.getByRole("switch", { name: "Check for new MIA versions" })).toBeChecked();
    });
    expect(server.requests.at(-1)).toMatchObject({
      path: "/api/settings/update-check",
      body: { enabled: true },
    });
  });

  it("shows the last answer of the update check and the last upgrade", async () => {
    const server = new FakeSettings();
    server.state.update_check = {
      enabled: true,
      latest_version: "1.5.0",
      newer: true,
      release_url: "https://github.com/BubiApps-LTD/mia/releases/tag/v1.5.0",
      checked_at: "2026-10-31T10:00:00Z",
      error: null,
    };
    server.state.about.last_upgrade = "1.4.2 -> 1.5.0 at 2026-10-31T09:00:00Z";
    renderPanel(server);
    const updates = await section("Update check");
    expect(within(updates).getByText(/MIA 1\.5\.0 is available/)).toBeInTheDocument();
    expect(within(updates).getByRole("link", { name: "Release notes" })).toHaveAttribute(
      "href",
      "https://github.com/BubiApps-LTD/mia/releases/tag/v1.5.0",
    );
    fireEvent.click(
      within(screen.getByRole("navigation", { name: "Settings sections" })).getByRole("link", {
        name: "About",
      }),
    );
    const about = await section("About");
    expect(within(about).getByText("1.4.2 -> 1.5.0 at 2026-10-31T09:00:00Z")).toBeInTheDocument();
  });

  it("changes the password, enrolls TOTP, signs out another session and shows key rotation", async () => {
    const server = new FakeSettings();
    renderPanel(server, "/settings/security");
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    const password = await section("Password");
    const twoFactor = await section("Two-factor sign-in");

    fireEvent.change(within(password).getByLabelText("Current password"), {
      target: { value: "old password long" },
    });
    fireEvent.change(within(password).getByLabelText("New password"), {
      target: { value: "new password longer" },
    });
    // P13.28 (R-20): the new password is typed twice; a mismatch is caught before anything is sent
    fireEvent.change(within(password).getByLabelText("Confirm new password"), {
      target: { value: "new password longre" },
    });
    fireEvent.click(within(password).getByRole("button", { name: "Change password" }));
    expect(await within(password).findByText(/The new passwords don't match/)).toBeInTheDocument();
    expect(server.requests.some((r) => r.path === "/api/auth/password")).toBe(false);
    // every field has the sign-in page's show/hide switch
    const toggles = within(password).getAllByRole("button", { name: "Show password" });
    expect(toggles).toHaveLength(3);
    const confirm = within(password).getByLabelText("Confirm new password");
    expect(confirm).toHaveAttribute("type", "password");
    fireEvent.click(toggles[2] as HTMLElement);
    expect(confirm).toHaveAttribute("type", "text");
    expect(within(password).getByRole("button", { name: "Hide password" })).toHaveAttribute(
      "aria-controls",
      confirm.id,
    );
    fireEvent.change(confirm, { target: { value: "new password longer" } });
    fireEvent.click(within(password).getByRole("button", { name: "Change password" }));
    await within(password).findByText(/Password changed/);
    expect(getCsrfToken()).toBe("fresh");

    // V-41: the password is asked only after "Set up two-factor sign-in"
    expect(within(twoFactor).queryByLabelText("Password")).toBeNull();
    fireEvent.click(within(twoFactor).getByRole("button", { name: "Set up two-factor sign-in" }));
    fireEvent.change(within(twoFactor).getByLabelText("Password"), {
      target: { value: "new password longer" },
    });
    fireEvent.click(within(twoFactor).getByRole("button", { name: "Continue" }));
    await within(twoFactor).findByText("JBSWY3DPEHPK3PXP");
    fireEvent.change(within(twoFactor).getByLabelText("Code from the app"), {
      target: { value: "123456" },
    });
    fireEvent.click(within(twoFactor).getByRole("button", { name: "Turn on two-factor sign-in" }));
    await within(twoFactor).findByText("Two-factor sign-in is on.");
    expect(
      await within(twoFactor).findByRole("button", { name: "Turn off two-factor sign-in" }),
    ).toBeInTheDocument();

    // V-12: the browser in words; P24.22: times in UTC, the reader's on hover; P24.38: this is the one
    // full list, so the raw user agent follows the words as escaped text (it moved here from System)
    const sessionsSection = await section("Sessions");
    const sessions = within(sessionsSection).getByRole("list", { name: "Sessions" });
    const rows = within(sessions).getAllByRole("listitem");
    expect(words(rows[0] as HTMLElement)).toMatch(
      /^Chrome on Windows · This browser · Signed in 2026-10-31 08:00 UTC · Active now$/,
    );
    expect(rows[0]?.querySelector("[data-user-agent]")).toHaveTextContent(
      /^Mozilla\/5\.0 \(Windows NT 10\.0/,
    );
    expect(within(rows[0] as HTMLElement).getByText("2026-10-31 08:00 UTC")).toHaveAttribute(
      "title",
      "Your time: 2026-10-31 08:00 GMT",
    );
    expect(rows[1]).toHaveTextContent(
      /^Safari on iOS · Signed in 2026-10-29 08:00 UTC · Last active 2026-10-30 09:00 UTC/,
    );
    expect(words(rows[1] as HTMLElement)).not.toContain("Mozilla");
    fireEvent.click(
      within(sessionsSection).getByRole("button", { name: "Sign out all other sessions" }),
    );
    await waitFor(() => {
      expect(within(sessions).getAllByRole("listitem")).toHaveLength(1);
    });
    expect(server.requests.some((r) => r.method === "DELETE")).toBe(true);
    expect(
      within(sessionsSection).queryByRole("button", { name: "Sign out all other sessions" }),
    ).toBeNull();

    const key = await section("Encryption key");
    expect(key).toHaveTextContent("mk_0123456789abcdef");
    expect(within(key).getByRole("heading", { name: "Rotate encryption key" })).toBeInTheDocument();
    expect(key).toHaveTextContent("Use this if you think the key file leaked.");
    expect(key).not.toHaveTextContent("Ready to rotate.");
    expect(key).toHaveTextContent(
      "docker exec mia mia rotate-key --keep-old-key --new-key-file /data/mia_master_key.new",
    );
    // both commands have a Copy button that copies exactly the command
    const writes: string[] = [];
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: {
        writeText: (text: string) => {
          writes.push(text);
          return Promise.resolve();
        },
      },
    });
    fireEvent.click(within(key).getByRole("button", { name: "Copy the rotate command" }));
    expect(writes).toEqual([
      "docker exec mia mia rotate-key --keep-old-key --new-key-file /data/mia_master_key.new",
    ]);
  });

  it("shows the logs as plain text and filters by level", async () => {
    const server = new FakeSettings();
    renderPanel(server, "/settings/logs");
    const records = await screen.findByRole("list", { name: "Log records" });
    expect(within(records).getAllByRole("listitem")).toHaveLength(2);
    expect(records).toHaveTextContent(HOSTILE);
    expect(records.querySelector("img")).toBeNull(); // log text is never markup (S-08)
    fireEvent.change(screen.getByLabelText("Lowest level"), { target: { value: "ERROR" } });
    await waitFor(() => {
      expect(
        within(screen.getByRole("list", { name: "Log records" })).getAllByRole("listitem"),
      ).toHaveLength(1);
    });
    expect(server.requests.at(-1)?.path).toMatch(/^\/api\/settings\/logs\?.*level=ERROR/);
  });

  it("/settings/logs?level=ERROR opens the logs at ERROR (P24.31)", async () => {
    // P24.31 (OPS-01): the connection page's "Server logs (errors)" link opens the error lines
    const server = new FakeSettings();
    renderPanel(server, "/settings/logs?level=ERROR");
    const records = await screen.findByRole("list", { name: "Log records" });
    expect(screen.getByLabelText("Lowest level")).toHaveValue("ERROR");
    expect(within(records).getAllByRole("listitem")).toHaveLength(1);
    const logReads = server.requests.filter((r) => r.path.startsWith("/api/settings/logs"));
    expect(logReads.length).toBeGreaterThan(0);
    for (const r of logReads) expect(r.path).toMatch(/level=ERROR/);
  });

  it("an unknown level in the logs URL falls back to INFO (P24.31)", async () => {
    const server = new FakeSettings();
    renderPanel(server, "/settings/logs?level=<b>LOUD</b>");
    await screen.findByRole("list", { name: "Log records" });
    expect(screen.getByLabelText("Lowest level")).toHaveValue("INFO");
  });

  it("Logs show each record's time in UTC with seconds", async () => {
    // P24.23 (OPS-06): a log line uses the panel's one time format, not a cut ISO string
    const server = new FakeSettings();
    renderPanel(server, "/settings/logs");
    const records = await screen.findByRole("list", { name: "Log records" });
    const [first] = within(records).getAllByRole("listitem");
    expect(first).toHaveTextContent(/^2026-12-23 18:42:51 UTC ERROR mia\.sync:/);
    expect(first?.querySelector("time")?.getAttribute("dateTime")).toBe(
      "2026-12-23T18:42:51.123456Z",
    );
    expect(records.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/);
  });

  it("shows about: version, license and the published generation", async () => {
    renderPanel(new FakeSettings(), "/settings/about");
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    const about = await section("About");
    expect(about).toHaveTextContent("VersionMIA 0.0.0");
    expect(about).toHaveTextContent("AGPL-3.0-only");
    // V-34: when the data was last updated, in words; the internals under "Technical details"
    expect(about).toHaveTextContent("DataLast updated 2026-10-31 09:00 UTC");
    const details = within(about).getByText("Technical details").closest("details");
    expect(details).not.toBeNull();
    expect(details).toHaveTextContent("State schema");
    // P24.01 (J-18): the published time in UTC, never the internal generation number
    expect(details).toHaveTextContent("Data agents readPublished 2026-10-31 09:00 UTC");
    expect(details).not.toHaveTextContent(/snapshot/i);
    expect(details).toHaveTextContent("Open-file limit65536");
    expect(details).not.toHaveAttribute("open");
    expect(within(about).queryByRole("note")).toBeNull();
  });

  it("warns on About when the server's open-file limit is low (P11.29)", async () => {
    const server = new FakeSettings();
    server.state.about.open_file_limit = 4096;
    server.state.about.open_file_warning =
      "The open-file limit of this server is 4096; MIA needs at least 65536.";
    renderPanel(server, "/settings/about");
    const about = await section("About");
    const note = within(about).getByRole("note");
    expect(note).toHaveTextContent("The open-file limit of this server is low.");
    expect(note).toHaveTextContent("MIA needs at least 65536.");
  });

  it("is linked from the sidebar (P13.04)", async () => {
    renderPanel(new FakeSettings(), "/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Settings" })).toHaveAttribute(
      "href",
      "/settings/general",
    );
  });
});

describe("settings page accessibility (P2.10)", () => {
  for (const [page, region] of [
    ["general", "Public URL"],
    ["security", "Encryption key"],
    ["backups", "Data retention"],
    ["repos", "Files agents cannot access"],
    ["logs", "Logs"],
    ["about", "About"],
  ] as const) {
    it(`has no critical or serious axe findings on ${page}`, async () => {
      renderPanel(new FakeSettings(), `/settings/${page}`);
      await screen.findByRole("heading", { level: 1, name: "Settings" });
      await section(region);
      await expectAccessible();
    });
  }
});
