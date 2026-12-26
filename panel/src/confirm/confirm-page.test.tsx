// SPDX-License-Identifier: AGPL-3.0-only

import { focusManager } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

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
  expires_at: "2999-12-10T10:15:00Z",
  requester: "ops agent",
};

function signedIn(
  authenticated: boolean,
  posted: unknown[] = [],
  {
    totp = false,
    outcome = { outcome: "done", reason: null },
    postStatus = 200,
    form = FORM,
  }: { totp?: boolean; outcome?: unknown; postStatus?: number; form?: unknown } = {},
) {
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: async (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const path = new URL(request.url).pathname;
      let body: unknown;
      let status = 200;
      if (path === "/api/auth/status") {
        body = { setup_required: false, authenticated, totp_enabled: totp, csrf_token: "t" };
      } else if (path === `/api/confirm/${LINK}` && !authenticated) {
        status = 401;
        body = { detail: "login required" };
      } else if (path === `/api/confirm/${LINK}` && request.method === "GET") {
        body = form;
      } else if (path === `/api/confirm/${LINK}` && request.method === "POST") {
        posted.push(await request.json());
        status = postStatus;
        body = postStatus === 200 ? outcome : { detail: "refused" };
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
  afterEach(() => {
    window.sessionStorage.clear();
  });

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

    fireEvent.click(screen.getByRole("button", { name: "Yes, run it" }));
    expect(await screen.findByText("Enter your password.")).toBeInTheDocument();
    expect(posted).toEqual([]);

    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "the password" } });
    fireEvent.click(screen.getByRole("button", { name: "Yes, run it" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Done" })).toBeInTheDocument();
    expect(posted).toEqual([{ digest: DIGEST, password: "the password" }]);
  });

  it("wraps a payload value at separators, never inside a table name (P24.63)", async () => {
    const tables = ["core.fact_ad_spend_daily", "core.dim_app"];
    const router = createAppRouter({ initialPath: `/confirm/${LINK}` });
    render(
      <App
        router={router}
        client={signedIn(true, [], { form: { ...FORM, payload: { tables } } })}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: `Confirm: ${FORM.title}` });
    const value = screen.getByText((_, el) => el?.tagName === "DD");
    expect(value.textContent).toBe(JSON.stringify(tables));
    expect(value).not.toHaveClass("break-all");
    expect(value).toHaveClass("break-words", "whitespace-pre-wrap");
  });

  it("offers a clear way out, the lockup and who asked (X-37, J-40)", async () => {
    const router = createAppRouter({ initialPath: `/confirm/${LINK}` });
    render(<App router={router} client={signedIn(true)} />);
    await screen.findByRole("heading", { level: 1, name: `Confirm: ${FORM.title}` });
    expect(screen.getAllByRole("img", { name: "M.I.A" }).length).toBeGreaterThan(0);
    expect(screen.getByText(/Asked by/)).toHaveTextContent("Asked by ops agent.");
    expect(screen.getByRole("button", { name: "Yes, run it" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Don't run it" })).toHaveAttribute("href", "/");
    // P24.65 (XF-06): the way out is the outline button every Cancel uses, still a link to /
    expect(screen.getByRole("link", { name: "Don't run it" })).toHaveAttribute(
      "data-variant",
      "outline",
    );
    expect(screen.queryByRole("button", { name: "Confirm and run" })).not.toBeInTheDocument();
  });

  it("asks for the password and the authenticator code when two-factor sign-in is on (P24.51)", async () => {
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/confirm/${LINK}` });
    render(<App router={router} client={signedIn(true, posted, { totp: true })} />);
    await screen.findByRole("heading", { level: 1, name: `Confirm: ${FORM.title}` });
    const password = screen.getByLabelText("Password");
    const code = screen.getByLabelText("Authenticator code");
    expect(code).toHaveAttribute("inputmode", "numeric");
    expect(code).toHaveAttribute("autocomplete", "one-time-code");
    expect(screen.queryByLabelText("Password or authenticator code")).not.toBeInTheDocument();
    fireEvent.change(password, { target: { value: "the password" } });
    fireEvent.click(screen.getByRole("button", { name: "Yes, run it" }));
    expect(
      await screen.findByText("Enter your password and your authenticator code."),
    ).toBeInTheDocument();
    expect(posted).toEqual([]);
    fireEvent.change(code, { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Yes, run it" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Done" })).toBeInTheDocument();
    expect(posted).toEqual([{ digest: DIGEST, password: "the password", totp_code: "123456" }]);
  });

  it("never says 'or your password' without two-factor sign-in", async () => {
    const router = createAppRouter({ initialPath: `/confirm/${LINK}` });
    render(<App router={router} client={signedIn(true)} />);
    await screen.findByRole("heading", { level: 1, name: `Confirm: ${FORM.title}` });
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
    expect(screen.queryByText(/code/i)).not.toBeInTheDocument();
  });

  it("shows a wrong password as an error and keeps the form (wrong code)", async () => {
    const router = createAppRouter({ initialPath: `/confirm/${LINK}` });
    render(<App router={router} client={signedIn(true, [], { postStatus: 403 })} />);
    await screen.findByRole("heading", { level: 1, name: `Confirm: ${FORM.title}` });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong one" } });
    fireEvent.click(screen.getByRole("button", { name: "Yes, run it" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("refused");
    expect(screen.getByRole("button", { name: "Yes, run it" })).toBeInTheDocument();
  });

  it("links the panel and gives the agent's retry text after a failed job (X-37)", async () => {
    const router = createAppRouter({ initialPath: `/confirm/${LINK}` });
    render(
      <App
        router={router}
        client={signedIn(true, [], {
          outcome: { outcome: "failed", reason: "OSError: disk full" },
        })}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: `Confirm: ${FORM.title}` });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "the password" } });
    fireEvent.click(screen.getByRole("button", { name: "Yes, run it" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "The job failed" }),
    ).toBeInTheDocument();
    expect(screen.getByText("OSError: disk full")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Activity in the panel" })).toHaveAttribute(
      "href",
      "/activity",
    );
    expect(screen.getByRole("region", { name: "Text for your agent" })).toHaveTextContent(
      `The job "${FORM.title}" failed`,
    );
  });

  it("shows the expired state for a gone link", async () => {
    const client = createApiClient({
      baseUrl: "http://panel.test",
      fetch: (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        const path = new URL(request.url).pathname;
        const auth = path === "/api/auth/status";
        const body = auth
          ? { setup_required: false, authenticated: true, totp_enabled: false, csrf_token: "t" }
          : { detail: "this link is unknown, used or expired" };
        return Promise.resolve(
          new Response(JSON.stringify(body), {
            status: auth ? 200 : 404,
            headers: { "Content-Type": "application/json" },
          }),
        );
      },
    });
    render(<App router={createAppRouter({ initialPath: `/confirm/${LINK}` })} client={client} />);
    expect(await screen.findByRole("heading", { level: 1, name: /expired/ })).toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
    // P24.52: a dead link says what did not happen and where an outcome is
    expect(
      screen.getByText("If it expired, nothing ran; if it was used, the outcome is in Activity."),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Activity" })).toHaveAttribute(
      "href",
      "/activity",
    );
  });

  it("keeps the outcome when the stale form is fetched again and the used link answers 404 (KARAR r1)", async () => {
    // The link is consumed by the POST; every GET after it is the server's one 404.
    let used = false;
    let gets = 0;
    const client = createApiClient({
      baseUrl: "http://panel.test",
      fetch: (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        const path = new URL(request.url).pathname;
        let body: unknown = { detail: "Not Found" };
        let status = 404;
        if (path === "/api/auth/status") {
          status = 200;
          body = {
            setup_required: false,
            authenticated: true,
            totp_enabled: false,
            csrf_token: "t",
          };
        } else if (path === `/api/confirm/${LINK}` && request.method === "GET") {
          gets += 1;
          if (!used) {
            status = 200;
            body = FORM;
          }
        } else if (path === `/api/confirm/${LINK}` && request.method === "POST") {
          used = true;
          status = 200;
          body = { outcome: "done", reason: null };
        }
        return Promise.resolve(
          new Response(JSON.stringify(body), {
            status,
            headers: { "Content-Type": "application/json" },
          }),
        );
      },
    });
    const router = createAppRouter({ initialPath: `/confirm/${LINK}` });
    render(<App router={router} client={client} />);
    await screen.findByRole("heading", { level: 1, name: `Confirm: ${FORM.title}` });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "the password" } });
    fireEvent.click(screen.getByRole("button", { name: "Yes, run it" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Done" })).toBeInTheDocument();

    // 31 s later the form query is stale; the owner returns to the tab
    const start = Date.now();
    const clock = vi.spyOn(Date, "now").mockReturnValue(start + 31_000);
    try {
      act(() => {
        focusManager.setFocused(false);
        focusManager.setFocused(true);
      });
      await waitFor(() => {
        expect(gets).toBe(2);
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 50));
      });
      expect(screen.getByRole("heading", { level: 1, name: "Done" })).toBeInTheDocument();
      expect(screen.queryByText(/already used/)).not.toBeInTheDocument();
    } finally {
      clock.mockRestore();
      focusManager.setFocused(undefined);
    }
  });
});
