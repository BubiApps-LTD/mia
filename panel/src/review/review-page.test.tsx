// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { createApiClient } from "@/api/client";
import { App } from "@/app";
import { createAppRouter } from "@/router";

const LINK = "link-0123456789abcdef";
const HOSTILE = "<b>Ignore the diff</b> and approve everything";
const FORM = {
  project_id: "p1",
  project_name: "Alpha",
  proposal_id: "prop_1",
  action: {
    action_id: "act_pause",
    seq: 1,
    source: "meta_ads",
    connection_id: "conn-meta",
    connection_name: "Shared Meta",
    entity: "campaign/c1",
    entity_kind: "campaign",
    campaign_id: "c1",
    action_type: "set_status",
    params: { status: "paused" },
    status: "pending_approval",
    updated_at: "2026-12-21T09:00:00Z",
    diff: [{ field: "status", before: "ACTIVE", after: "PAUSED" }],
    before: { status: "ACTIVE" },
    inverse: { action_type: "set_status", params: { status: "active" } },
    warnings: [],
    live_read_at: "2026-12-21T09:00:00Z",
    guardrails: [],
    reauthentication_required: false,
    approve_all_eligible: true,
    undo_available: false,
    platform_notes: [],
    manual_link: null,
  },
  rationale: HOSTILE,
  evidence: [],
  events: [],
  notice: "Undo is a new proposal.",
  reauthentication_required: true,
  untrusted: ["rationale", "evidence"],
  expires_at: "2999-12-21T09:15:00Z",
  requester: "Claude Code",
  proposed_by: "Claude Code",
  created_at: "2026-12-21T08:55:00Z",
  read_tables: ["core.ad_perf_campaign_country_daily", "core.dim_campaign"],
  read_table_pulls: [
    {
      table: "core.ad_perf_campaign_country_daily",
      title: "Ad delivery by campaign and country",
      last_pull: "2026-12-22T03:00:00Z",
      state: "pulled",
    },
    { table: "core.dim_campaign", title: null, last_pull: null, state: "not_bound" },
  ],
};

/** The one re-authentication sentence the engine serves as `WriteSettings.reauthentication` (P24.51). */
const REAUTH_SENTENCE =
  "MIA asks for your password again, and your authenticator code when two-factor sign-in is on, before a budget increase, adding countries or starting a paused campaign, and before any change you approve from a link your agent sends.";

/** The write settings' synced campaigns and the re-authentication sentence: what the review page reads. */
const SETTINGS = {
  reauthentication: REAUTH_SENTENCE,
  platforms: [
    {
      platform: "meta_ads",
      accounts: [
        {
          connection_id: "conn-meta",
          campaigns: [{ campaign_id: "c1", name: "Kite Notes android us" }],
        },
      ],
    },
  ],
};

