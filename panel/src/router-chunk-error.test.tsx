// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/api/client";
import { pageReload } from "@/shell/lazy-page";

import { App } from "./app";
import { createAppRouter } from "./router";

// P24.17 (ADR-0063): a tab left open across an upgrade asks for a chunk file that no longer exists. The
// page area shows the error state with Reload, inside the shell, never a blank page.
vi.mock("@/data/data-page", () => {
  throw new TypeError(
    "Failed to fetch dynamically imported module: http://panel.test/assets/data-Bx12cd.js",
  );
});

const SIGNED_IN: Record<string, unknown> = {
  "/api/auth/status": {
    setup_required: false,
    authenticated: true,
    totp_enabled: false,
    csrf_token: "t",
  },
  "/api/system": { name: "MIA", version: "0.9.2" },
  "/api/setup": { completed: true, master_key_downloadable: false },
  "/api/projects": [],
  "/api/actions": { pending_approval: 0, proposals: [] },
  "/api/connections": [],
};
const client = createApiClient({
  baseUrl: "http://panel.test",
  fetch: (input: RequestInfo | URL) => {
    const request = input instanceof Request ? input : new Request(input);
    const body = SIGNED_IN[new URL(request.url).pathname];
    return Promise.resolve(
      new Response(JSON.stringify(body ?? { detail: "not in this fake" }), {
        status: body === undefined ? 404 : 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
  },
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("a chunk that fails to load (P24.17)", () => {
  it("shows the error state with Reload inside the shell", async () => {
    const reload = vi.spyOn(pageReload, "reload").mockImplementation(() => undefined);
    const router = createAppRouter({ initialPath: "/data" });
    render(<App router={router} client={client} />);

    const alert = await screen.findByText("This page couldn't load");
    const main = screen.getByRole("main");
    expect(main).toContainElement(alert);
    expect(alert.closest("[data-state='error']")).not.toBeNull();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
    expect(within(main).queryByRole("heading", { name: "Data explorer" })).toBeNull();

    fireEvent.click(within(main).getByRole("button", { name: "Reload" }));
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
