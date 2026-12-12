// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { App } from "@/app";
import { createApiClient, getCsrfToken, type MemorySettingsView, setCsrfToken } from "@/api/client";
import { createAppRouter } from "@/router";
import { expectAccessible } from "@/test/axe";

// P19.05 (docs/product/project-memory-tasks.md#p1905): the project Settings tab's Memory card. Memory on or
// off, the allow-listed support e-mail and "Review every agent write" (panel-only), the limits read-only and
// the rules page agents read.

const PROJECT = {
  project_id: "p-1",
  name: "Snap Notes",
  aliases: [],
  description: null,
  reporting_currency_hint: null,
  created_at: "2026-10-31T12:00:00Z",
  apps: [],
};

class FakeSettings {
  settings: MemorySettingsView = {
    provenance: "provenance: test",
    project_id: "p-1",
    enabled: true,
    support_email: null,
    review_every_write: false,
    limits: [
      { limit: "line in a body", value: "≤ 500 B" },
      { limit: "active notes per project (hubs, topics and the runlog)", value: "≤ 30" },
    ],
    rules: "mia://memory/rules",
    rules_page:
      "# Project memory rules\n\n## What belongs in memory\n\n- Only what MIA cannot show.\n",
  };
  sent: { method: string; path: string; body: unknown }[] = [];
  refuse = false;

  client() {
    return createApiClient({
      baseUrl: "http://panel.test",
      fetch: async (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        return this.handle(request);
      },
      csrfToken: getCsrfToken,
    });
  }

  private async handle(request: Request): Promise<Response> {
    const path = new URL(request.url).pathname;
    if (path === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (path === "/api/system") return json({ name: "MIA", version: "1.0.0" });
    if (path === "/api/setup") return json({ completed: true, master_key_downloadable: false });
    if (path === "/api/projects") return json([PROJECT]);
    if (path === "/api/projects/p-1")
      return json({ project: PROJECT, bindings: [], connections: [] });
    if (path === "/api/actions") return json({ pending_approval: 0, proposals: [] });
    if (path === "/api/projects/p-1/memory/settings" && request.method === "GET")
      return json(this.settings);
    if (path.startsWith("/api/projects/p-1/memory/settings")) {
      const body = (await request.json()) as Record<string, unknown>;
      this.sent.push({ method: request.method, path, body });
      if (this.refuse)
        return json(
          {
            detail: {
              code: "memory_settings",
              message: "memory_settings: support_email must be one e-mail address",
            },
          },
          422,
        );
      this.settings = { ...this.settings, ...body };
      if (typeof body.support_email === "string")
        this.settings.support_email = body.support_email.trim().toLowerCase() || null;
      return json(this.settings);
    }
    return json({ detail: `not in this fake: ${request.method} ${path}` }, 404);
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderAt(fake: FakeSettings, path: string) {
  const router = createAppRouter({ initialPath: path });
  render(<App router={router} client={fake.client()} />);
  return router;
}

async function card() {
  return screen.findByRole("region", { name: "Memory" });
}

beforeEach(() => {
  setCsrfToken(null);
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
});

describe("Settings tab: Memory card", () => {
  it("shows the three controls, the limits read-only and the rules page", async () => {
    renderAt(new FakeSettings(), "/projects/p-1/settings");
    const memory = await card();
    expect(await within(memory).findByRole("switch", { name: "Project memory" })).toBeChecked();
    expect(
      within(memory).getByRole("switch", { name: "Review every agent write" }),
    ).not.toBeChecked();
    expect(within(memory).getByLabelText("Support e-mail allowed in notes (optional)")).toHaveValue(
      "",
    );
    const limits = within(memory).getByRole("table", { name: "Memory limits" });
    expect(within(limits).getByRole("row", { name: "line in a body ≤ 500 B" })).toBeInTheDocument();
    expect(within(limits).queryByRole("textbox")).toBeNull();
    fireEvent.click(within(memory).getByText("Rules agents follow"));
    expect(within(memory).getByRole("heading", { name: "What belongs in memory" })).toBeVisible();
    expect(within(memory).getByText("mia://memory/rules")).toBeInTheDocument();
    await expectAccessible(document.body);
  });

  it("turns memory off and says what that means, deleting nothing", async () => {
    const fake = new FakeSettings();
    renderAt(fake, "/projects/p-1/settings");
    const memory = await card();
    const toggle = await within(memory).findByRole("switch", { name: "Project memory" });
    fireEvent.click(toggle);
    await waitFor(() => {
      expect(toggle).not.toBeChecked();
    });
    expect(fake.sent).toEqual([
      { method: "PATCH", path: "/api/projects/p-1/memory/settings", body: { enabled: false } },
    ]);
    expect(within(memory).getByText(/Memory is off/)).toHaveTextContent(
      "Memory is off: agents get no brief and the memory tools refuse this project. Your notes are kept.",
    );
  });

  it("holds every agent write for review through the panel-only switch", async () => {
    const fake = new FakeSettings();
    renderAt(fake, "/projects/p-1/settings");
    const memory = await card();
    const review = await within(memory).findByRole("switch", { name: "Review every agent write" });
    fireEvent.click(review);
    await waitFor(() => {
      expect(review).toBeChecked();
    });
    expect(fake.sent).toEqual([
      {
        method: "PUT",
        path: "/api/projects/p-1/memory/settings/review",
        body: { review_every_write: true },
      },
    ]);
  });

  it("saves the support e-mail and shows a refusal next to the field", async () => {
    const fake = new FakeSettings();
    renderAt(fake, "/projects/p-1/settings");
    const memory = await card();
    const field = await within(memory).findByLabelText(
      "Support e-mail allowed in notes (optional)",
    );
    fake.refuse = true;
    fireEvent.change(field, { target: { value: "not an address" } });
    fireEvent.click(within(memory).getByRole("button", { name: "Save e-mail" }));
    expect(
      await within(memory).findByText("memory_settings: support_email must be one e-mail address"),
    ).toBeInTheDocument();
    expect(field).toHaveValue("not an address"); // the typed text stays
    fake.refuse = false;
    fireEvent.change(field, { target: { value: "Help@SnapNotes.example" } });
    fireEvent.click(within(memory).getByRole("button", { name: "Save e-mail" }));
    await waitFor(() => {
      expect(field).toHaveValue("help@snapnotes.example");
    });
    expect(fake.sent.at(-1)).toEqual({
      method: "PATCH",
      path: "/api/projects/p-1/memory/settings",
      body: { support_email: "Help@SnapNotes.example" },
    });
    expect(within(memory).getByRole("status")).toHaveTextContent("Saved.");
  });
});