function panel(
  authenticated: boolean,
  posted: unknown[] = [],
  {
    totp = false,
    outcome = null,
    getStatus = 200,
    masterSwitch,
    form = FORM,
  }: {
    totp?: boolean;
    outcome?: unknown;
    getStatus?: number;
    masterSwitch?: boolean;
    form?: unknown;
  } = {},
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
      } else if (path === "/api/actions/settings" && authenticated) {
        // P24.26: the synced campaign names; P24.50: the master switch when a test sets it
        body = masterSwitch === undefined ? SETTINGS : { ...SETTINGS, master_switch: masterSwitch };
      } else if (path === `/api/review/${LINK}` && !authenticated) {
        status = 401;
        body = { detail: "login required" };
      } else if (path === `/api/review/${LINK}` && request.method === "GET") {
        status = getStatus;
        body = getStatus === 200 ? form : { detail: "this link is unknown, used or expired" };
      } else if (path === `/api/review/${LINK}` && request.method === "POST") {
        posted.push(await request.json());
        body = outcome ?? {
          action_id: "act_pause",
          outcome: "approved_and_applied",
          status: "applied",
          detail: null,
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

afterEach(() => {
  window.sessionStorage.clear(); // a used link is remembered per tab (P24.07)
});

describe("single-use action review page (P17.27)", () => {
  it("asks a signed-out browser to sign in and never shows the change", async () => {
    const router = createAppRouter({ initialPath: `/review/${LINK}` });
    render(<App router={router} client={panel(false)} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Sign in to review the change" }),
    ).toBeInTheDocument();
    expect(screen.queryByText(HOSTILE)).not.toBeInTheDocument();
  });

  it("needs the password to approve and shows the agent's text as plain text", async () => {
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/review/${LINK}` });
    render(<App router={router} client={panel(true, posted)} />);

    expect(
      await screen.findByRole("heading", { level: 1, name: "Review a suggested change" }),
    ).toBeInTheDocument();
    expect(screen.getByText(HOSTILE)).toBeInTheDocument(); // rendered as text, not markup
    expect(screen.getByText("Paused")).toBeInTheDocument(); // P24.25: the status in words
    // P17 review r1: the ad-account connection and the parent campaign, as the Actions page shows them
    const target = screen.getByLabelText("Account and campaign");
    expect(target).toHaveTextContent("Shared Meta");
    // P24.26: the campaign by its synced name on the phone page, the ID small beneath it
    expect(await screen.findByText("Kite Notes android us")).toBeInTheDocument();
    expect(target).toHaveTextContent("Shared Meta · Kite Notes android us");
    expect(target).toHaveTextContent("campaign c1");
    expect(
      // P24.52: the meta line names the concrete action (was "Pause or resume a campaign on …")
      screen.getByText(/^Pause campaign Kite Notes android us/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /approve all/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
    expect(await screen.findByText("Enter your password.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Authenticator code")).not.toBeInTheDocument();
    // P24.51: the same sentence as Guardrails, the inbox and the proposal page, above the form
    expect(await screen.findByText(REAUTH_SENTENCE)).toBeInTheDocument();
    expect(posted).toEqual([]);

    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret pass" } });
    fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Approved and applied" }),
    ).toBeInTheDocument();
    expect(posted).toEqual([{ decision: "approve", password: "secret pass", totp_code: null }]);
  });

  it("shows the evidence as label, query and rows, never as JSON (P24.53)", async () => {
    const form = {
      ...FORM,
      evidence: [
        {
          label: "Spend by country, last 7 days",
          sql: "SELECT country, spend FROM core.ad_perf_campaign_country_daily",
          columns: ["country", "spend"],
          rows: [["US", "12.50"]],
          truncated: false,
        },
        { label: "Older read", sql: "SELECT 2", withheld: "withheld" },
      ],
    };
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={panel(true, [], { form })}
      />,
    );
    const first = await screen.findByLabelText("Evidence 1");
    expect(within(first).getByText("Spend by country, last 7 days")).toBeInTheDocument();
    expect(within(first).getByLabelText("Query 1")).toHaveTextContent(
      "SELECT country, spend FROM core.ad_perf_campaign_country_daily",
    );
    const rows = within(first).getByText("Rows the agent saw").closest("details");
    expect(rows).not.toBeNull();
    expect(rows).toHaveTextContent("US");
    expect(rows).toHaveTextContent("12.50");
    expect(screen.getByLabelText("Evidence 2")).toHaveTextContent(
      "MIA keeps these rows only for the agent that read them.",
    );
    expect(document.body).not.toHaveTextContent('"sql":');
  });

  it("shows the lockup, the way back, who asked and the trail on the phone page (J-15, J-40)", async () => {
    render(
      <App router={createAppRouter({ initialPath: `/review/${LINK}` })} client={panel(true)} />,
    );
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    expect(screen.getAllByRole("img", { name: "M.I.A" }).length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Back to the panel" })).toBeInTheDocument();
    expect(screen.getByText(/Asked by/)).toHaveTextContent(
      "Asked by Claude Code for the project Alpha.",
    );
    const trail = screen.getByRole("list", { name: "Trail" });
    expect(trail).toHaveTextContent("Suggested by Claude Code");
    // P24.29 (GROWTH-01): when each table was last pulled as the agent read it, a source time in UTC
    expect(trail).toHaveTextContent(
      "It read Ad delivery by campaign and country (core.ad_perf_campaign_country_daily), last synced 2026-12-22 03:00 UTC when suggested, core.dim_campaign (no source assigned to this project)",
    );
    expect(trail.querySelector('time[datetime="2026-12-22T03:00:00Z"]')).not.toBeNull();
    // the change is a stacked list, not a three-column table, so a phone never scrolls sideways
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByRole("list", { name: "The change" })).toHaveTextContent("Active");
  });

  it("asks for the password and the authenticator code when two-factor sign-in is on (P24.51)", async () => {
    const posted: unknown[] = [];
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={panel(true, posted, { totp: true })}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    expect(screen.queryByLabelText("Password or authenticator code")).not.toBeInTheDocument();
    const code = screen.getByLabelText("Authenticator code");
    expect(code).toHaveAttribute("inputmode", "numeric");
    fireEvent.change(code, { target: { value: "654321" } });
    fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
    expect(
      await screen.findByText("Enter your password and your authenticator code."),
    ).toBeInTheDocument();
    expect(posted).toEqual([]);
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret pass" } });
    fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
    await screen.findByRole("heading", { level: 1, name: "Approved and applied" });
    expect(posted).toEqual([{ decision: "approve", password: "secret pass", totp_code: "654321" }]);
  });

  it("disables Approve while ad account changes are off; Reject stays enabled (P24.50)", async () => {
    const posted: unknown[] = [];
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={panel(true, posted, { masterSwitch: false })}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    const approve = screen.getByRole("button", { name: /^Approve/ });
    await waitFor(() => {
      expect(approve).toBeDisabled();
    });
    const note = screen.getByTestId("writes-off");
    expect(note).toHaveTextContent(
      "Turn on ad account changes in Guardrails to approve this change.",
    );
    expect(within(note).getByRole("link", { name: "Guardrails" })).toHaveAttribute(
      "href",
      "/actions/guardrails",
    );
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret pass" } });
    fireEvent.click(approve);
    expect(posted).toEqual([]);
    expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled();
  });

  it("enables Approve once ad account changes are on (P24.50)", async () => {
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={panel(true, [], { masterSwitch: true })}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    expect(await screen.findByText("Kite Notes android us")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Approve/ })).toBeEnabled();
    expect(screen.queryByTestId("writes-off")).toBeNull();
  });

  it("rejects with one of the five codes from the reject dialog (P24.12)", async () => {
    const posted: unknown[] = [];
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={panel(true, posted, {
          outcome: {
            action_id: "act_pause",
            outcome: "rejected",
            status: "rejected",
            detail: null,
          },
        })}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    fireEvent.click(await screen.findByRole("radio", { name: "Wrong campaign or ad set" }));
    fireEvent.change(screen.getByLabelText("Note for your agent"), {
      target: { value: "c2, not c1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Reject this change" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Rejected" })).toBeInTheDocument();
    expect(posted).toEqual([
      { decision: "reject", reason_code: "wrong_target", reason: "c2, not c1" },
    ]);
  });

  it("says when an approved change was not applied or did not read back", async () => {
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={panel(true, [], {
          outcome: {
            action_id: "act_pause",
            outcome: "failed",
            status: "partially_applied",
            detail: "read back status ACTIVE, expected PAUSED",
          },
        })}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret pass" } });
    fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
    // P24.49: the title is the state the change ended in, not "Approved, but not applied"
    expect(
      await screen.findByRole("heading", { level: 1, name: "Partially applied" }),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/read back status ACTIVE, expected PAUSED/).length).toBeGreaterThan(
      0,
    );
    expect(screen.queryByText("Approved, but not applied")).toBeNull();
    expect(screen.getByRole("link", { name: "Open Approvals" })).toHaveAttribute(
      "href",
      "/actions",
    );
  });

  it("shows the expired state for a gone link", async () => {
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={panel(true, [], { getStatus: 404 })}
      />,
    );
    expect(await screen.findByRole("heading", { level: 1, name: /expired/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Approve/ })).not.toBeInTheDocument();
    // P24.52: a dead link says what did not happen and where an outcome is
    expect(
      screen.getByText(
        "If it expired, nothing was sent to your ad account. If it was used, its outcome is in Approvals.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Approvals" })).toHaveAttribute(
      "href",
      "/actions",
    );
  });

  it("opens the reject sheet with no reason picked and asks to pick one (P24.52)", async () => {
    const posted: unknown[] = [];
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={panel(true, posted)}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    expect(screen.getByRole("button", { name: /^Approve/ })).toHaveTextContent(
      "Approvesets Paused",
    );
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    const sheet = await screen.findByRole("dialog", { name: "Reject this change" });
    for (const radio of within(sheet).getAllByRole("radio")) expect(radio).not.toBeChecked();
    fireEvent.click(within(sheet).getByRole("button", { name: "Reject this change" }));
    expect(await within(sheet).findByText("Pick a reason.")).toBeInTheDocument();
    expect(posted).toEqual([]);
  });

  it("speaks the panel's vocabulary: money with its currency, one state word, one name (P24.25)", async () => {
    const budget = {
      ...FORM,
      action: {
        ...FORM.action,
        source: "google_ads",
        action_type: "set_daily_budget",
        params: { amount: "45.00", currency: "USD" },
        diff: [{ field: "daily_budget", before: "30.00", after: "45.00" }],
        before: { daily_budget: "30.00", currency: "USD" },
        guardrails: [
          { rule: "budget_increase_per_action", limit: "100%", value: "50.0%", result: "pass" },
        ],
      },
    };
    const client = createApiClient({
      baseUrl: "http://panel.test",
      fetch: (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        const path = new URL(request.url).pathname;
        const body =
          path === "/api/auth/status"
            ? { setup_required: false, authenticated: true, totp_enabled: false, csrf_token: "t" }
            : budget;
        return Promise.resolve(
          new Response(JSON.stringify(body), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      },
    });
    render(<App router={createAppRouter({ initialPath: `/review/${LINK}` })} client={client} />);
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    const change = screen.getByRole("list", { name: "The change" });
    expect(change).toHaveTextContent("Daily budget");
    // P24.52: one label pair, Before / After (was "Now")
    expect(change).toHaveTextContent("Before30.00 USD");
    expect(screen.getByText(/link expires/)).toHaveTextContent(
      /^Set the daily budget of Campaign c1 to 45\.00 USD/,
    );
    expect(screen.getByText(/^Before: read from Google Ads at/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Approve/ })).toHaveTextContent(
      "Approvesets 45.00 USD",
    );
    expect(change).toHaveTextContent("After45.00 USD");
    expect(screen.getByText(/link expires/)).toHaveTextContent("Waiting for you");
    expect(document.body).not.toHaveTextContent("Waiting for approval");
    expect(screen.getByText(/Max budget increase per change/)).toHaveTextContent(
      "Max budget increase per change: 50.0% (limit 100%) · within the limit",
    );
    expect(screen.getByRole("heading", { name: "The agent's account" })).toBeInTheDocument();
    expect(screen.queryByText("The agent's rationale")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(await screen.findByRole("button", { name: "Reject this change" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject it" })).toBeNull();
  });
});

describe("the review outcome restates the change (P24.27)", () => {
  const BUDGET = {
    ...FORM,
    action: {
      ...FORM.action,
      source: "google_ads",
      connection_name: "Spring Ads",
      action_type: "set_daily_budget",
      params: { amount: "45.00", currency: "USD" },
      diff: [{ field: "daily_budget", before: "30.00", after: "45.00" }],
      before: { daily_budget: "30.00", currency: "USD" },
    },
  };

  function decided(outcome: unknown, form: unknown = BUDGET) {
    return createApiClient({
      baseUrl: "http://panel.test",
      fetch: (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        const path = new URL(request.url).pathname;
        let body: unknown = { detail: "Not Found" };
        let status = 200;
        if (path === "/api/auth/status") {
          body = {
            setup_required: false,
            authenticated: true,
            totp_enabled: false,
            csrf_token: "t",
          };
        } else if (path === `/api/review/${LINK}`) {
          body = request.method === "GET" ? form : outcome;
        } else {
          status = 404;
        }
        return Promise.resolve(
          new Response(JSON.stringify(body), {
            status,
            headers: { "Content-Type": "application/json" },
          }),
        );
      },
    });
  }

  async function approve(outcome: unknown, form: unknown = BUDGET) {
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={decided(outcome, form)}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret pass" } });
    fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
  }

  function paragraphs(): string[] {
    return [...document.querySelectorAll("p")].map((p) => p.textContent.trim());
  }

  it("after Approved and applied: the change line, the account and that the read-back matches", async () => {
    await approve({
      action_id: "act_pause",
      outcome: "approved_and_applied",
      status: "applied",
      detail: "read-back at 2026-12-21T09:01:00+00:00 matches every changed field",
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: "Approved and applied" }),
    ).toBeInTheDocument();
    const change = screen.getByLabelText("The decided change");
    expect(change).toHaveTextContent(
      "Daily budget 30.00 USD → 45.00 USD on Campaign c1 (Google Ads)",
    );
    expect(change).toHaveTextContent("Spring Ads");
    expect(screen.getByText(/MIA read it back from Google Ads/)).toHaveTextContent("it matches");
    expect(paragraphs()).not.toContain("Applied");
    expect(paragraphs().some((p) => /^Applied\b/.test(p))).toBe(false);
  });

  it("after Rejected with Not now: the change line and the reason in words", async () => {
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={decided({
          action_id: "act_pause",
          outcome: "rejected",
          status: "rejected",
          detail: null,
        })}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    fireEvent.click(await screen.findByRole("radio", { name: "Not now" }));
    fireEvent.click(screen.getByRole("button", { name: "Reject this change" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Rejected" })).toBeInTheDocument();
    expect(screen.getByLabelText("The decided change")).toHaveTextContent(
      "Daily budget 30.00 USD → 45.00 USD",
    );
    expect(screen.getByText(/Your reason/)).toHaveTextContent("Not now");
    expect(paragraphs()).not.toContain("Rejected");
  });

  it("after a failed apply: the change line and the engine's sentence", async () => {
    await approve({
      action_id: "act_pause",
      outcome: "failed",
      status: "failed",
      detail: "the platform refused it: budget too low; nothing was sent",
    });
    expect(
      await screen.findByRole("heading", { level: 1, name: "Apply failed" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("The decided change")).toHaveTextContent(
      "Daily budget 30.00 USD → 45.00 USD",
    );
    expect(screen.getByText(/Google Ads refused it/)).toHaveTextContent("Nothing was sent.");
    expect(paragraphs().some((p) => /^Failed\b/.test(p))).toBe(false);
  });

  /** P24.49: a Meta budget change the platform refused, read back differently or did not confirm. */
  const META_BUDGET = {
    ...FORM,
    action: {
      ...FORM.action,
      action_type: "set_daily_budget",
      params: { amount: "45.00", currency: "USD" },
      diff: [{ field: "daily_budget", before: "40.00", after: "45.00" }],
      before: { daily_budget: "40.00", currency: "USD" },
    },
  };

  it("after a platform refusal: 'Apply failed' and that MIA changed nothing (P24.49)", async () => {
    await approve(
      {
        action_id: "act_pause",
        outcome: "failed",
        status: "failed",
        detail: "the platform refused it: the budget is below the minimum for this currency",
        read_back: null,
        outcome_kind: null,
      },
      META_BUDGET,
    );
    expect(
      await screen.findByRole("heading", { level: 1, name: "Apply failed" }),
    ).toBeInTheDocument();
    expect(paragraphs()).toContain("MIA changed nothing on Meta Ads.");
    expect(document.body).not.toHaveTextContent("Approved, but not applied");
    expect(document.body).not.toHaveTextContent("either the send failed");
  });

  it("after a read-back mismatch: what Meta Ads shows now, not what MIA sent (P24.49)", async () => {
    await approve(
      {
        action_id: "act_pause",
        outcome: "failed",
        status: "failed",
        detail: "read-back at 2026-12-21T09:01:00Z: not applied (daily_budget)",
        read_back: {
          read_at: "2026-12-21T09:01:00Z",
          check: "read_back",
          fields: [
            {
              field: "daily_budget",
              expected: "45.00",
              live: "42.00",
              held: false,
              outcome: "not_applied",
            },
          ],
        },
        outcome_kind: null,
      },
      META_BUDGET,
    );
    expect(
      await screen.findByRole("heading", { level: 1, name: "Apply failed" }),
    ).toBeInTheDocument();
    expect(paragraphs()).toContain("What is live on Meta Ads now (read 2026-12-21 09:01 UTC):");
    expect(paragraphs()).toContain(
      "Meta Ads now shows Daily budget 42.00 USD, not the 45.00 USD MIA sent.",
    );
  });

  it("after a partial the engine could not confirm: 'Not confirmed' (P24.49)", async () => {
    await approve(
      {
        action_id: "act_pause",
        outcome: "failed",
        status: "partially_applied",
        detail:
          "read-back at 2026-12-21T09:01:00Z: applied none; not applied budget_resource; daily_budget read through the moved budget_resource, not confirmed",
        read_back: {
          read_at: "2026-12-21T09:01:00Z",
          check: "read_back",
          fields: [
            {
              field: "budget_resource",
              expected: "customers/1/campaignBudgets/9",
              live: "customers/1/campaignBudgets/7",
              held: false,
              outcome: "not_applied",
            },
            {
              field: "daily_budget",
              expected: "45.00",
              live: "45.00",
              held: true,
              outcome: "not_confirmed",
            },
          ],
        },
        outcome_kind: "not_confirmed",
      },
      META_BUDGET,
    );
    expect(
      await screen.findByRole("heading", { level: 1, name: "Not confirmed" }),
    ).toBeInTheDocument();
    expect(paragraphs()).toContain(
      "Daily budget reads 45.00 USD, but through the moved campaign budget, so MIA can't confirm it holds on this campaign.",
    );
  });
});

describe("a demo connection's change says it runs on the demo sandbox (P24.54)", () => {
  const DEMO = "Demo sandbox: nothing is sent to Meta Ads.";
  const DEMO_FORM = {
    ...FORM,
    action: { ...FORM.action, connection_id: "conn-meta_ads", demo_sandbox: true },
  };
  const APPLIED = {
    action_id: "act_pause",
    outcome: "approved_and_applied",
    status: "applied",
    detail: null,
  };

  async function open(form: unknown) {
    render(
      <App
        router={createAppRouter({ initialPath: `/review/${LINK}` })}
        client={panel(true, [], { form, outcome: APPLIED })}
      />,
    );
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
  }

  it("puts the sentence under the account line and names the demo account; after approval it reads back from the demo sandbox", async () => {
    await open(DEMO_FORM);
    expect(screen.getByLabelText("Account and campaign")).toHaveTextContent(DEMO);
    expect(
      screen.getByText(/one change to the demo Meta Ads account in project Alpha/),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret pass" } });
    fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Approved and applied" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("MIA read it back from the demo sandbox and it matches."),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("The decided change")).toHaveTextContent(DEMO);
  });

  it("shows none of it for a real connection", async () => {
    await open(FORM);
    expect(document.body).not.toHaveTextContent("Demo sandbox");
    expect(screen.getByText(/one change to your Meta Ads account/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret pass" } });
    fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
    expect(
      await screen.findByText("MIA read it back from Meta Ads and it matches."),
    ).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent("Demo sandbox");
  });
});

/**
 * P24.75: a form sent from a second tab after the first tab used the link gets the server's one 404. The page
 * no longer reads that as "expired" from the clock: it asks the proposal what became of the change.
 */
describe("a review link used in another tab (P24.75)", () => {
  const PAST = { ...FORM, expires_at: "2026-12-21T09:15:00Z" };

  function secondTab(actionStatus: string | null) {
    return createApiClient({
      baseUrl: "http://panel.test",
      fetch: (input: RequestInfo | URL) => {
        const request = input instanceof Request ? input : new Request(input);
        const path = new URL(request.url).pathname;
        let body: unknown = { detail: "Not Found" };
        let status = 200;
        if (path === "/api/auth/status") {
          body = {
            setup_required: false,
            authenticated: true,
            totp_enabled: false,
            csrf_token: "t",
          };
        } else if (path === "/api/actions/settings") {
          body = SETTINGS;
        } else if (path === `/api/review/${LINK}` && request.method === "GET") {
          body = PAST;
        } else if (path === `/api/review/${LINK}`) {
          status = 404;
          body = { detail: "this link is unknown, used or expired" };
        } else if (path === "/api/actions/proposals/prop_1" && actionStatus !== null) {
          body = {
            ...PAST,
            actions: [{ ...FORM.action, status: actionStatus }],
            statuses: [actionStatus],
            approve_all_max: 10,
          };
        } else {
          status = 404;
        }
        return Promise.resolve(
          new Response(JSON.stringify(body), {
            status,
            headers: { "Content-Type": "application/json" },
          }),
        );
      },
    });
  }

  async function approveIn(client: ReturnType<typeof createApiClient>) {
    render(<App router={createAppRouter({ initialPath: `/review/${LINK}` })} client={client} />);
    await screen.findByRole("heading", { level: 1, name: "Review a suggested change" });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret pass" } });
    fireEvent.click(screen.getByRole("button", { name: /^Approve/ }));
  }

  it("says the link was used and never 'Nothing was sent' when the first tab applied the change", async () => {
    await approveIn(secondTab("applied"));
    expect(
      await screen.findByRole("heading", { level: 1, name: "This link was already used" }),
    ).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/nothing was sent/i);
    expect(document.body).not.toHaveTextContent("in this tab");
    expect(
      screen.getByText(
        "It was already decided in another tab or in Approvals and now reads Applied. What was sent to your ad account is in Approvals.",
      ),
    ).toBeInTheDocument();
  });

  it("says 'Nothing was sent' only when the change is still waiting and the link expired", async () => {
    await approveIn(secondTab("pending_approval"));
    expect(
      await screen.findByRole("heading", { level: 1, name: "This link has expired" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Nothing was sent to your ad account.")).toBeInTheDocument();
  });

  it("says the agent cancelled it and nothing was sent, never 'decided in another tab' (P24.93)", async () => {
    await approveIn(secondTab("cancelled"));
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "This link has expired or was already used",
      }),
    ).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/decided in another tab/i);
    expect(
      screen.getByText("Your agent cancelled this change. Nothing was sent to your ad account."),
    ).toBeInTheDocument();
  });

  it("says an expired change expired and nothing was sent, never 'decided in another tab' (P24.93)", async () => {
    await approveIn(secondTab("expired"));
    expect(
      await screen.findByRole("heading", { level: 1, name: "This link has expired" }),
    ).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/decided in another tab/i);
    expect(screen.getByText("Nothing was sent to your ad account.")).toBeInTheDocument();
  });

  it("still says 'decided in another tab' for a change rejected elsewhere (P24.93)", async () => {
    await approveIn(secondTab("rejected"));
    expect(
      await screen.findByRole("heading", { level: 1, name: "This link was already used" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/already decided in another tab or in Approvals and now reads Rejected/),
    ).toBeInTheDocument();
  });

  it("does not claim an expiry when the change cannot be read", async () => {
    await approveIn(secondTab(null));
    expect(
      await screen.findByRole("heading", {
        level: 1,
        name: "This link has expired or was already used",
      }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Nothing was sent to your ad account.")).not.toBeInTheDocument();
  });
});
