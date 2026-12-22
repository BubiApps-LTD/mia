// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { createApiClient } from "@/api/client";
import { App } from "@/app";
import { createAppRouter } from "@/router";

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
      } else if (route === `GET /api/admin-setup/${LINK}` && (gone || signedIn)) {
        status = 404;
        body = { detail: "this link is unknown, used or expired; ask your agent for a new one" };
      } else if (route === `GET /api/admin-setup/${LINK}`) {
        body = { password_set: false, expires_at: "2026-12-21T10:00:00Z" };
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

describe("single-use admin setup page (P16.15)", () => {
  it("sets the password once, then offers two-factor sign-in and the key backup", async () => {
    const posted: string[] = [];
    const router = createAppRouter({ initialPath: `/admin-setup/${LINK}` });
    render(<App router={router} client={fakePanel(posted)} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Set up MIA's admin account" }),
    ).toBeInTheDocument();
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

    fireEvent.click(screen.getByRole("button", { name: "Skip for now" }));
    expect(
      await screen.findByRole("heading", { level: 2, name: "Encryption key" }),
    ).toBeInTheDocument();
  });

  it("says the link is gone without showing a form", async () => {
    const router = createAppRouter({ initialPath: `/admin-setup/${LINK}` });
    render(<App router={router} client={fakePanel([], true)} />);

    expect(await screen.findByText(/unknown, used or expired/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
  });
});
