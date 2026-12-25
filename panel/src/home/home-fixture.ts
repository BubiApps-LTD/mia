// SPDX-License-Identifier: AGPL-3.0-only

// Test fixtures for Home (P24.02): the API shapes Needs you, Freshness and Agent activity read.

import type {
  ActionsList,
  ActivityEvent,
  ConnectionSummary,
  MemoryProposals,
  OpenRequests,
  UnassignedList,
} from "@/api/client";

type Proposal = ActionsList["proposals"][number];
type Held = MemoryProposals["proposals"][number];

export function proposal(id: string, overrides: Partial<Proposal> = {}): Proposal {
  return {
    proposal_id: id,
    project_id: "p-puzzle",
    project_name: "Kite Notes",
    proposed_by: "Claude Code",
    created_at: "2026-12-21T14:00:00Z",
    expires_at: "2026-12-22T14:00:00Z",
    statuses: { pending_approval: 1 },
    actions: [
      {
        action_id: `${id}-a1`,
        action_type: "set_budget",
        entity: "Kite Notes android us",
        source: "google_ads",
        connection_id: "conn-google",
        campaign_id: "",
        demo_sandbox: false,
        entity_may_have_changed: false,
        status: "pending_approval",
      },
    ],
    ...overrides,
  };
}

export function held(id: string, overrides: Partial<Held> = {}): Held {
  return {
    proposal_id: id,
    action: "update",
    slug: "overview",
    title: "Overview",
    kind: "overview",
    body: "",
    diff: "",
    actor: "token:t-2",
    client_name: "Claude Desktop",
    author_kind: "agent",
    proposal_status: "pending",
    created_at: "2026-12-21T11:31:00Z",
    base_revision: 1,
    conflict: false,
    as_of: null,
    current_as_of: null,
    current_review_by: null,
    current_revision: 1,
    current_supersedes: null,
    current_verified_at: null,
    decided_at: null,
    decision_note: null,
    owner_review_by: null,
    owner_verified_at: null,
    reason: null,
    reverted_from: null,
    review_by: null,
    ...overrides,
  } as Held;
}

export function connection(
  id: string,
  overrides: Partial<ConnectionSummary> = {},
): ConnectionSummary {
  return {
    connection_id: id,
    source: "revenuecat",
    display_name: "RevenueCat",
    level: "project",
    owner_project_id: "p-puzzle",
    status: "active",
    expires_at: null,
    credential_set: true,
    needs_sign_in: false,
    demo: false,
    demo_data: false,
    writes_available: false,
    writes_enabled: false,
    available_in_this_version: true,
    projects: [],
    streams_on: 1,
    streams_total: 1,
    sync_every: "3h",
    history_paused: false,
    history_depth_days: null,
    history_depth_max: 730,
    last_sync_at: "2026-12-21T08:58:00Z",
    sync: {
      activity: "idle",
      has_data: true,
      feeds_total: 1,
      feeds_done: 1,
      feeds_failed: 0,
      feeds_retrying: 0,
      feeds_attention: 0,
      awaiting_publish: false,
      next_run_at: null,
      covered_through: "2026-12-20",
      can_sync_now: true,
    },
    warehouse: {
      failing: false,
      last_attempt_at: null,
      last_success_at: null,
      publish_failing_since: null,
      reason: null,
      error: null,
      generation: null,
      published_at: null,
    },
    ...overrides,
  };
}

/** A connection whose newest pull failed ("Sync failed", the Failing bucket). */
export function failing(id: string, overrides: Partial<ConnectionSummary> = {}): ConnectionSummary {
  const base = connection(id, overrides);
  return { ...base, sync: { ...base.sync, feeds_failed: 1, feeds_done: 0 } };
}

export const NO_REQUESTS: OpenRequests = { requests: [] };

export const NO_UNASSIGNED: UnassignedList = {
  campaigns: [],
  ad_units: [],
  store_apps: [],
  projects: [],
  generation: null,
  published_at: null,
  truncated: false,
};

export function session(
  id: string,
  token: string,
  calls: number,
  overrides: Partial<ActivityEvent> = {},
): ActivityEvent {
  return {
    event_id: `session:${id}`,
    at: "2026-12-21T14:00:00Z",
    first_at: "2026-12-21T13:48:00Z",
    kind: "agent",
    actor_kind: "agent",
    actor: `Agent ${token}`,
    token_id: token,
    projects: [{ project_id: "p-puzzle", name: "Kite Notes" }],
    summary: `${String(calls)} calls: sql_query`,
    detail: null,
    error: false,
    call_count: calls,
    error_count: 0,
    calls: [],
    ...overrides,
  };
}
