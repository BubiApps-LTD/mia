// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/app";
import {
  type ConnectionDetail,
  type ConnectionSummary,
  createApiClient,
  getCsrfToken,
  setCsrfToken,
  type StreamInfo,
} from "@/api/client";
import { expiryText } from "@/connections/shared";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

const SECRET = "panel-test-credential-value";

/** An in-memory stand-in for the P2.05 connections API: one account connection with two streams. */
class FakeConnections {
  credential: Record<string, string> | null = null;
  writeCredential: Record<string, string> | null = null;
  writesAvailable = true;
  startBodies: unknown[] = [];
  userOAuth = false;
  completed: unknown = null;
  requests: string[] = [];
  streams: StreamInfo[] = [
    stream("insights_daily", "6h", { total: 4, done: 2, failed: 1, pending: 1 }),
    stream("campaigns", "1d", { total: 0, done: 0, failed: 0, pending: 0 }),
  ];

  summary(): ConnectionSummary {
    return {
      connection_id: "conn-ex",
      source: "example_ads",
      display_name: "Example Ads (Studio)",
      level: "account",
      owner_project_id: null,
      status: "active",
      expires_at: "2026-12-01T00:00:00Z",
      credential_set: this.credential !== null,
      writes_available: this.writesAvailable,
      writes_enabled: this.writeCredential !== null,
      projects: [
        { project_id: "p-run", name: "Run Club", parts: 1 },
        { project_id: "p-snap", name: "Snap Notes", parts: 2 },
      ],
      streams_on: this.streams.filter((s) => s.enabled).length,
      streams_total: this.streams.length,
    };
  }

  detail(): ConnectionDetail {
    return {
      connection: this.summary(),
      connector_available: true,
      user_oauth: this.userOAuth,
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
      ],
      bindings: [
        {
          project_id: "p-snap",
          project_name: "Snap Notes",
          selector_type: "ad_account",
          selector_value: "act_1",
          method: "manual",
        },
        {
          project_id: "p-run",
          project_name: "Run Club",
          selector_type: "ad_account",
          selector_value: "act_2",
          method: "auto",
        },
      ],
      streams: this.streams,
      errors: [
        {
          stream: "insights_daily",
          kind: "backfill",
          window_start: "2026-01-01",
          window_end: "2026-01-30",
          failed_at: "2026-10-31T12:05:00Z",
          error: "401 token rejected",
        },
      ],
    };
  }

  fetch = async (input: RequestInfo | URL): Promise<Response> => {
    const request = input instanceof Request ? input : new Request(input);
    const url = new URL(request.url);
    const text = request.method === "GET" ? "" : await request.text();
    const body: unknown = text === "" ? null : JSON.parse(text);
    this.requests.push(`${request.method} ${url.pathname}`);
    if (url.pathname === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (url.pathname === "/api/connections") return json([this.summary()]);
    if (url.pathname === "/api/connections/conn-ex") return json(this.detail());
    if (url.pathname === "/api/connections/conn-ex/credential" && request.method === "PUT") {
      this.credential = (body as { values: Record<string, string> }).values;
      return json(this.detail());
    }
    if (url.pathname === "/api/connections/conn-ex/writes" && request.method === "PUT") {
      const { values } = body as { values: Record<string, string> };
      if (values.token === "rejected") {
        return json({ detail: "the write credential was not saved: the token was rejected" }, 422);
      }
      this.writeCredential = values;
      return json(this.detail());
    }
    if (url.pathname === "/api/connections/conn-ex/writes" && request.method === "DELETE") {
      this.writeCredential = null;
      return json(this.detail());
    }
    if (url.pathname === "/api/connections/conn-ex/oauth/start" && request.method === "POST") {
      this.startBodies.push(body);
      const redirect = (body as { redirect_uri: string }).redirect_uri;
      return json({
        authorization_url: `https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=${redirect}`,
      });
    }
    if (url.pathname === "/api/oauth/complete" && request.method === "POST") {
      this.completed = body;
      const { code } = body as { code: string };
      return json(
        code === "good"
          ? { ok: true, connection_id: "conn-ex", error: null }
          : {
              ok: false,
              connection_id: "conn-ex",
              error: {
                kind: "AuthError",
                reason: "Google refused the sign-in code.",
                fix_url: null,
              },
            },
      );
    }
    const match = /^\/api\/connections\/conn-ex\/streams\/(\w+)$/.exec(url.pathname);
    if (match !== null && request.method === "PATCH") {
      const target = this.streams.find((s) => s.name === match[1]);
      if (target === undefined) return json({ detail: "no such stream" }, 404);
      const change = body as { enabled?: boolean; every?: string | null };
      if (change.every === "1h") {
        return json(
          { detail: "the schedule cannot be shorter than the connector's interval" },
          422,
        );
      }
      if (change.enabled !== undefined) target.enabled = change.enabled;
      if (change.every !== undefined) {
        target.every = change.every ?? target.declared_every;
        target.overridden = change.every !== null && change.every !== target.declared_every;
      }
      return json(this.detail());
    }
    if (url.pathname.startsWith("/api/connections/")) {
      return json({ detail: "connection nope does not exist" }, 404);
    }
    return json({ detail: `unexpected ${request.method} ${url.pathname}` }, 500);
  };
}

