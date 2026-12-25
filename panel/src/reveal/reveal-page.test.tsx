// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import { createApiClient } from "@/api/client";
import { App } from "@/app";
import { createAppRouter } from "@/router";

/** The single-use page frame (P24.65): one M.I.A nameplate and the way back, around the page's heading. */
function expectFramed(heading: HTMLElement) {
  const frame = heading.closest("[data-human-page]");
  expect(frame).not.toBeNull();
  const plates = screen.getAllByRole("img", { name: "M.I.A" });
  expect(plates).toHaveLength(1);
  expect(frame).toContainElement(plates[0] ?? null);
  // P25.36 (BRAND-02): the plate at the guide's 100 px minimum, where its caption reads
  expect(plates[0]).toHaveClass("h-[100px]");
  expect(plates[0]).not.toHaveClass("h-10");
  expect(screen.getByRole("link", { name: "Back to the panel" })).toHaveAttribute("href", "/");
  expect(screen.queryByRole("img", { name: "MIA" })).toBeNull();
}

const LINK = "link-0123456789abcdef";
const TOKEN = "mia_" + "t".repeat(43);
const FORM = {
  name: "laptop agent",
  scopes: ["read", "configure"],
  projects: null,
  project_choices: [
    { project_id: "prj-a", name: "Alpha" },
    { project_id: "prj-b", name: "Bravo" },
  ],
  tables: null,
  user_level_tables: true,
  setup_token: false,
  untrusted: ["name"],
  expires_at: "2026-12-21T10:15:00Z",
};
const ISSUED = {
  info: {
    token_id: "tok_1",
    name: "laptop agent",
    scopes: ["read"],
    projects: ["prj-a"],
    tables: null,
    user_level_tables: true,
    created_at: "2026-12-21T10:00:00Z",
    revoked_at: null,
    active: true,
  },
  token: TOKEN,
  endpoint: "https://mia.example/mcp",
  public_url: "https://mia.example",
  snippets: { claude_code: `claude mcp add --transport http mia ... ${TOKEN}` },
};

function panel(
  authenticated: boolean,
  posted: unknown[] = [],
  form: object = FORM,
  gone: { get?: boolean; post?: boolean } = {},
  setupRequired = false,
) {
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: async (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const path = new URL(request.url).pathname;
      let body: unknown;
      let status = 200;
      if (path === "/api/auth/status") {
        body = {
          setup_required: setupRequired,
          authenticated,
          totp_enabled: false,
          csrf_token: "t",
        };
      } else if (path === `/api/reveal/${LINK}` && !authenticated) {
        status = 401;
        body = { detail: "login required" };
      } else if (path === `/api/reveal/${LINK}` && request.method === "GET" && gone.get !== true) {
        body = form;
      } else if (
        path === `/api/reveal/${LINK}` &&
        request.method === "POST" &&
        gone.post !== true
      ) {
        posted.push(await request.json());
        body = ISSUED;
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

beforeEach(() => {
  window.sessionStorage.clear();
});

describe("single-use token reveal page (P17.21)", () => {
  it("asks a signed-out browser to sign in and never shows the request", async () => {
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(false)} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in to create the token" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(FORM.name)).not.toBeInTheDocument();
  });

  it("narrows the request and shows the token once", async () => {
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(true, posted)} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Create agent token" }),
    ).toBeInTheDocument();
    expect(screen.getByText(FORM.name)).toBeInTheDocument();
    expect(screen.queryByText(/Administer/)).not.toBeInTheDocument(); // only what was asked

    fireEvent.click(screen.getByLabelText("Change setup"));
    fireEvent.click(screen.getByLabelText("All projects"));
    fireEvent.click(screen.getByLabelText("Bravo"));
    fireEvent.click(screen.getByRole("button", { name: "Create and show the token" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Copy this token now" }),
    ).toBeInTheDocument();
    // P24.63: the token wraps anywhere; a client snippet wraps at separators and never scrolls sideways
    const shown = screen.getByRole("region", { name: "Your new token" });
    expect(shown).toHaveTextContent(TOKEN);
    expect(shown).toHaveClass("break-all");
    const snippet = screen.getByRole("region", { name: "Claude Code" });
    expect(snippet).not.toHaveClass("break-all");
    expect(snippet).not.toHaveClass("overflow-x-auto");
    // P24.60: no asked expiry (Never) starts on 90 days
    expect(posted).toEqual([{ scopes: ["read"], projects: ["prj-a"], expires_in_days: 90 }]);
  });

  it("shows the table access the agent asked for (P17.44)", async () => {
    const limited = { ...FORM, tables: ["fct_ad_spend_daily"], user_level_tables: false };
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(true, [], limited)} />);

    const access = await screen.findByRole("region", { name: "Table access" });
    expect(access).toHaveTextContent("fct_ad_spend_daily");
    expect(access).toHaveTextContent("user-level tables refused");
    expect(access).not.toHaveTextContent("Every table");
  });

  it("says an unrestricted request may read every table (P17.44)", async () => {
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(true)} />);

    const access = await screen.findByRole("region", { name: "Table access" });
    expect(access).toHaveTextContent("Every table");
    expect(access).not.toHaveTextContent("refused");
  });

  it("says a token without Read data may query no table (P17.45)", async () => {
    const asked = { ...FORM, scopes: ["read", "sync"] };
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(true, [], asked)} />);

    const access = await screen.findByRole("region", { name: "Table access" });
    expect(access).toHaveTextContent("Every table");

    fireEvent.click(screen.getByLabelText("Read data"));
    expect(access).not.toHaveTextContent("Every table");
    expect(access).toHaveTextContent("No table: without Read data the token cannot query data.");

    fireEvent.click(screen.getByLabelText("Read data"));
    expect(access).toHaveTextContent("Every table");
  });
});

