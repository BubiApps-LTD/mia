// SPDX-License-Identifier: AGPL-3.0-only

// The change the one-time review page shows in the human-pages run (P24.07, P24.54). P24.94: it is the
// campaign-level change the panel's own review shows, named by its synced campaign, never a bare ID, and
// its guardrail line uses the same per-action limit as the Approvals inbox fixture (inbox-fixture.ts), with
// the percentage the engine computes from the diff (backend/mia/actions/guardrails.py `_per_action`).

/** The per-action budget increase limit both approval fixtures use, in percent. */
export const FIXTURE_BUDGET_INCREASE_LIMIT = 50;

/** The fixture campaign's synced name: the review page names the change by it (P24.26, P24.52). */
export const CAMPAIGN_NAME = "Willow Fern android sea";

const CAMPAIGN_ID = "120208841234500000";

// P24.54: the change is on the demo Meta connection (`mia demo`'s conn-meta_ads); human-pages.spec.ts adds
// its `connection_name` as identity.py names it (readme-fixture.ts `demoAccountName`)
export const REVIEW_ACTION = {
  action_id: "act_budget",
  seq: 1,
  source: "meta_ads",
  connection_id: "conn-meta_ads",
  demo_sandbox: true,
  entity: `campaign/${CAMPAIGN_ID}`,
  entity_kind: "campaign",
  campaign_id: CAMPAIGN_ID,
  action_type: "set_daily_budget",
  params: { amount: "45.00", currency: "USD" },
  status: "pending_approval",
  updated_at: "2026-12-21T09:00:00Z",
  // P24.25: the shapes the Meta budget plan writes (connectors/meta_ads/writes.py): a plain decimal diff,
  // the currency among the touched fields read before the change
  diff: [{ field: "daily_budget", before: "30.00", after: "45.00" }],
  before: { daily_budget: "30.00", daily_budget_minor: "3000", currency: "USD" },
  inverse: { action_type: "set_daily_budget", params: { amount: "30.00", currency: "USD" } },
  warnings: ["The campaign re-enters the learning phase after a budget change above 20 percent."],
  live_read_at: "2026-12-21T09:00:00Z",
  guardrails: [
    {
      rule: "budget_increase_per_action",
      value: "50.0%",
      limit: `${String(FIXTURE_BUDGET_INCREASE_LIMIT)}%`,
      result: "pass",
    },
  ],
  reauthentication_required: true,
  approve_all_eligible: false,
  undo_available: false,
  platform_notes: [],
  manual_link: null,
};

/** `GET /api/actions/settings` as the review page reads it: the synced campaigns of the change's account. */
export const WRITE_SETTINGS = {
  master_switch: true,
  reauthentication:
    "MIA asks for your password again, and your authenticator code when two-factor sign-in is on, before a budget increase, adding countries or starting a paused campaign, and before any change you approve from a link your agent sends.",
  platforms: [
    {
      platform: "meta_ads",
      accounts: [
        {
          connection_id: "conn-meta_ads",
          campaigns: [{ campaign_id: CAMPAIGN_ID, name: CAMPAIGN_NAME }],
        },
      ],
    },
  ],
};
