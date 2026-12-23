// SPDX-License-Identifier: AGPL-3.0-only

// P24.04: the Approvals inbox fixture of the capture harness. The walk's fresh instance has no proposal
// and no held memory write, so the inbox states (G-VISUAL: every state in both themes) are captured from
// these answers, routed in place of `GET /api/actions`, the proposal review and the held writes of the
// walk's project. Every value is synthetic; the details are the engine's own strings (approval.py) and the
// read-backs the values it keeps for each diff (P24.28).

const AT = "2026-12-21T10:40:00Z";
const LATER = "2026-12-21T14:11:00Z";

type ReadBackField = { field: string; expected: unknown; live: unknown; held: boolean };

/** The read-back of a 40.00 -> 45.00 budget change on budget resource `seq`; `live` is the budget read. */
function budgetRead(
  seq: number,
  live: string,
  resource = seq,
): { read_at: string; fields: ReadBackField[] } {
  return {
    read_at: LATER,
    fields: [
      {
        field: "budget_resource",
        expected: `customers/1/campaignBudgets/${String(seq)}`,
        live: `customers/1/campaignBudgets/${String(resource)}`,
        held: resource === seq,
      },
      { field: "daily_budget", expected: "45.00", live, held: live === "45.00" },
    ],
  };
}

/** One action per inbox state: its id, the capture's name, its status and the event that set it. */
export const INBOX_STATES: {
  id: string;
  name: string;
  status: string;
  event?: {
    to_status: string;
    actor: string;
    detail: string | null;
    reason_code?: string;
    read_back?: { read_at: string; fields: ReadBackField[] };
  };
}[] = [
  { id: "act_wait", name: "pending", status: "pending_approval" },
  {
    id: "act_stale",
    name: "blocked",
    status: "stale",
    event: {
      to_status: "stale",
      actor: "system",
      detail: "changed on the platform since the proposal: daily_budget",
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

function action(id: string, seq: number, status: string) {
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
    params: { amount: "45.00", currency: "USD" },
    status,
    updated_at: LATER,
    diff: [{ field: "daily_budget", before: "40.00", after: "45.00" }],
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
  };
}

/** The routed answers for the walk's project. */
export function inboxFixture(projectId: string, projectName: string) {
  const actions = INBOX_STATES.map((s, n) => action(s.id, n + 1, s.status));
  const review = {
    proposal_id: "prop_inbox",
    project_id: projectId,
    project_name: projectName,
    proposed_by: "Capture laptop",
    read_tables: ["core.ad_perf_campaign_country_daily", "core.store_installs_daily"],
    read_table_pulls: [
      {
        table: "core.ad_perf_campaign_country_daily",
        last_pull: "2026-12-21T03:00:00Z",
        state: "pulled",
      },
      { table: "core.store_installs_daily", last_pull: "2026-12-20T06:00:00Z", state: "pulled" },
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
