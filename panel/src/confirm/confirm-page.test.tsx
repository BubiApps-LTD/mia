// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { createApiClient } from "@/api/client";
import { App } from "@/app";
import { createAppRouter } from "@/router";

const LINK = "link-0123456789abcdef";
const DIGEST = "a".repeat(64);
const FORM = {
  operation: "lake_compact_drop",
  title: "Drop invisible lake versions for good",
  summary: "Drop the old versions of every table",
  payload: { drop_invisible_versions: true },
  untrusted: ["summary", "payload"],
  digest: DIGEST,
  expires_at: "2026-12-10T10:15:00Z",
};

function signedIn(authenticated: boolean, posted: unknown[] = []) {
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: async (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const path = new URL(request.url).pathname;
      let body: unknown;
      let status = 200;
      if (path === "/api/auth/status") {
        body = { setup_required: false, authenticated, totp_enabled: false, csrf_token: "t" };
      } else if (path === `/api/confirm/${LINK}` && !authenticated) {
        status = 401;
        body = { detail: "login required" };
      } else if (path === `/api/confirm/${LINK}` && request.method === "GET") {
        body = FORM;
      } else if (path === `/api/confirm/${LINK}` && request.method === "POST") {
        posted.push(await request.json());
        body = { outcome: "done", reason: null };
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

describe("single-use confirm page (P16.22)", () => {
  it("asks a signed-out browser to sign in and never shows the request", async () => {
    const router = createAppRouter({ initialPath: `/confirm/${LINK}` });
    render(<App router={router} client={signedIn(false)} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in to confirm" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(FORM.summary)).not.toBeInTheDocument();
  });

  it("marks the agent's text and runs only with the password entered again", async () => {
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/confirm/${LINK}` });
    render(<App router={router} client={signedIn(true, posted)} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: `Confirm: ${FORM.title}` }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Written by your agent/)).toBeInTheDocument();
    expect(screen.getByText(FORM.summary)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Confirm and run" }));
    expect(await screen.findByText("Enter your password.")).toBeInTheDocument();
    expect(posted).toEqual([]);

    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "the password" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm and run" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Done" })).toBeInTheDocument();
    expect(posted).toEqual([{ digest: DIGEST, password: "the password" }]);
  });
});