function stream(name: string, every: string, backfill: StreamInfo["backfill"]): StreamInfo {
  return {
    name,
    enabled: true,
    every,
    declared_every: every,
    overridden: false,
    restatement_days: 28,
    backfill_depth_days: 1095,
    retention_window_days: null,
    last_success_at: null,
    backfill,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(server: FakeConnections, path: string) {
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

describe("connections", () => {
  it("lists connections with their projects, credential state, expiry and streams", async () => {
    renderPanel(new FakeConnections(), "/connections");
    await screen.findByRole("heading", { level: 1, name: "Connections" });
    const table = await screen.findByRole("table", { name: "Saved connections" });
    const row = within(table).getByRole("row", { name: /Example Ads/ });
    expect(within(row).getByRole("link", { name: "Example Ads (Studio)" })).toBeInTheDocument();
    expect(row).toHaveTextContent("Run Club, Snap Notes");
    expect(row).toHaveTextContent("Not saved");
    expect(row).toHaveTextContent("Expires on 2026-12-01 00:00 UTC");
    expect(row).toHaveTextContent("2 of 2");
    // P13.07 (U-10): the catalog opens from here too, in a dialog with Close and Esc
    fireEvent.click(screen.getByRole("button", { name: "Connect a source" }));
    const catalog = await screen.findByRole("dialog", { name: "Connect a source" });
    expect(within(catalog).getByRole("button", { name: "Close" })).toBeInTheDocument();
    fireEvent.keyDown(catalog, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("replaces the credential without ever showing it", async () => {
    const server = new FakeConnections();
    const view = renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(screen.getByText("No credential is saved for this connection.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add a credential" }));
    fireEvent.click(screen.getByRole("button", { name: "Save the new credential" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Fill in: API token.");

    const field = screen.getByLabelText("API token");
    expect(field).toHaveAttribute("type", "password");
    fireEvent.change(field, { target: { value: SECRET } });
    fireEvent.click(screen.getByRole("button", { name: "Save the new credential" }));
    expect(await screen.findByRole("status")).toHaveTextContent("will not be shown again");
    expect(server.credential).toEqual({ token: SECRET });
    expect(screen.getByText(/A credential is saved/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Change the credential" })).toBeInTheDocument();
    expect(view.container.innerHTML).not.toContain(SECRET);
  });

  it("switches a stream off, reschedules it and shows backfill progress and errors", async () => {
    const server = new FakeConnections();
    renderPanel(server, "/connections/conn-ex");
    const streams = await screen.findByRole("list", { name: "Streams" });
    const insights = within(streams).getAllByRole("listitem")[0];
    if (insights === undefined) throw new Error("no stream row");
    expect(within(insights).getByLabelText("Backfill of insights_daily")).toHaveAttribute(
      "value",
      "2",
    );
    expect(insights).toHaveTextContent("2 of 4 windows done, 1 failed");
    expect(insights).toHaveTextContent("re-reads the last 28 days");

    fireEvent.click(within(insights).getByLabelText("Pull this stream"));
    await waitFor(() => {
      expect(within(insights).getByLabelText("Pull this stream")).not.toBeChecked();
    });
    expect(server.requests).toContain("PATCH /api/connections/conn-ex/streams/insights_daily");

    const schedule = within(insights).getByLabelText("Pull every");
    fireEvent.change(schedule, { target: { value: "1h" } });
    fireEvent.click(within(insights).getByRole("button", { name: "Save the schedule" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("cannot be shorter");

    fireEvent.change(schedule, { target: { value: "12h" } });
    fireEvent.click(within(insights).getByRole("button", { name: "Save the schedule" }));
    await within(insights).findByText("every 12h (the connector plans every 6h)");
    fireEvent.click(within(insights).getByRole("button", { name: "Use the connector's schedule" }));
    await within(insights).findByText("every 6h");
    expect(within(insights).getByLabelText("Pull every")).toHaveValue("6h");

    const errors = screen.getByRole("list", { name: "Recent errors" });
    expect(errors).toHaveTextContent("insights_daily · backfill · 2026-01-01 to 2026-01-30");
    expect(errors).toHaveTextContent("401 token rejected");
  });

  it("shows token expiry in the past as expired", () => {
    expect(expiryText(null)).toBe("No expiry");
    expect(expiryText("2026-01-01T00:00:00Z", new Date("2026-10-31T00:00:00Z"))).toBe(
      "Expired on 2026-01-01 00:00 UTC",
    );
  });
});

describe("sign in with the user's own OAuth client (P4.08)", () => {
  it("starts the sign-in with the panel's callback and opens the consent page", async () => {
    const server = new FakeConnections();
    server.userOAuth = true;
    server.credential = { client_id: "x" };
    const assign = vi.fn();
    vi.stubGlobal("location", { origin: "http://127.0.0.1:8484", assign });
    try {
      renderPanel(server, "/connections/conn-ex");
      fireEvent.click(await screen.findByRole("button", { name: "Sign in with Google" }));
      await waitFor(() => {
        expect(assign).toHaveBeenCalledWith(
          "https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=http://127.0.0.1:8484/oauth/callback",
        );
      });
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("hands the code back on the callback page and opens the connection", async () => {
    const server = new FakeConnections();
    renderPanel(server, "/oauth/callback?state=st-1&code=good");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(server.completed).toEqual({ state: "st-1", code: "good" });
  });

  it("takes TikTok's auth_code as the sign-in code (P6.04)", async () => {
    const server = new FakeConnections();
    renderPanel(server, "/oauth/callback?auth_code=good&code=&state=st-1");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(server.completed).toEqual({ state: "st-1", code: "good" });
  });

  it("shows why a sign-in failed and links back to the connection", async () => {
    renderPanel(new FakeConnections(), "/oauth/callback?state=st-1&code=bad");
    expect(await screen.findByRole("alert")).toHaveTextContent("Google refused the sign-in code.");
    expect(screen.getByRole("link", { name: "Back to the connection" })).toBeInTheDocument();
  });

  it("says when the sign-in was cancelled", async () => {
    const server = new FakeConnections();
    renderPanel(server, "/oauth/callback?error=access_denied&state=st-1");
    expect(await screen.findByRole("alert")).toHaveTextContent("The sign-in was cancelled.");
    expect(server.completed).toBeNull();
  });
});

describe("enable writes (P9.05, D-13)", () => {
  it("asks for a separate write credential only on Enable writes and never shows it", async () => {
    const server = new FakeConnections();
    server.credential = { token: "read" };
    const view = renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 2, name: "Writes" });
    expect(screen.getByText(/This connection is read-only/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Write: API token")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Enable writes" }));
    const field = screen.getByLabelText("Write: API token");
    expect(field).toHaveAttribute("type", "password");
    fireEvent.change(field, { target: { value: "rejected" } });
    fireEvent.click(screen.getByRole("button", { name: "Test and enable writes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the token was rejected");
    expect(server.writeCredential).toBeNull();

    fireEvent.change(field, { target: { value: SECRET } });
    fireEvent.click(screen.getByRole("button", { name: "Test and enable writes" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Writes are enabled");
    expect(server.writeCredential).toEqual({ token: SECRET });
    expect(server.credential).toEqual({ token: "read" });
    expect(view.container.innerHTML).not.toContain(SECRET);

    fireEvent.click(screen.getByRole("button", { name: "Disable writes" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Writes are disabled");
    expect(server.writeCredential).toBeNull();
    expect(server.requests).toContain("DELETE /api/connections/conn-ex/writes");
  });

  it("signs in a second time for writing on an OAuth source", async () => {
    const server = new FakeConnections();
    server.userOAuth = true;
    server.credential = { client_id: "x" };
    const assign = vi.fn();
    vi.stubGlobal("location", { origin: "http://127.0.0.1:8484", assign });
    try {
      renderPanel(server, "/connections/conn-ex");
      fireEvent.click(
        await screen.findByRole("button", { name: "Sign in with Google for writing" }),
      );
      await waitFor(() => {
        expect(assign).toHaveBeenCalled();
      });
      expect(server.startBodies).toEqual([
        { redirect_uri: "http://127.0.0.1:8484/oauth/callback", purpose: "write" },
      ]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("has no Writes section for a source without write actions", async () => {
    const server = new FakeConnections();
    server.writesAvailable = false;
    renderPanel(server, "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    expect(screen.queryByRole("heading", { level: 2, name: "Writes" })).toBeNull();
  });
});

describe("connections accessibility (P2.10)", () => {
  it("has no critical or serious axe findings on the list and a connection page", async () => {
    const view = renderPanel(new FakeConnections(), "/connections");
    await screen.findByRole("table", { name: "Saved connections" });
    await expectAccessible();
    view.unmount();

    renderPanel(new FakeConnections(), "/connections/conn-ex");
    await screen.findByRole("heading", { level: 1, name: "Example Ads (Studio)" });
    await expectAccessible();
  });
});
