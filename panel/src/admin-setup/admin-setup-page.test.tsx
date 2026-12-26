// SPDX-License-Identifier: AGPL-3.0-only

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AllowAgent } from "@/mcp/allow-agent";
import { createApiClient } from "@/api/client";
import { ApiContext } from "@/api/context";
import { App } from "@/app";
import { createAppRouter } from "@/router";
import { KEY_DOWNLOAD_SESSION_KEY } from "@/setup/key-step";

const LINK = "link-0123456789abcdef";
const PASSWORD = "correct horse battery staple";

/** A fresh install behind the admin setup link (P16.15); `gone` makes the link unknown, used or expired. */
function fakePanel(posted: string[], gone = false) {
  let signedIn = false;
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: async (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const route = `${request.method} ${new URL(request.url).pathname}`;
      let body: unknown;
      let status = 200;
      if (request.method === "POST") posted.push(route);
      if (route === "GET /api/auth/status") {
        body = {
          setup_required: !signedIn,
          authenticated: signedIn,
          totp_enabled: false,
          csrf_token: signedIn ? "t" : null,
        };
      } else if (route === `GET /api/admin-setup/${LINK}` && gone) {
        status = 404;
        body = { detail: "this link is unknown, used or expired; ask your agent for a new one" };
      } else if (route === `GET /api/admin-setup/${LINK}`) {
        // P24.95: the signed-in browser keeps the page after the password step
        body = { password_set: signedIn, expires_at: "2026-12-21T10:00:00Z" };
      } else if (route === `POST /api/admin-setup/${LINK}`) {
        expect(await request.json()).toEqual({ password: PASSWORD });
        signedIn = true;
        status = 201;
        body = { setup_required: false, authenticated: true, totp_enabled: false, csrf_token: "t" };
      } else if (route === "GET /api/setup") {
        body = {
          master_key: {
            key_id: "mk_0123456789abcdef",
            generated: true,
            served_at: null,
            downloadable: true,
            downloaded_at: null,
          },
          mode: null,
          demo: { status: "idle", error: null, window_start: null, window_end: null },
          project_id: null,
          completed: false,
          completed_at: null,
          starter_questions: [],
        };
      } else {
        status = 404;
        body = { detail: "Not Found" };
      }
      return new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
      });
    },
  });
}

afterEach(() => {
  window.sessionStorage.clear(); // a used link is remembered per tab (P24.07)
});

describe("single-use admin setup page (P16.15)", () => {
  it("sets the password once, then offers two-factor sign-in and the key backup", async () => {
    const posted: string[] = [];
    const router = createAppRouter({ initialPath: `/admin-setup/${LINK}` });
    render(<App router={router} client={fakePanel(posted)} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Set up MIA's admin account" }),
    ).toBeInTheDocument();
    // P24.07: the lockup, the way back and the step in four
    expect(screen.getAllByRole("img", { name: "M.I.A" }).length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Back to the panel" })).toBeInTheDocument();
    expect(screen.getByText("Step 1 of 4: Password")).toBeInTheDocument();
    fireEvent.change(await screen.findByLabelText("Password"), { target: { value: "short" } });
    fireEvent.change(screen.getByLabelText("Repeat the password"), { target: { value: "short" } });
    fireEvent.click(screen.getByRole("button", { name: "Save password" }));
    expect(await screen.findByText("Use at least 8 characters.")).toBeInTheDocument();
    expect(posted).toEqual([]);

    fireEvent.change(screen.getByLabelText("Password"), { target: { value: PASSWORD } });
    fireEvent.change(screen.getByLabelText("Repeat the password"), { target: { value: PASSWORD } });
    fireEvent.click(screen.getByRole("button", { name: "Save password" }));
    expect(
      await screen.findByText("The password is saved and you are signed in."),
    ).toBeInTheDocument();
    expect(posted).toEqual([`POST /api/admin-setup/${LINK}`]);

    expect(screen.getByText("Step 2 of 4: Two-factor sign-in")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Skip for now" }));
    expect(
      await screen.findByRole("heading", { level: 2, name: "Encryption key" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Step 3 of 4: Encryption key")).toBeInTheDocument();
  });

  it("says the link is gone without showing a form", async () => {
    const router = createAppRouter({ initialPath: `/admin-setup/${LINK}` });
    render(<App router={router} client={fakePanel([], true)} />);

    expect(await screen.findByRole("heading", { level: 1, name: /expired/ })).toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to the panel" })).toBeInTheDocument();
  });
});

/** P24.95: the browser the page signed in reloads it (or opens a second tab) before the wizard ends. */
function keptPanel({ confirmed }: { confirmed: boolean }) {
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const route = `${request.method} ${new URL(request.url).pathname}`;
      let body: unknown;
      let status = 200;
      if (route === "GET /api/auth/status") {
        body = { setup_required: false, authenticated: true, totp_enabled: false, csrf_token: "t" };
      } else if (route === `GET /api/admin-setup/${LINK}`) {
        body = { password_set: true, expires_at: "2026-12-21T10:00:00Z" };
      } else if (route === "GET /api/setup") {
        body = {
          master_key: {
            key_id: KEY_ID,
            generated: true,
            served_at: "2026-12-21T09:05:00Z",
            downloadable: !confirmed,
            downloaded_at: confirmed ? "2026-12-21T09:06:00Z" : null,
          },
          mode: null,
          demo: { status: "idle", error: null, window_start: null, window_end: null },
          project_id: null,
          completed: false,
          completed_at: null,
          starter_questions: [],
        };
      } else {
        status = 404;
        body = { detail: "Not Found" };
      }
      return Promise.resolve(
        new Response(JSON.stringify(body), {
          status,
          headers: { "Content-Type": "application/json" },
        }),
      );
    },
  });
}

const KEY_ID = "mk_0123456789abcdef";

describe("the admin setup page keeps its place (P24.95)", () => {
  afterEach(() => {
    window.localStorage.clear();
  });

  it("goes on at the key step after a reload, and remembers the download made in this browser", async () => {
    // the key file was downloaded in this browser before the reload (or in another tab)
    window.localStorage.setItem(KEY_DOWNLOAD_SESSION_KEY, KEY_ID);
    const router = createAppRouter({ initialPath: `/admin-setup/${LINK}` });
    render(<App router={router} client={keptPanel({ confirmed: false })} />);

    expect(await screen.findByText("Step 3 of 4: Encryption key")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /expired/ })).toBeNull();
    expect(screen.queryByLabelText("Password")).toBeNull();
    // red before P24.95: the reload forgot the download, so the box stayed disabled
    expect(
      screen.getByLabelText("I saved the key file somewhere other than this server"),
    ).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Download key file" })).toBeNull();
  });

  it("goes on past a confirmed key backup to the last step", async () => {
    const router = createAppRouter({ initialPath: `/admin-setup/${LINK}` });
    render(<App router={router} client={keptPanel({ confirmed: true })} />);

    expect(await screen.findByText("Step 4 of 4: Allow this agent")).toBeInTheDocument();
    expect(screen.queryByText("Step 3 of 4: Encryption key")).toBeNull();
  });
});

