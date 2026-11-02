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
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

const HOSTILE = "<img src=x onerror=alert(1)>";

/** An in-memory stand-in for the P2.09 Settings API and the auth routes it uses. */
class FakeSettings {
  requests: { method: string; path: string; body: unknown; csrf: string | null }[] = [];
  totp = false;
  state: SettingsState = {
    public_url: { public_url: null, mcp_endpoint: "http://127.0.0.1:8790/mcp" },
    backups: {
      keep: 7,
      max_keep: 90,
      directory: "/data/backups",
      files: [
        { name: "mia-2026-10-30.tar", size_bytes: 2048, modified_at: "2026-10-30T03:00:00Z" },
      ],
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
    },
  };
  sessions: SessionInfo[] = [
    {
      session_id: "s-me",
      created_at: "2026-10-31T08:00:00Z",
      last_seen_at: "2026-10-31T09:00:00Z",
      expires_at: "2026-11-07T08:00:00Z",
      user_agent: "Firefox",
      current: true,
    },
    {
      session_id: "s-old",
      created_at: "2026-10-29T08:00:00Z",
      last_seen_at: "2026-10-30T09:00:00Z",
      expires_at: "2026-11-05T08:00:00Z",
      user_agent: "Safari",
      current: false,
    },
  ];

  denyExtra: string[] = [];

  logs(level: string): LogList {
    const all = [
      {
        seq: 2,
        time: "2026-10-31T09:01:00.000000Z",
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
      };
      return json(this.state.public_url);
    }
    if (path === "/api/settings/backups") {
      this.state.backups = { ...this.state.backups, keep: (body as { keep: number }).keep };
      return json(this.state.backups);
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
    if (path === "/api/setup") return json({ completed: true });
    return json({ detail: `unexpected ${request.method} ${path}` }, 500);
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(server: FakeSettings, path = "/settings") {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  return render(<App router={createAppRouter({ initialPath: path })} client={client} />);
}

function section(name: string): Promise<HTMLElement> {
  return screen.findByRole("region", { name });
}

beforeEach(() => {
  setCsrfToken(null);
});

describe("settings page", () => {
  it("refuses an http public URL and saves an https one", async () => {
    const server = new FakeSettings();
    renderPanel(server);
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    const publicUrl = await section("Public URL");
    const input = within(publicUrl).getByLabelText("Public URL");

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
    renderPanel(server);
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    const backups = await section("Backups");
    expect(within(backups).getByRole("list", { name: "Local backups" })).toHaveTextContent(
      "mia-2026-10-30.tar · 2.0 KB · 2026-10-30 03:00 UTC",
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

    const retention = await section("Retention");
    fireEvent.change(within(retention).getByLabelText("Deep mode events: months to keep"), {
      target: { value: "13" },
    });
    fireEvent.click(within(retention).getByRole("checkbox"));
    fireEvent.click(within(retention).getByRole("button", { name: "Save retention" }));
    await within(retention).findByText("Retention saved.");
    expect(server.requests.at(-1)).toMatchObject({
      path: "/api/settings/retention",
      body: { deep_mode_months: 13, compaction: false },
    });
  });

  it("shows the built-in repo read deny list and saves the owner's patterns", async () => {
    const server = new FakeSettings();
    renderPanel(server);
    const region = await section("Repo read deny list");
    expect(await within(region).findByText(".env *.pem")).toBeInTheDocument();
    const box = within(region).getByRole("textbox");
    fireEvent.change(box, { target: { value: "*.secret\n\n config/prod/* " } });
    fireEvent.click(within(region).getByRole("button", { name: "Save" }));
    expect(await within(region).findByText("Deny list saved.")).toBeInTheDocument();
    expect(server.requests.at(-1)).toMatchObject({
      method: "PUT",
      path: "/api/github/read-deny",
      body: { extra: ["*.secret", "config/prod/*"] },
    });
  });

  it("keeps the update check off until the owner turns it on", async () => {
    const server = new FakeSettings();
    renderPanel(server);
    const box = await screen.findByRole("checkbox", { name: "Check for new MIA versions" });
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    await waitFor(() => {
      expect(screen.getByRole("checkbox", { name: "Check for new MIA versions" })).toBeChecked();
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
    const about = await section("About");
    expect(within(about).getByText("1.4.2 -> 1.5.0 at 2026-10-31T09:00:00Z")).toBeInTheDocument();
  });

  it("changes the password, enrolls TOTP, signs out another session and shows key rotation", async () => {
    const server = new FakeSettings();
    renderPanel(server);
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    const security = await section("Security");

    fireEvent.change(within(security).getByLabelText("Current password"), {
      target: { value: "old password long" },
    });
    fireEvent.change(within(security).getByLabelText("New password"), {
      target: { value: "new password longer" },
    });
    fireEvent.click(within(security).getByRole("button", { name: "Change password" }));
    await within(security).findByText(/Password changed/);
    expect(getCsrfToken()).toBe("fresh");

    fireEvent.change(within(security).getByLabelText("Password"), {
      target: { value: "new password longer" },
    });
    fireEvent.click(within(security).getByRole("button", { name: "Set up two-factor sign-in" }));
    await within(security).findByText("JBSWY3DPEHPK3PXP");
    fireEvent.change(within(security).getByLabelText("Code from the app"), {
      target: { value: "123456" },
    });
    fireEvent.click(within(security).getByRole("button", { name: "Turn on two-factor sign-in" }));
    await within(security).findByText("Two-factor sign-in is on.");
    expect(
      await within(security).findByRole("button", { name: "Turn off two-factor sign-in" }),
    ).toBeInTheDocument();

    const sessions = within(security).getByRole("list", { name: "Sessions" });
    expect(sessions).toHaveTextContent("Firefox");
    expect(sessions).toHaveTextContent("this browser");
    fireEvent.click(within(sessions).getByRole("button", { name: "Sign out" }));
    await screen.findByText(/Firefox/);
    expect(server.requests.some((r) => r.method === "DELETE")).toBe(true);

    expect(security).toHaveTextContent("mk_0123456789abcdef");
    expect(security).toHaveTextContent("Ready to rotate.");
    expect(security).toHaveTextContent(
      "docker exec mia mia rotate-key --keep-old-key --new-key-file /data/mia_master_key.new",
    );
  });

  it("shows the logs as plain text and filters by level", async () => {
    const server = new FakeSettings();
    renderPanel(server);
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

  it("shows about: version, license and the published generation", async () => {
    renderPanel(new FakeSettings());
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    const about = await section("About");
    expect(about).toHaveTextContent("MIA 0.0.0");
    expect(about).toHaveTextContent("AGPL-3.0-only");
    expect(about).toHaveTextContent("Generation 4, published 2026-10-31 09:00 UTC");
  });

  it("is linked from the Projects page", async () => {
    renderPanel(new FakeSettings(), "/");
    const nav = await screen.findByRole("navigation", { name: "Panel sections" });
    expect(within(nav).getByRole("link", { name: "Settings" })).toHaveAttribute(
      "href",
      "/settings",
    );
  });
});

describe("settings page accessibility (P2.10)", () => {
  it("has no critical or serious axe findings", async () => {
    renderPanel(new FakeSettings());
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    await section("Public URL");
    await screen.findByRole("heading", { name: "About" });
    await expectAccessible();
  });
});
