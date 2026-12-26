// SPDX-License-Identifier: AGPL-3.0-only

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  CAPTURE_OPEN_STATUSES,
  DECISION_ITEM,
  INBOX_SELECTORS,
  inboxStatePath,
} from "../../e2e/capture-inbox";
import {
  CAMPAIGN_NAMES,
  captureAccount,
  INBOX_STATES,
  inboxFixture,
} from "../../e2e/inbox-fixture";
import { App } from "@/app";
import { OPEN_STATUSES } from "@/actions/inbox";
import { createApiClient, getCsrfToken, setCsrfToken } from "@/api/client";
import { createAppRouter } from "@/router";

// P25.40: `pnpm capture` stopped after shot 57: the walk waited for a "Review and approve" link that
// P24.50 and P24.52 made a button (disabled while ad account changes are off), and its deep links to
// `?view=history&item=<id>` for the pending and unknown items silently showed another item. This test
// renders the real panel with the walk's own fixture (e2e/inbox-fixture.ts) and resolves the walk's
// Approvals selectors and deep links (e2e/capture-inbox.ts), so a renamed control fails K1.

const PANEL = join(import.meta.dirname, "..", "..");
const PROJECT = { project_id: "p-capture", name: "Snap Notes" };

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** The walk's routed answers (capture.spec.ts `captureInboxStates`) on a fresh instance: changes off. */
function captureServer() {
  const fixture = inboxFixture(PROJECT.project_id, PROJECT.name);
  const settings = {
    master_switch: false,
    platforms: [
      {
        platform: "google_ads",
        constraints: [],
        actions: [],
        accounts: [captureAccount()],
        connectable: false,
        demo: false,
      },
    ],
    limits: [],
    ceilings: [],
    events: [],
    switch_history: [],
    reauthentication: "MIA asks for your password again before a budget increase.",
    notice: "Undo does not bring back money already spent or the learning state.",
  };
  const answer = (request: Request): Response => {
    const path = new URL(request.url).pathname;
    if (path === "/api/auth/status") {
      return json({
        setup_required: false,
        authenticated: true,
        totp_enabled: false,
        csrf_token: "c",
      });
    }
    if (path === "/api/setup") return json({ completed: true });
    if (path === "/api/actions") return json(fixture.list);
    if (path === "/api/actions/settings") return json(settings);
    if (path === "/api/actions/proposals/prop_inbox") return json(fixture.review);
    if (path === "/api/projects") {
      return json([
        {
          ...PROJECT,
          aliases: [],
          apps: [],
          created_at: "2026-10-01T00:00:00Z",
          description: null,
          reporting_currency_hint: null,
        },
      ]);
    }
    if (path === `/api/projects/${PROJECT.project_id}/memory/proposals`) {
      return json({
        provenance: "provenance: capture",
        project_id: PROJECT.project_id,
        proposals: fixture.memory,
      });
    }
    return json({ detail: `unexpected ${request.method} ${path}` }, 500);
  };
  return (input: RequestInfo | URL): Promise<Response> =>
    Promise.resolve(answer(input instanceof Request ? input : new Request(input)));
}

function renderAt(path: string) {
  const client = createApiClient({
    baseUrl: "http://panel.test",
    fetch: captureServer(),
    csrfToken: getCsrfToken,
  });
  const router = createAppRouter({ initialPath: path });
  render(<App router={router} client={client} />);
  return router;
}

async function selectedDetail(): Promise<HTMLElement> {
  const { detail } = INBOX_SELECTORS;
  return screen.findByRole(detail.role, { name: detail.name });
}

beforeEach(() => {
  setCsrfToken(null);
});

afterEach(() => {
  cleanup();
});

describe("the capture walk's Approvals steps resolve on the real panel (P25.40)", () => {
  it("names the same open statuses as the inbox", () => {
    expect([...CAPTURE_OPEN_STATUSES].sort()).toEqual([...OPEN_STATUSES].sort());
  });

  it("opens the pending and unknown items under Pending and the decided ones under History", () => {
    const byName = Object.fromEntries(INBOX_STATES.map((s) => [s.name, inboxStatePath(s)]));
    expect(byName["pending"]).toBe("/actions?kind=ad&item=act_wait");
    expect(byName["unknown"]).toBe("/actions?kind=ad&item=act_unknown");
    expect(byName["applied"]).toBe("/actions?view=history&kind=ad&item=act_applied");
    expect(byName["rejected"]).toBe("/actions?view=history&kind=ad&item=act_rejected");
  });

  it("selects the very item each state's deep link names, never another one", async () => {
    for (const [n, state] of INBOX_STATES.entries()) {
      renderAt(inboxStatePath(state));
      const detail = await selectedDetail();
      const campaign = CAMPAIGN_NAMES[n] ?? "";
      await waitFor(() => {
        expect(within(detail).getByRole("heading", { level: 2 }), state.name).toHaveTextContent(
          campaign,
        );
      });
      cleanup();
    }
  });

  it("finds the decision step's disabled primary, its Reject and the reject sheet", async () => {
    const { approve, reject, rejectSheet } = INBOX_SELECTORS;
    renderAt(`/actions?item=${DECISION_ITEM}`);
    const detail = await selectedDetail();
    await waitFor(() => {
      expect(within(detail).getByRole("heading", { level: 2 })).toHaveTextContent(
        CAMPAIGN_NAMES[0],
      );
    });
    const primary = await within(detail).findByRole(approve.role, { name: approve.name });
    expect(primary).toBeDisabled();
    expect(within(detail).queryByRole("link", { name: approve.name })).not.toBeInTheDocument();
    fireEvent.click(within(detail).getByRole(reject.role, { name: reject.name }));
    expect(await screen.findByRole(rejectSheet.role, { name: rejectSheet.name })).toBeVisible();
  });

  it("is the walk's only source of those selectors and deep links", () => {
    const spec = readFileSync(join(PANEL, "e2e", "capture.spec.ts"), "utf8");
    expect(spec).toContain('from "./capture-inbox"');
    expect(spec).toContain("inboxStatePath(state)");
    expect(spec).toContain("`/actions?item=${DECISION_ITEM}`");
    expect(spec).not.toMatch(/view=history&kind=ad&item=\$\{/);
    expect(spec).not.toContain('getByRole("link", { name: /Review and approve/ })');
  });
});
