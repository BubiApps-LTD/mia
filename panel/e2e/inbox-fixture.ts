// SPDX-License-Identifier: AGPL-3.0-only

// P24.04: the Approvals inbox fixture of the capture harness. The walk's fresh instance has no proposal
// and no held memory write, so the inbox states (G-VISUAL: every state in both themes) are captured from
// these answers, routed in place of `GET /api/actions`, the proposal review and the held writes of the
// walk's project. Every value is synthetic; the details are the engine's own strings (approval.py) and the
// read-backs the values it keeps for each diff (P24.28).

import { FIXTURE_BUDGET_INCREASE_LIMIT } from "./review-fixture";

const AT = "2026-12-21T10:40:00Z";
const LATER = "2026-12-21T14:11:00Z";

type ReadBackField = {
  field: string;
  expected: unknown;
  live: unknown;
  held: boolean;
  /** The engine's verdict (`field_outcomes`, P24.49). */
  outcome: "applied" | "not_applied" | "not_confirmed" | "unchanged";
};
type ReadBack = { read_at: string; check: "read_back" | "staleness"; fields: ReadBackField[] };

/**
 * The read-back of a 40.00 -> 45.00 budget change on budget resource `seq`; `live` is the budget read. The
 * outcomes are the engine's rule: a budget that holds while its budget resource moved is not confirmed.
 */
function budgetRead(seq: number, live: string, resource = seq): ReadBack {
  const moved = resource !== seq;
  const held = live === "45.00";
  return {
    read_at: LATER,
    check: "read_back",
    fields: [
      {
        field: "budget_resource",
        expected: `customers/1/campaignBudgets/${String(seq)}`,
        live: `customers/1/campaignBudgets/${String(resource)}`,
        held: !moved,
        outcome: moved ? "not_applied" : "unchanged",
      },
      {
        field: "daily_budget",
        expected: "45.00",
        live,
        held,
        outcome: !held ? "not_applied" : moved ? "not_confirmed" : "applied",
      },
    ],
  };
}

/** One action per inbox state: its id, the capture's name, its status and the event that set it. */
export const INBOX_STATES: {
  id: string;
  name: string;
  status: string;
  /** `outcome_kind` (P24.49): what the newest event says beyond the status. */
  kind?: "not_confirmed" | "guardrail";
  /** The new daily budget when it is not 45.00 (P24.94: the guardrail refusal needs a change past the limit). */
  after?: string;
  event?: {
    to_status: string;
    actor: string;
    detail: string | null;
    reason_code?: string;
    read_back?: ReadBack;
  };
}[] = [
  { id: "act_wait", name: "pending", status: "pending_approval" },
  {
    id: "act_stale",
    name: "blocked-stale",
    status: "stale",
    event: {
      to_status: "stale",
      actor: "system",
      detail: "changed on the platform since the proposal: daily_budget; nothing was sent",
      // P24.49: the live read that found the budget changed keeps its value
      read_back: {
        read_at: LATER,
        check: "staleness",
        fields: [
          {
            field: "daily_budget",
            expected: "40.00",
            live: "50.00",
            held: false,
            outcome: "not_applied",
          },
        ],
      },
    },
  },
  {
    id: "act_guardrail",
    name: "blocked-guardrail",
    status: "failed",
    kind: "guardrail",
    // P24.94: 40.00 -> 70.00 is the engine's 75.0% (guardrails.py), past the limit the review page names too
    after: "70.00",
    event: {
      to_status: "failed",
      actor: "system",
      detail: `guardrail: the budget increase of 75.0% exceeds the limit of ${String(FIXTURE_BUDGET_INCREASE_LIMIT)}% per action; nothing was sent`,
    },
  },
  {
    id: "act_expired",
    name: "expired",
    status: "expired",
    event: { to_status: "expired", actor: "system", detail: null },
  },
  {
    id: "act_applied",
    name: "applied",
    status: "applied",
    event: {
      to_status: "applied",
      actor: "system",
      detail: "read-back at 2026-12-21T14:11:00Z matches every changed field",
      read_back: budgetRead(4, "45.00"),
    },
  },
  {
    id: "act_failed",
    name: "apply-failed",
    status: "failed",
    event: {
      to_status: "failed",
      actor: "system",
      detail: "the platform refused it: the budget is below the minimum for this campaign",
    },
  },
  {
    id: "act_mismatch",
    name: "read-back-mismatch",
    status: "failed",
    event: {
      to_status: "failed",
      actor: "system",
      detail: "read-back at 2026-12-21T14:11:00Z: not applied (daily_budget)",
      read_back: budgetRead(6, "42.00"),
    },
  },
  {
    id: "act_unknown",
    name: "unknown",
    status: "unknown",
    event: {
      to_status: "unknown",
      actor: "system",
      detail: "sent, but the read-back failed (TimeoutError)",
    },
  },
  {
    id: "act_partial",
    name: "partially-applied",
    status: "partially_applied",
    kind: "not_confirmed",
    event: {
      to_status: "partially_applied",
      actor: "system",
      detail:
        "read-back at 2026-12-21T14:11:00Z: applied none; not applied budget_resource; daily_budget read through the moved budget_resource, not confirmed",
      read_back: budgetRead(8, "45.00", 3),
    },
  },
  {
    id: "act_rejected",
    name: "rejected",
    status: "rejected",
    event: {
      to_status: "rejected",
      actor: "panel:capture",
      detail: "Halve it first.",
      reason_code: "too_large",
    },
  },
];

