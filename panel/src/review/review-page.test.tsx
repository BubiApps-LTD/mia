// SPDX-License-Identifier: AGPL-3.0-only

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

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
  expires_at: "2026-12-21T09:15:00Z",
};

function panel(authenticated: boolean, posted: unknown[] = []) {
  return createApiClient({
    baseUrl: "http://panel.test",
    fetch: async (input: RequestInfo | URL) => {
      const request = input instanceof Request ? input : new Request(input);
      const path = new URL(request.url).pathname;
      let body: unknown;
      let status = 200;
      if (path === "/api/auth/status") {
        body = { setup_required: false, authenticated, totp_enabled: false, csrf_token: "t" };
      } else if (path === `/api/review/${LINK}` && !authenticated) {
        status = 401;
        body = { detail: "login required" };
      } else if (path === `/api/review/${LINK}` && request.method === "GET") {
        body = FORM;
      } else if (path === `/api/review/${LINK}` && request.method === "POST") {
        posted.push(await request.json());
        body = {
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
    expect(screen.getByText("PAUSED")).toBeInTheDocument();
    // P17 review r1: the ad-account connection and the parent campaign, as the Actions page shows them
    const target = screen.getByLabelText("Account and campaign");
    expect(target).toHaveTextContent("Shared Meta");
    expect(target).toHaveTextContent("campaign c1");
    expect(screen.queryByRole("button", { name: /approve all/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Approve and apply" }));
    expect(
      await screen.findByText("Enter your password or an authenticator code to approve."),
    ).toBeInTheDocument();
    expect(posted).toEqual([]);

    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret pass" } });
    fireEvent.click(screen.getByRole("button", { name: "Approve and apply" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Approved and applied" }),
    ).toBeInTheDocument();
    expect(posted).toEqual([{ decision: "approve", password: "secret pass", totp_code: null }]);
  });

  it("rejects with a reason code and a note, as the panel does (P24 review r1)", async () => {
    const posted: unknown[] = [];
    const router = createAppRouter({ initialPath: `/review/${LINK}` });
    render(<App router={router} client={panel(true, posted)} />);

    fireEvent.click(await screen.findByRole("button", { name: "Reject" }));
    expect(posted).toEqual([]); // the first click asks why
    fireEvent.change(screen.getByLabelText("Why reject it?"), {
      target: { value: "wrong_target" },
    });
    fireEvent.change(screen.getByLabelText("Note for your agent"), {
      target: { value: "Kampagne 東京 stays" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Confirm rejecting this change" }));
    await screen.findByRole("heading", { level: 1 });
    expect(posted).toEqual([
      { decision: "reject", reason_code: "wrong_target", reason: "Kampagne 東京 stays" },
    ]);
  });
});
