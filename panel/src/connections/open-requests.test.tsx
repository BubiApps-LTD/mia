// SPDX-License-Identifier: AGPL-3.0-only

import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import {
  createApiClient,
  getCsrfToken,
  type OpenRequest,
  type OpenRequests,
  setCsrfToken,
} from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

function request(overrides: Partial<OpenRequest>): OpenRequest {
  return {
    purpose: "credential",
    write_key: false,
    requester: "Агент 東京",
    project_id: "p-puzzle",
    project_name: "Пазл 東京",
    connection_id: "conn-g",
    connection_name: "Реклама 東京 Network",
    action_id: null,
    created_at: "2026-12-21T14:00:00Z",
    expires_at: "2026-12-21T14:15:00Z",
    ...overrides,
  };
}

/** An in-memory stand-in for the Connections page's routes with `GET /api/human-links/open` (P24.10). */
class FakeOpenRequests {
  open: OpenRequests = { requests: [] };

  fetch = (input: RequestInfo | URL): Promise<Response> => Promise.resolve(this.answer(input));

  answer(input: RequestInfo | URL): Response {
    const req = input instanceof Request ? input : new Request(input);
    const url = new URL(req.url);
    if (url.pathname === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (url.pathname === "/api/human-links/open") return json(this.open);
    if (url.pathname === "/api/projects") return json([]);
    if (url.pathname === "/api/setup") return json({ completed: true });
    if (url.pathname === "/api/connections") return json([]);
    if (url.pathname === "/api/unassigned") {
      return json({
        campaigns: [],
        store_apps: [],
        ad_units: [],
        projects: [],
        generation: null,
        published_at: null,
        truncated: false,
      });
    }
    if (url.pathname === "/api/actions") return json({ actions: [] });
    return json({ detail: `unexpected ${req.method} ${url.pathname}` }, 500);
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel(server: FakeOpenRequests) {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: server.fetch,
    csrfToken: getCsrfToken,
  });
  return render(<App router={createAppRouter({ initialPath: "/connections" })} client={client} />);
}

beforeEach(() => {
  setCsrfToken(null);
});

describe("open requests (P24.10)", () => {
  it("says no request is open on a new install", async () => {
    renderPanel(new FakeOpenRequests());
    const section = await screen.findByRole("region", { name: "Open requests" });
    expect(await within(section).findByText("No open requests")).toBeInTheDocument();
    expect(within(section).queryByRole("table")).toBeNull();
  });

  it("lists one row per open page with who asked and its expiry in UTC, never a link", async () => {
    const server = new FakeOpenRequests();
    server.open = {
      requests: [
        request({}),
        request({
          purpose: "review",
          requester: "<b>Агент</b> 東京",
          connection_id: null,
          connection_name: null,
          action_id: "act_1",
          expires_at: "2026-12-21T14:20:00Z",
        }),
        request({
          write_key: true,
          project_id: null,
          project_name: null,
          expires_at: "2026-12-21T14:25:00Z",
        }),
        request({ purpose: "oauth", expires_at: "2026-12-21T14:30:00Z" }),
      ],
    };
    const { container } = renderPanel(server);
    const section = await screen.findByRole("region", { name: "Open requests" });
    const table = await within(section).findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(4);
    const [key, review, write, signIn] = rows as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ];
    expect(key).toHaveTextContent("Enter a key");
    expect(key).toHaveTextContent("Реклама 東京 Network");
    expect(key).toHaveTextContent("Агент 東京");
    expect(key).toHaveTextContent("Пазл 東京");
    expect(key).toHaveTextContent("2026-12-21 14:15 UTC");
    expect(within(key).getByRole("link", { name: "Реклама 東京 Network" })).toHaveAttribute(
      "href",
      "/connections/conn-g",
    );
    expect(review).toHaveTextContent("Review an ad change");
    expect(within(review).getByRole("link", { name: "Approvals" })).toHaveAttribute(
      "href",
      "/actions",
    );
    // a requester name is text, never markup
    expect(within(review).getByText("<b>Агент</b> 東京")).toBeInTheDocument();
    expect(container.querySelector("td b")).toBeNull();
    expect(review).toHaveTextContent("2026-12-21 14:20 UTC");
    expect(write).toHaveTextContent("Enter a write key");
    expect(write).toHaveTextContent("No project");
    expect(signIn).toHaveTextContent("Sign in to a source");
    expect(section).not.toHaveTextContent(/act_1|\bAM\b|\bPM\b/);
    await expectAccessible(container);
  });
});