function action(id: string, seq: number, status: string, kind: string | null, after = "45.00") {
  return {
    action_id: id,
    seq,
    source: "google_ads",
    connection_id: "conn-capture",
    connection_name: "Capture Ads",
    entity: `campaign/4041773620${String(seq)}`,
    entity_kind: "campaign",
    campaign_id: `4041773620${String(seq)}`,
    action_type: "set_daily_budget",
    params: { amount: after, currency: "USD" },
    status,
    updated_at: LATER,
    diff: [{ field: "daily_budget", before: "40.00", after }],
    before: {
      daily_budget: "40.00",
      budget_resource: `customers/1/campaignBudgets/${String(seq)}`,
      budget_explicitly_shared: false,
      currency: "USD",
    },
    inverse: { action_type: "set_daily_budget", params: { amount: "40.00", currency: "USD" } },
    warnings: [],
    live_read_at: AT,
    guardrails: [],
    reauthentication_required: true,
    approve_all_eligible: false,
    undo_available: status === "applied",
    platform_notes: [],
    manual_link: null,
    reject_reason_code: status === "rejected" ? "too_large" : null,
    reject_reason: status === "rejected" ? "Halve it first." : null,
    outcome_kind: kind,
  };
}

/**
 * The synthetic names of the fixture's campaigns (P24.52), one per state in order (`4041773620<seq>`), as
 * the write settings of `conn-capture` list them, so the captures show names, never bare IDs.
 */
export const CAMPAIGN_NAMES = [
  "Willow Fern android sea",
  "Kite Notes android us",
  "Pebble Lane ios de",
  "Lantern Quest android br",
  "Run Club ios gb",
  "Paper Fox android jp",
  "Tidal Sums ios fr",
  "Quiet Garden android in",
  "Copper Trail ios ca",
  "Night Owl android mx",
] as const;

/** The `conn-capture` account with its synced campaigns, merged into the walk's write settings. */
export function captureAccount() {
  return {
    connection_id: "conn-capture",
    display_name: "Capture Ads",
    daily_budget_increase_limit: null,
    account_id: "1234567890",
    account_name: "Capture Ads",
    campaigns: CAMPAIGN_NAMES.map((name, n) => ({
      campaign_id: `4041773620${String(n + 1)}`,
      name,
    })),
  };
}

/** The routed answers for the walk's project. */
export function inboxFixture(projectId: string, projectName: string) {
  const actions = INBOX_STATES.map((s, n) =>
    action(s.id, n + 1, s.status, s.kind ?? null, s.after),
  );
  const review = {
    proposal_id: "prop_inbox",
    project_id: projectId,
    project_name: projectName,
    proposed_by: "Capture laptop",
    read_tables: ["core.ad_perf_campaign_country_daily", "core.store_installs_daily"],
    read_table_pulls: [
      {
        table: "core.ad_perf_campaign_country_daily",
        title: "Ad delivery by campaign and country",
        last_pull: "2026-12-21T03:00:00Z",
        state: "pulled",
      },
      {
        table: "core.store_installs_daily",
        title: "Store installs by app and country",
        last_pull: "2026-12-20T06:00:00Z",
        state: "pulled",
      },
    ],
    created_at: AT,
    expires_at: "2026-12-22T10:40:00Z",
    statuses: {},
    rationale:
      "The campaign spends its budget before noon on most days; a small raise lets it run through the evening.",
    evidence: [],
    actions,
    events: INBOX_STATES.flatMap((s) => [
      {
        action_id: s.id,
        at: AT,
        from_status: null,
        to_status: "pending_approval",
        actor: "token:capture",
        detail: null,
        reason_code: null,
      },
      ...(s.event === undefined
        ? []
        : [
            {
              action_id: s.id,
              at: LATER,
              from_status: "pending_approval",
              reason_code: null,
              ...s.event,
            },
          ]),
    ]),
    notice: "Undo does not bring back money already spent or the learning state.",
    approve_all_max: 10,
  };
  const list = {
    proposals: [
      {
        proposal_id: "prop_inbox",
        project_id: projectId,
        project_name: projectName,
        proposed_by: "Capture laptop",
        created_at: AT,
        expires_at: review.expires_at,
        statuses: {},
        actions: actions.map((a) => ({
          action_id: a.action_id,
          source: a.source,
          connection_id: a.connection_id,
          entity: a.entity,
          campaign_id: a.campaign_id,
          action_type: a.action_type,
          status: a.status,
          outcome_kind: a.outcome_kind,
        })),
      },
    ],
    pending_approval: 1,
  };
  const memory = [
    {
      proposal_id: "mp_capture",
      slug: "decisions",
      action: "update",
      kind: "decisions",
      title: "Решения 東京 — what we decided for the Tokyo launch",
      summary: "Launch decisions",
      body: "# Decisions\n\n- Launch in Tokyo first.\n",
      status: "active",
      base_revision: 2,
      reverted_from: null,
      current_revision: 2,
      conflict: false,
      as_of: null,
      supersedes: null,
      current_as_of: null,
      current_supersedes: null,
      verified_at: null,
      review_by: null,
      current_verified_at: null,
      current_review_by: null,
      owner_verified_at: null,
      owner_review_by: null,
      diff: "--- r2\n+++ held write\n@@ -3 +3 @@\n-- Launch in Osaka first.\n+- Launch in Tokyo first.",
      author_kind: "agent",
      actor: "capture",
      client_name: "Capture desktop agent",
      reason: "The owner said Tokyo goes first; the note still said Osaka.",
      sources: ["conversation"],
      created_at: "2026-12-21T11:31:00Z",
      proposal_status: "pending",
      decided_at: null,
      decision_note: null,
    },
  ];
  return { list, review, memory };
}
