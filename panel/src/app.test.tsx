// SPDX-License-Identifier: AGPL-3.0-only

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { createApiClient } from "@/api/client";

import { App } from "./app";
import { createAppRouter } from "./router";

// A signed-in panel whose setup is complete: the home route renders the Projects page.
const COMPLETE: Record<string, unknown> = {
  "/api/auth/status": {
    setup_required: false,
    authenticated: true,
    totp_enabled: false,
    csrf_token: "t",
  },
  "/api/setup": { completed: true },
  "/api/projects": [],
};
const client = createApiClient({
  baseUrl: "http://panel.test",
  fetch: (input: RequestInfo | URL) => {
    const request = input instanceof Request ? input : new Request(input);
    const body = COMPLETE[new URL(request.url).pathname];
    return Promise.resolve(
      new Response(JSON.stringify(body ?? { detail: "Not Found" }), {
        status: body === undefined ? 404 : 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
  },
});

describe("panel shell", () => {
  it("renders the home route inside the router and query providers", async () => {
    const router = createAppRouter({ initialPath: "/projects" });
    render(<App router={router} client={client} />);

    expect(await screen.findByRole("heading", { level: 1, name: "Projects" })).toBeInTheDocument();
    expect(screen.getByRole("main")).toBeInTheDocument();
  });

  it("renders a not-found page for unknown routes", async () => {
    const router = createAppRouter({ initialPath: "/does-not-exist" });
    render(<App router={router} client={client} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Page not found" }),
    ).toBeInTheDocument();
  });
});
