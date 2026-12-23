// SPDX-License-Identifier: AGPL-3.0-only

import { focusManager } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createApiClient } from "@/api/client";
import { App } from "@/app";
import { createAppRouter } from "@/router";

const LINK = "link-0123456789abcdef";

afterEach(() => {
  window.sessionStorage.clear(); // a used link is remembered per tab (P24.07)
});
const FORM = {
  connection_id: "conn-rc-a",
  display_name: "RevenueCat",
  source: "revenuecat",
  source_name: "RevenueCat",
  project_id: "prj-a",
  project_name: "Alpha",
  requester: "Claude Code",
  credential_set: false,
  expires_at: "2026-12-10T10:15:00Z",
  fields: [
    {
      name: "secret_key",
      title: "Secret API key (v2)",
      description: null,
      required: true,
      multiline: false,
      secret: true,
      options: null,
    },
  ],
};

function signedIn(authenticated: boolean, posted: unknown[] = [], form: unknown = FORM) {
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: async (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const path = new URL(request.url).pathname;
      let body: unknown;
      let status = 200;
      if (path === "/api/auth/status") {
        body = { setup_required: false, authenticated, totp_enabled: false, csrf_token: "t" };
      } else if (path === `/api/connect/${LINK}` && !authenticated) {
        status = 401;
        body = { detail: "login required" };
      } else if (path === `/api/connect/${LINK}` && request.method === "GET") {
        body = form;
      } else if (path === `/api/connect/${LINK}/oauth/start` && request.method === "POST") {
        posted.push(await request.json());
        body = { authorization_url: "https://accounts.google.com/o/oauth2/v2/auth?state=s" };
      } else if (path === `/api/connect/${LINK}` && request.method === "POST") {
        posted.push(await request.json());
        body = { outcome: "saved_and_tested", status: "active", reason: null, fix_url: null };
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

describe("single-use credential page (P16.11)", () => {
  it("asks a signed-out browser to sign in and never shows the form", async () => {
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(<App router={router} client={signedIn(false)} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in to enter the key" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Enter the key" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Secret API key/)).not.toBeInTheDocument();
  });

  it("saves the typed key once and shows only the outcome", async () => {
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(<App router={router} client={signedIn(true, posted)} />);

    const input = await screen.findByLabelText(/Secret API key/);
    expect(input).toHaveAttribute("type", "password");
    fireEvent.change(input, { target: { value: "sk_typed_in_the_browser" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Saved and tested" }),
    ).toBeInTheDocument();
    expect(posted).toEqual([{ values: { secret_key: "sk_typed_in_the_browser" } }]);
    expect(screen.queryByText("sk_typed_in_the_browser")).not.toBeInTheDocument();
  });

  it("takes a multi-line key in a text area and a fixed choice from a list (P16 review r1)", async () => {
    const pem =
      "-----BEGIN PRIVATE KEY-----\nMIGTAgEAMBMG\nByqGSM49AgEG\n-----END PRIVATE KEY-----";
    const form = {
      ...FORM,
      fields: [
        {
          name: "private_key",
          title: "Private key (.p8)",
          description: null,
          required: true,
          multiline: true,
          secret: true,
          options: null,
        },
        {
          name: "export_type",
          title: "Export type",
          description: null,
          required: true,
          multiline: false,
          secret: false,
          options: ["s3", "gcs"],
        },
      ],
    };
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(<App router={router} client={signedIn(true, posted, form)} />);

    const key = await screen.findByLabelText(/Private key/);
    expect(key.tagName).toBe("TEXTAREA");
    fireEvent.change(key, { target: { value: pem } });
    const choice = screen.getByLabelText(/Export type/);
    expect(choice.tagName).toBe("SELECT");
    expect(screen.getByRole("option", { name: "gcs" })).toBeInTheDocument();
    fireEvent.change(choice, { target: { value: "gcs" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Saved and tested" }),
    ).toBeInTheDocument();
    expect(posted).toEqual([{ values: { private_key: pem, export_type: "gcs" } }]);
  });

  it("starts the provider sign-in for an OAuth source and saves no key itself (P17.08)", async () => {
    const form = {
      ...FORM,
      source: "google_ads",
      source_name: "Google Ads",
      sign_in: true,
      fields: [
        {
          name: "client_id",
          title: "OAuth client ID",
          description: null,
          required: false,
          multiline: false,
          secret: false,
          options: null,
        },
      ],
    };
    const posted: unknown[] = [];
    const assign = vi.fn();
    vi.stubGlobal("location", { origin: "https://mia.example.test", assign });
    try {
      const router = createAppRouter({ initialPath: `/connect/${LINK}` });
      render(<App router={router} client={signedIn(true, posted, form)} />);

      expect(
        await screen.findByRole("heading", { level: 1, name: "Sign in with Google Ads" }),
      ).toBeInTheDocument();
      fireEvent.change(screen.getByLabelText(/OAuth client ID/), {
        target: { value: "1-abc.apps.googleusercontent.com" },
      });
      fireEvent.click(screen.getByRole("button", { name: "Continue to Google Ads" }));
      await waitFor(() => {
        expect(assign).toHaveBeenCalledWith("https://accounts.google.com/o/oauth2/v2/auth?state=s");
      });
      expect(posted).toEqual([
        {
          values: { client_id: "1-abc.apps.googleusercontent.com" },
          redirect_uri: "https://mia.example.test/oauth/callback",
        },
      ]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("asks for a write key and posts it to the same link (P17.10)", async () => {
    const form = {
      ...FORM,
      source: "meta_ads",
      source_name: "Meta Ads",
      write_key: true,
      fields: [
        {
          name: "access_token",
          title: "Access token",
          description: null,
          required: true,
          multiline: false,
          secret: true,
          options: null,
        },
      ],
    };
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(<App router={router} client={signedIn(true, posted, form)} />);

    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "Enable writes with a Meta Ads write key",
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(/the read key stays as it is/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Access token/), { target: { value: "EAAwrite" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Saved and tested" }),
    ).toBeInTheDocument();
    expect(posted).toEqual([{ values: { access_token: "EAAwrite" } }]);
  });
});

type Answer = { status: number; body: unknown };

/** A signed-in fake whose answers are given per route and method, in order (the last one repeats). */
function scripted(routes: Record<string, Answer[]>, seen: string[] = []) {
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const path = new URL(request.url).pathname;
      const key = `${request.method} ${path}`;
      seen.push(key);
      let answer: Answer;
      if (path === "/api/auth/status") {
        answer = {
          status: 200,
          body: {
            setup_required: false,
            authenticated: true,
            totp_enabled: false,
            csrf_token: "t",
          },
        };
      } else {
        const queue = routes[key];
        answer =
          queue === undefined
            ? { status: 404, body: { detail: "Not Found" } }
            : queue.length > 1
              ? (queue.shift() as Answer)
              : (queue[0] as Answer);
      }
      return Promise.resolve(
        new Response(JSON.stringify(answer.body), {
          status: answer.status,
          headers: { "Content-Type": "application/json" },
        }),
      );
    },
  });
}

const GONE = { status: 404, body: { detail: "this link is unknown, used or expired" } };

describe("credential page states at any width (P24.07)", () => {
  it("shows the lockup, the way back and who asked for which project", async () => {
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(
      <App
        router={router}
        client={scripted({ [`GET /api/connect/${LINK}`]: [{ status: 200, body: FORM }] })}
      />,
    );
    await screen.findByLabelText(/Secret API key/);
    expect(screen.getAllByRole("img", { name: "M.I.A" }).length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Back to the panel" })).toHaveAttribute("href", "/");
    expect(screen.getByText("Claude Code")).toBeInTheDocument();
    expect(screen.getByText(/Asked by/)).toHaveTextContent(
      "Asked by Claude Code for the project Alpha.",
    );
  });

  it("shows the expired state for a gone link, never the form", async () => {
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(<App router={router} client={scripted({ [`GET /api/connect/${LINK}`]: [GONE] })} />);
    expect(await screen.findByRole("heading", { level: 1, name: /expired/ })).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Enter the key" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Secret API key/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to the panel" })).toBeInTheDocument();
  });

  it("says already used when the link is opened again after a successful submit", async () => {
    const routes = {
      [`GET /api/connect/${LINK}`]: [{ status: 200, body: FORM }, GONE],
      [`POST /api/connect/${LINK}`]: [
        {
          status: 200,
          body: { outcome: "saved_and_tested", status: "active", reason: null, fix_url: null },
        },
        GONE,
      ],
    };
    const client = scripted(routes);
    const first = render(
      <App router={createAppRouter({ initialPath: `/connect/${LINK}` })} client={client} />,
    );
    fireEvent.change(await screen.findByLabelText(/Secret API key/), { target: { value: "sk_1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Saved and tested" }),
    ).toBeInTheDocument();
    first.unmount();

    render(<App router={createAppRouter({ initialPath: `/connect/${LINK}` })} client={client} />);
    expect(
      await screen.findByRole("heading", { level: 1, name: "This link was already used" }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText(/Secret API key/)).not.toBeInTheDocument();
  });

  it("says already used when a second submit finds the link used in between", async () => {
    const routes = {
      [`GET /api/connect/${LINK}`]: [
        { status: 200, body: { ...FORM, expires_at: "2999-01-01T00:00:00Z" } },
      ],
      [`POST /api/connect/${LINK}`]: [GONE],
    };
    render(
      <App
        router={createAppRouter({ initialPath: `/connect/${LINK}` })}
        client={scripted(routes)}
      />,
    );
    // the GET still answers (another tab used the link after this page loaded)
    fireEvent.change(await screen.findByLabelText(/Secret API key/), { target: { value: "sk_2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "This link was already used" }),
    ).toBeInTheDocument();
  });

  it("keeps the form open with the reason and retries while the link is valid (X-36)", async () => {
    const seen: string[] = [];
    const routes = {
      [`GET /api/connect/${LINK}`]: [
        { status: 200, body: { ...FORM, expires_at: "2999-01-01T00:00:00Z" } },
      ],
      [`POST /api/connect/${LINK}`]: [
        {
          status: 200,
          body: {
            outcome: "saved_test_failed",
            status: "auth_error",
            reason: "auth: the key was refused",
            fix_url: null,
          },
        },
      ],
      "PUT /api/connections/conn-rc-a/credential": [{ status: 200, body: {} }],
      "POST /api/connections/conn-rc-a/test": [
        { status: 200, body: { ok: true, status: "active", message: "Connected", error: null } },
      ],
    };
    render(
      <App
        router={createAppRouter({ initialPath: `/connect/${LINK}` })}
        client={scripted(routes, seen)}
      />,
    );
    fireEvent.change(await screen.findByLabelText(/Secret API key/), {
      target: { value: "sk_bad" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Saved, but the test failed" }),
    ).toBeInTheDocument();
    expect(screen.getByText("auth: the key was refused")).toBeInTheDocument();
    const again = screen.getByLabelText(/Secret API key/);
    expect(again).toHaveValue("");
    fireEvent.change(again, { target: { value: "sk_good" } });
    fireEvent.click(screen.getByRole("button", { name: "Save and test again" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Saved and tested" }),
    ).toBeInTheDocument();
    expect(seen).toContain("PUT /api/connections/conn-rc-a/credential");
    expect(seen).toContain("POST /api/connections/conn-rc-a/test");
  });

  it("offers no retry once the link has expired", async () => {
    const routes = {
      [`GET /api/connect/${LINK}`]: [
        { status: 200, body: { ...FORM, expires_at: "2000-01-01T00:00:00Z" } },
      ],
      [`POST /api/connect/${LINK}`]: [
        {
          status: 200,
          body: {
            outcome: "saved_test_failed",
            status: "auth_error",
            reason: "auth: refused",
            fix_url: null,
          },
        },
      ],
    };
    render(
      <App
        router={createAppRouter({ initialPath: `/connect/${LINK}` })}
        client={scripted(routes)}
      />,
    );
    fireEvent.change(await screen.findByLabelText(/Secret API key/), {
      target: { value: "sk_bad" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Saved, but the test failed" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save and test again" })).not.toBeInTheDocument();
    expect(screen.getByText(/Ask your agent for a new link/)).toBeInTheDocument();
  });

  it("asks a browser whose session ended to sign in again, on the same page", async () => {
    const routes: Record<string, Answer[]> = {
      [`GET /api/connect/${LINK}`]: [{ status: 401, body: { detail: "login required" } }],
    };
    let authenticated = true;
    const client = createApiClient({
      baseUrl: "http://panel.test",
      fetch: (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        const path = new URL(request.url).pathname;
        if (path === "/api/auth/status") {
          const body = {
            setup_required: false,
            authenticated,
            totp_enabled: false,
            csrf_token: "t",
          };
          authenticated = false;
          return Promise.resolve(
            new Response(JSON.stringify(body), {
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        const answer = routes[`${request.method} ${path}`]?.[0] ?? GONE;
        return Promise.resolve(
          new Response(JSON.stringify(answer.body), {
            status: answer.status,
            headers: { "Content-Type": "application/json" },
          }),
        );
      },
    });
    render(<App router={createAppRouter({ initialPath: `/connect/${LINK}` })} client={client} />);
    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in to enter the key" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/Your session ended/)).toBeInTheDocument();
  });

  it("wraps a long non-Latin source name instead of widening the page", async () => {
    const name = "Реклама 東京 Network";
    const routes = {
      [`GET /api/connect/${LINK}`]: [
        { status: 200, body: { ...FORM, source_name: name, display_name: `${name} ${name}` } },
      ],
    };
    render(
      <App
        router={createAppRouter({ initialPath: `/connect/${LINK}` })}
        client={scripted(routes)}
      />,
    );
    const heading = await screen.findByRole("heading", { level: 1, name: `Enter the ${name} key` });
    expect(heading.closest("[data-human-page]")).toHaveClass("break-words", "min-w-0");
    expect(screen.getByText(`${name} ${name}`)).toBeInTheDocument();
  });
});

describe("the connect outcome after the used link's 404 (KARAR r1)", () => {
  /** The POST uses the link; every GET of the form after it is the server's one 404. */
  function consumedAfterPost(outcome: unknown) {
    const state = { used: false, gets: 0 };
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
        } else if (path === `/api/connect/${LINK}` && request.method === "GET") {
          state.gets += 1;
          if (!state.used) {
            status = 200;
            body = { ...FORM, expires_at: "2999-12-10T10:15:00Z" };
          }
        } else if (path === `/api/connect/${LINK}` && request.method === "POST") {
          state.used = true;
          status = 200;
          body = outcome;
        }
        return Promise.resolve(
          new Response(JSON.stringify(body), {
            status,
            headers: { "Content-Type": "application/json" },
          }),
        );
      },
    });
    return { client, state };
  }

  async function returnToTabLater(state: { gets: number }) {
    const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 31_000);
    try {
      act(() => {
        focusManager.setFocused(false);
        focusManager.setFocused(true);
      });
      await waitFor(() => {
        expect(state.gets).toBe(2);
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 50));
      });
    } finally {
      clock.mockRestore();
      focusManager.setFocused(undefined);
    }
  }

  it("keeps 'Saved and tested' when the stale form is fetched again", async () => {
    const { client, state } = consumedAfterPost({
      outcome: "saved_and_tested",
      status: "active",
      reason: null,
      fix_url: null,
    });
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(<App router={router} client={client} />);
    fireEvent.change(await screen.findByLabelText(/Secret API key/), {
      target: { value: "sk_typed_in_the_browser" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));
    await screen.findByRole("heading", { level: 1, name: "Saved and tested" });
    await returnToTabLater(state);
    expect(screen.getByRole("heading", { level: 1, name: "Saved and tested" })).toBeInTheDocument();
    expect(screen.queryByText(/already used/)).not.toBeInTheDocument();
  });

  it("keeps the failed test and its retry when the stale form is fetched again", async () => {
    const { client, state } = consumedAfterPost({
      outcome: "saved_test_failed",
      status: "error",
      reason: "auth: the key was refused",
      fix_url: null,
    });
    const router = createAppRouter({ initialPath: `/connect/${LINK}` });
    render(<App router={router} client={client} />);
    fireEvent.change(await screen.findByLabelText(/Secret API key/), {
      target: { value: "sk_typed_in_the_browser" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save and test" }));
    await screen.findByRole("heading", { level: 1, name: "Saved, but the test failed" });
    await returnToTabLater(state);
    expect(
      screen.getByRole("heading", { level: 1, name: "Saved, but the test failed" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/auth: the key was refused/)).toBeInTheDocument();
    expect(screen.queryByText(/already used/)).not.toBeInTheDocument();
  });
});