describe('"Allow this agent" on the admin setup page (P21.08)', () => {
  function grantPanel(puts: unknown[]) {
    return createApiClient({
      baseUrl: "http://panel.test",
      fetch: async (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        const route = `${request.method} ${new URL(request.url).pathname}`;
        const tab = {
          endpoint: "http://127.0.0.1:8790/mcp",
          public_url: null,
          tokens: [],
          projects: [{ project_id: "cafe-odeme", name: "Cafe Odeme" }],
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
        if (route === "PUT /api/mcp/agent-grant") puts.push(await request.json());
        const known = route === "GET /api/mcp" || route === "PUT /api/mcp/agent-grant";
        return new Response(JSON.stringify(known ? tab : { detail: "Not Found" }), {
          status: known ? 200 : 404,
          headers: { "Content-Type": "application/json" },
        });
      },
    });
  }

  it("pre-selects the setup preset, offers nothing beyond it and stores a narrowed grant", async () => {
    const puts: unknown[] = [];
    const done = vi.fn();
    render(
      <ApiContext.Provider value={grantPanel(puts)}>
        <QueryClientProvider client={new QueryClient()}>
          <AllowAgent onNext={done} />
        </QueryClientProvider>
      </ApiContext.Provider>,
    );
    expect(
      await screen.findByRole("heading", { level: 2, name: "Allow this agent" }),
    ).toBeInTheDocument();
    const boxes = screen.getAllByRole("checkbox");
    expect(boxes).toHaveLength(5);
    for (const box of boxes) expect(box).toBeChecked();
    expect(screen.queryByLabelText("Suggest ad changes")).toBeNull();
    expect(screen.queryByLabelText("Administer")).toBeNull();
    // P24.79: the page says Suggest ad changes is asked for later, with its own token
    expect(
      screen.getByText(
        "Suggesting ad changes is not part of this access: your agent asks for it later, and you confirm it on Agents & access with its own token.",
      ),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Key entry pages"));
    fireEvent.click(screen.getByLabelText("Only some projects"));
    fireEvent.click(screen.getByRole("button", { name: "Allow this agent" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose at least one project");
    expect(puts).toEqual([]);
    fireEvent.click(screen.getByLabelText("Cafe Odeme"));
    fireEvent.click(screen.getByRole("button", { name: "Allow this agent" }));
    await waitFor(() => {
      expect(done).toHaveBeenCalledTimes(1);
    });
    expect(puts).toEqual([
      { scopes: ["read", "sync", "memory", "configure"], projects: ["cafe-odeme"] },
    ]);
  });
});