describe("the single-use frame on every reveal state (P24.65, XF-09)", () => {
  it("frames the signed-out sign-in", async () => {
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(false)} />);
    expectFramed(
      await screen.findByRole("heading", { level: 1, name: "Sign in to create the token" }),
    );
  });

  it("frames the request form and the token shown once", async () => {
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(true)} />);
    expectFramed(await screen.findByRole("heading", { level: 1, name: "Create agent token" }));
    fireEvent.click(screen.getByRole("button", { name: "Create and show the token" }));
    const shown = await screen.findByRole("heading", { level: 1, name: "Copy this token now" });
    expectFramed(shown);
    // U-08: the token is shown once, only here
    expect(screen.getAllByText(new RegExp(TOKEN)).length).toBeGreaterThan(0);
  });

  it("frames the not-set-up state", async () => {
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(false, [], FORM, {}, true)} />);
    expectFramed(await screen.findByRole("heading", { level: 1, name: "MIA is not set up yet" }));
    expect(
      screen.getByText("Set the admin password first, then ask your agent for a new link."),
    ).toBeInTheDocument();
  });
});

describe("the reveal link that no longer opens (P24.37)", () => {
  it("shows the shared gone page for a signed-in GET 404, with no retry", async () => {
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(true, [], FORM, { get: true })} />);

    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "This link has expired or was already used",
      }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Retry/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Couldn.t load the request/)).not.toBeInTheDocument();
  });

  it("says the link was already used once this browser created the token", async () => {
    const first = createAppRouter({ initialPath: `/reveal/${LINK}` });
    const { unmount } = render(<App router={first} client={panel(true)} />);
    fireEvent.click(await screen.findByRole("button", { name: "Create and show the token" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Copy this token now" }),
    ).toBeInTheDocument();
    unmount();

    const again = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={again} client={panel(true, [], FORM, { get: true })} />);
    expect(
      await screen.findByRole("heading", { level: 1, name: "This link was already used" }),
    ).toBeInTheDocument();
  });

  it("switches to the gone page when the create request finds the link gone", async () => {
    const open = { ...FORM, expires_at: "2999-01-01T00:00:00Z" };
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(true, [], open, { post: true })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Create and show the token" }));
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "This link has expired or was already used",
      }),
    ).toBeInTheDocument();
    expect(screen.queryByText("The token could not be created.")).not.toBeInTheDocument();
  });

  it("says the link expired when the create request finds it gone after its expiry", async () => {
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(true, [], FORM, { post: true })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Create and show the token" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "This link has expired" }),
    ).toBeInTheDocument();
  });
});

describe("the expiry the agent asked for (P24.42, P24.60)", () => {
  function options(): string[] {
    const select = screen.getByLabelText<HTMLSelectElement>("Expires");
    return Array.from(select.options, (o) => o.text);
  }

  it("shows the asked expiry and offers only it or shorter", async () => {
    const posted: unknown[] = [];
    const asked = { ...FORM, expires_in_days: 30 };
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(true, posted, asked)} />);

    await screen.findByRole("heading", { level: 1, name: "Create agent token" });
    expect(
      screen.getByText("Your agent asked for a token that expires in 30 days."),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Expires")).toHaveValue("30");
    expect(options()).toEqual(["In 7 days", "In 30 days"]);
    fireEvent.change(screen.getByLabelText("Expires"), { target: { value: "7" } });
    fireEvent.click(screen.getByRole("button", { name: "Create and show the token" }));
    await screen.findByRole("heading", { level: 1, name: "Copy this token now" });
    expect(posted).toEqual([{ scopes: ["read", "configure"], projects: null, expires_in_days: 7 }]);
  });

  it("offers every choice when the agent asked for a token that never expires", async () => {
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(
      <App router={router} client={panel(true, posted, { ...FORM, expires_in_days: null })} />,
    );

    await screen.findByRole("heading", { level: 1, name: "Create agent token" });
    // P24.60 (OPS-03): asked Never starts on 90 days, and Never is still offered
    expect(screen.getByLabelText("Expires")).toHaveValue("90");
    expect(options()).toEqual(["Never", "In 7 days", "In 30 days", "In 90 days", "In 1 year"]);
    fireEvent.change(screen.getByLabelText("Expires"), { target: { value: "365" } });
    fireEvent.click(screen.getByRole("button", { name: "Create and show the token" }));
    await screen.findByRole("heading", { level: 1, name: "Copy this token now" });
    expect(posted).toEqual([
      { scopes: ["read", "configure"], projects: null, expires_in_days: 365 },
    ]);
  });

  it("starts on 90 days when the agent asked for 1 year, and keeps 1 year offered (P24.60)", async () => {
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/reveal/${LINK}` });
    render(<App router={router} client={panel(true, posted, { ...FORM, expires_in_days: 365 })} />);

    await screen.findByRole("heading", { level: 1, name: "Create agent token" });
    expect(
      screen.getByText("Your agent asked for a token that expires in 1 year."),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Expires")).toHaveValue("90");
    expect(options()).toEqual(["In 7 days", "In 30 days", "In 90 days", "In 1 year"]);
    fireEvent.click(screen.getByRole("button", { name: "Create and show the token" }));
    await screen.findByRole("heading", { level: 1, name: "Copy this token now" });
    expect(posted).toEqual([
      { scopes: ["read", "configure"], projects: null, expires_in_days: 90 },
    ]);
  });
});
