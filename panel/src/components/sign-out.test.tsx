// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { createApiClient, getCsrfToken, setCsrfToken } from "@/api/client";
import { App } from "@/app";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** A signed-in panel whose logout answers with `logoutStatus`; records every request. */
class FakePanel {
  signedIn = true;
  /** While true, the logout request fails like a dropped connection (fetch rejects). */
  offline = false;
  calls: { method: string; path: string; csrf: string | null }[] = [];

  constructor(private readonly logoutStatus = 204) {}

  client() {
    return createApiClient({
      baseUrl: "http://panel.test",
      csrfToken: getCsrfToken,
      fetch: (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        if (this.offline && new URL(request.url).pathname === "/api/auth/logout") {
          return Promise.reject(new TypeError("Failed to fetch"));
        }
        return Promise.resolve(this.handle(request));
      },
    });
  }

  private handle(request: Request): Response {
    const path = new URL(request.url).pathname;
    this.calls.push({ method: request.method, path, csrf: request.headers.get("X-CSRF-Token") });
    if (path === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: this.signedIn,
        totp_enabled: false,
        csrf_token: this.signedIn ? "csrf-1" : null,
      });
    }
    if (!this.signedIn) return json({ detail: "Not signed in." }, 401);
    if (path === "/api/auth/logout" && request.method === "POST") {
      if (this.logoutStatus !== 204)
        return json({ detail: "The panel is busy." }, this.logoutStatus);
      this.signedIn = false;
      return new Response(null, { status: 204 });
    }
    if (path === "/api/setup") return json({ completed: true });
    if (path === "/api/projects") return json([]);
    return json({ detail: "Not Found" }, 404);
  }
}

/** Sign out from the shell's account menu (P13.04; it was a header button before). */
async function clickSignOut() {
  const account = await screen.findByRole("button", { name: /^Account/ });
  expect(account.closest("[data-slot=sidebar]")).not.toBeNull();
  fireEvent.keyDown(account, { key: "Enter" });
  const menu = await screen.findByRole("menu");
  fireEvent.click(within(menu).getByRole("menuitem", { name: "Sign out" }));
}

describe("sign out from the account menu (P2.16, P13.04)", () => {
  it("ends the session, clears the cache and lands on the sign-in page", async () => {
    setCsrfToken(null);
    const panel = new FakePanel();
    const router = createAppRouter({ initialPath: "/" });
    render(<App router={router} client={panel.client()} />);

    expect(await screen.findByRole("heading", { level: 1, name: "Projects" })).toBeInTheDocument();
    await screen.findByRole("button", { name: /^Account/ });
    await expectAccessible();

    await clickSignOut();

    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in to MIA" }),
    ).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
    const logout = panel.calls.filter((c) => c.path === "/api/auth/logout");
    expect(logout).toEqual([{ method: "POST", path: "/api/auth/logout", csrf: "csrf-1" }]);
    expect(getCsrfToken()).toBeNull();
    // The cached signed-in status was dropped, not reused: status was fetched again after logout.
    const lastLogout = panel.calls.findIndex((c) => c.path === "/api/auth/logout");
    expect(panel.calls.slice(lastLogout + 1).some((c) => c.path === "/api/auth/status")).toBe(true);
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
    await expectAccessible();
  });

  it("keeps the session and shows the error when logout fails", async () => {
    setCsrfToken(null);
    const panel = new FakePanel(500);
    const router = createAppRouter({ initialPath: "/" });
    render(<App router={router} client={panel.client()} />);

    await clickSignOut();

    expect(await screen.findByRole("alert")).toHaveTextContent("The panel is busy.");
    expect(router.state.location.pathname).toBe("/");
    expect(getCsrfToken()).toBe("csrf-1");
    await waitFor(() => {
      expect(screen.queryByRole("menu")).toBeNull();
    });
    await expectAccessible();
  });

  it("recovers from a network failure and signs out once the panel is reachable (P2.18)", async () => {
    setCsrfToken(null);
    const panel = new FakePanel();
    panel.offline = true;
    const router = createAppRouter({ initialPath: "/" });
    render(<App router={router} client={panel.client()} />);

    await clickSignOut();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Sign-out failed: the panel could not be reached.",
    );
    await waitFor(() => {
      expect(screen.queryByRole("menu")).toBeNull();
    });
    expect(router.state.location.pathname).toBe("/");
    expect(getCsrfToken()).toBe("csrf-1");
    await expectAccessible();

    // Connectivity returns: the same button works again.
    panel.offline = false;
    await clickSignOut();
    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in to MIA" }),
    ).toBeInTheDocument();
    expect(getCsrfToken()).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("is not offered to a browser that is not signed in", async () => {
    setCsrfToken(null);
    const panel = new FakePanel();
    panel.signedIn = false;
    const router = createAppRouter({ initialPath: "/login" });
    render(<App router={router} client={panel.client()} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in to MIA" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  });
});
