// SPDX-License-Identifier: AGPL-3.0-only

// P25.04: the state of the README panel stills (Home, the Approvals card, the Memory page). Every name and
// line comes from the demo or a recording, read at run time, so this file spells no demo name (P22.01):
// the projects from backend/mia/demo/identity.py, the proposal from REC-4 (the approval card it ends on and
// its actions_propose call), the decision note from REC-3 (the note conversation one saved), the agent
// session from the recordings' client and the pull time from their provenance lines.

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const REPO = join(dirname(fileURLToPath(import.meta.url)), "..", "..");

// the shapes of src/home/home-fixture.ts (which e2e cannot import: it reads types through the "@/" alias)
function connection(id: string, overrides: Record<string, unknown>) {
  return {
    connection_id: id,
    source: "revenuecat",
    display_name: "RevenueCat",
    level: "project",
    owner_project_id: null,
    status: "active",
    expires_at: null,
    credential_set: true,
    needs_sign_in: false,
    demo: false,
    demo_data: false,
    writes_available: false,
    writes_enabled: false,
    projects: [],
    streams_on: 1,
    streams_total: 1,
    sync_every: "3h",
    history_paused: false,
    history_depth_days: null,
    history_depth_max: 730,
    last_sync_at: null,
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

const NO_REQUESTS = { requests: [] };
const NO_UNASSIGNED = {
  campaigns: [],
  ad_units: [],
  store_apps: [],
  projects: [],
  generation: null,
  published_at: null,
  truncated: false,
};

interface Step {
  kind: string;
  name?: string;
  args?: string;
  text?: string;
  lines?: string[];
}
interface Recording {
  client: string;
  captured: string;
  steps: Step[];
}

function recording(name: string): Recording {
  return JSON.parse(
    readFileSync(join(REPO, "docs/assets/recordings", `${name}.json`), "utf-8"),
  ) as Recording;
}

function must(m: RegExpMatchArray | null, what: string): RegExpMatchArray {
  if (m === null) throw new Error(`readme fixture: ${what} not found`);
  return m;
}

/** The demo projects: [project id, display name] in identity.py's order. */
export function demoProjects(): [string, string][] {
  const text = readFileSync(join(REPO, "backend/mia/demo/identity.py"), "utf-8");
  const rows = [
    ...text.matchAll(/^\s*\("([a-z0-9-]+)", "([^"]+)", "[a-z0-9_]+", "[A-Z]{3}", "[^"]+"\),/gm),
  ];
  if (rows.length === 0) throw new Error("readme fixture: no demo projects in identity.py");
  return rows.map((r) => [`prj-${r[1]}`, r[2]]);
}

/**
 * The display name of the demo studio's account-level connection to `source` (identity.py's
 * demo_account_name: DEMO_ACCOUNT_OWNER · SOURCE_LABELS[source]), e.g. for the demo TikTok Ads account.
 */
export function demoAccountName(source: string): string {
  const text = readFileSync(join(REPO, "backend/mia/demo/identity.py"), "utf-8");
  const owner = must(text.match(/^DEMO_ACCOUNT_OWNER = "([^"]+)"$/m), "DEMO_ACCOUNT_OWNER")[1];
  const label = must(
    text.match(new RegExp(`^\\s*"${source}": "([^"]+)",$`, "m")),
    `${source}'s label`,
  )[1];
  return `${owner} · ${label}`;
}

const PROJECTS = demoProjects();
const NAME = new Map(PROJECTS);

// REC-4: the proposal the approval card shows
const REC4 = recording("REC-4");
const PROPOSE = must(
  (REC4.steps.find((s) => s.name === "actions_propose")?.args ?? "").match(
    /^project: "([^"]+)".*'source': '(\w+)', 'entity': '([^']+)', 'action_type': '(\w+)', 'params': \{'status': '(\w+)'\}.*rationale: "(.*)", evidence:/s,
  ),
  "the REC-4 actions_propose call",
);
const [
  ,
  PROPOSE_PROJECT = "",
  SOURCE = "",
  ENTITY = "",
  ACTION_TYPE = "",
  TO_STATUS = "",
  RATIONALE = "",
] = PROPOSE;
const ACTION_ID = must(
  (REC4.steps.find((s) => s.name === "actions_review_link")?.args ?? "").match(
    /action_id: "(\w+)"/,
  ),
  "the REC-4 review link",
)[1];
const CARD = REC4.steps.find((s) => s.kind === "card")?.lines ?? [];
/** The campaign the rationale names in quotes (the demo's own campaign name). */
const CAMPAIGN = must(RATIONALE.match(/"([^"]+)" was/), "the campaign name")[1];
export const PROPOSAL_ID = "prop_rec4";
export const PROPOSAL_PROJECT = PROPOSE_PROJECT;
export const CARD_LINES = CARD;
export const CAMPAIGN_NAME = CAMPAIGN;

// REC-3: the decision note conversation one saved and Admin approved
const REC3 = recording("REC-3");
const REC3_ANSWER = [...REC3.steps].reverse().find((s) => s.kind === "text")?.text ?? "";
const DECISION = must(
  REC3_ANSWER.match(/A team decision saved in MIA's project notes already says this: ([^.]*)\./),
  "the REC-3 decision",
)[1];
export const MEMORY_PROJECT = must(
  (REC3.steps.find((s) => s.name === "memory_read")?.args ?? "").match(/project: "([^"]+)"/),
  "the REC-3 memory read",
)[1];
export const DECISION_LINE = DECISION.charAt(0).toUpperCase() + DECISION.slice(1);

// the session times: the recordings were captured on one day, on data pulled once (their provenance)
const DAY = REC4.captured;
const PULLED = must(
  JSON.stringify(REC3.steps).match(/pulled (\d{4}-\d\d-\d\dT\d\d:\d\dZ)/),
  "the pull time",
)[1];
const PULLED_AT = PULLED.replace("Z", ":00Z");
export const CLOCK = new Date(`${DAY}T08:00:00Z`);
const AT = `${DAY}T07:29:00Z`;
const EXPIRES = `${DAY}T23:29:00Z`;

function project(id: string) {
  return {
    project_id: id,
    name: NAME.get(id) ?? id,
    aliases: [],
    description: null,
    reporting_currency_hint: null,
    created_at: `${DAY}T07:18:00Z`,
    apps: [],
  };
}

const CONNECTIONS = PROJECTS.map(([id], n) =>
  connection(`revenuecat-demo-${String(n + 1)}`, {
    owner_project_id: id,
    demo: true,
    demo_data: true,
    last_sync_at: PULLED_AT,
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
      covered_through: "2026-09-30",
      can_sync_now: false,
    },
  }),
);

const PENDING = {
  proposal_id: PROPOSAL_ID,
  statuses: { pending_approval: 1 },
  project_id: PROPOSE_PROJECT,
  project_name: NAME.get(PROPOSE_PROJECT) ?? PROPOSE_PROJECT,
  proposed_by: REC4.client.replace(/ [\d.]+$/, ""),
  created_at: AT,
  expires_at: EXPIRES,
  actions: [
    {
      action_id: ACTION_ID,
      action_type: ACTION_TYPE,
      entity: ENTITY,
      campaign_id: ENTITY.split("/")[1] ?? ENTITY,
      connection_id: "tiktok-demo-1",
      source: SOURCE,
      status: "pending_approval",
      demo_sandbox: true,
      entity_may_have_changed: false,
    },
  ],
};

const ACTION = {
  action_id: ACTION_ID,
  seq: 1,
  source: SOURCE,
  connection_id: "tiktok-demo-1",
  connection_name: demoAccountName(SOURCE),
  demo_sandbox: true,
  entity_may_have_changed: false,
  entity: ENTITY,
  entity_kind: "campaign",
  campaign_id: ENTITY.split("/")[1] ?? ENTITY,
  campaign_name: CAMPAIGN,
  action_type: ACTION_TYPE,
  params: { status: TO_STATUS },
  status: "pending_approval",
  updated_at: AT,
  diff: [{ field: "status", before: "ENABLE", after: "DISABLE" }],
  before: { status: "ENABLE" },
  inverse: { action_type: ACTION_TYPE, params: { status: "active" } },
  warnings: [],
  live_read_at: AT,
  guardrails: [],
  reauthentication_required: false, // the engine asks again for no pause (P24.51 REAUTH_RULES)
  approve_all_eligible: false,
  undo_available: false,
  platform_notes: [],
  manual_link: null,
  reject_reason_code: null,
  reject_reason: null,
};

const REVIEW = {
  proposal_id: PROPOSAL_ID,
  project_id: PROPOSE_PROJECT,
  project_name: NAME.get(PROPOSE_PROJECT) ?? PROPOSE_PROJECT,
  proposed_by: PENDING.proposed_by,
  read_tables: ["core.ad_perf_campaign_country_daily", "core.revenue_events"],
  read_table_pulls: [
    {
      table: "core.ad_perf_campaign_country_daily",
      title: "Ad delivery by campaign and country",
      last_pull: PULLED_AT,
      state: "pulled",
    },
    {
      table: "core.revenue_events",
      title: "Subscription events",
      last_pull: PULLED_AT,
      state: "pulled",
    },
  ],
  created_at: AT,
  expires_at: EXPIRES,
  statuses: { pending_approval: 1 },
  rationale: RATIONALE,
  evidence: [],
  actions: [ACTION],
  events: [
    {
      action_id: ACTION_ID,
      at: AT,
      from_status: null,
      to_status: "pending_approval",
      actor: "token:rec4",
      detail: null,
      reason_code: null,
    },
  ],
  notice: "Undo does not bring back money already spent or the learning state.",
  approve_all_max: 10,
};

const NOTE = {
  slug: "decisions",
  kind: "decisions",
  status: "active",
  title: "Decisions",
  summary: DECISION_LINE,
  updated: DAY,
  flags: [],
  body_bytes: 80,
  author_kind: "agent",
  client_name: PENDING.proposed_by,
  revision: 1,
  confirmed_revision: 1,
};

function memory(id: string) {
  const notes = id === MEMORY_PROJECT ? [NOTE] : [];
  return {
    provenance: "provenance: e2e",
    project_id: id,
    brief:
      id === MEMORY_PROJECT
        ? `# Memory of ${NAME.get(id) ?? id}\n\n- Decisions: ${DECISION_LINE}.\n`
        : "",
    notes,
    archived: [],
    usage: {
      notes: notes.length,
      note_limit: 30,
      bytes_used: notes.length * 80,
      bytes_limit: 80000,
      pending_review: 0,
      to_review: 0,
    },
  };
}

const MEMORY_EVENT = {
  event_id: "memory:000000000001",
  at: `${DAY}T07:27:00Z`,
  kind: "memory",
  actor_kind: "admin",
  actor: "Admin",
  projects: [{ project_id: MEMORY_PROJECT, name: NAME.get(MEMORY_PROJECT) ?? MEMORY_PROJECT }],
  summary: "confirmed decisions (revision 1)",
  detail: null,
  error: false,
};

const AGENT = {
  event_id: "session:rec",
  kind: "agent",
  actor_kind: "agent",
  token_id: "t-rec",
  detail: null,
  error: false,
  call_count: 9,
  error_count: 0,
  calls: [],
  at: AT,
  first_at: `${DAY}T07:28:00Z`,
  actor: PENDING.proposed_by,
  projects: [{ project_id: PROPOSE_PROJECT, name: NAME.get(PROPOSE_PROJECT) ?? PROPOSE_PROJECT }],
  summary: "9 calls: project_resolve, sql_query, actions_propose",
};

/** The routed answers: one key per path, `path?kind=` for the activity filters. */
export function readmeApi(): Record<string, unknown> {
  const api: Record<string, unknown> = {
    "/api/auth/status": {
      setup_required: false,
      authenticated: true,
      totp_enabled: false,
      csrf_token: "csrf-readme",
    },
    "/api/system": { name: "MIA", version: "0.0.0-readme" },
    // P24.38: Home's System line reads the settings; a well-kept install (two-factor on, a backup from
    // this morning, the key copy confirmed) so the README still shows no System line
    "/api/settings": {
      public_url: {
        public_url: null,
        mcp_endpoint: "http://127.0.0.1/mcp",
        local_url: "http://127.0.0.1:8790",
      },
      backups: {
        keep: 7,
        max_keep: 90,
        directory: "/data/backups",
        files: [
          {
            name: `mia-backup-${DAY.replaceAll("-", "")}T030000Z.tar`,
            size_bytes: 389120,
            modified_at: `${DAY}T03:00:00Z`,
          },
        ],
        schedule: "daily",
        next_after: `${DAY}T03:00:00Z`,
      },
      retention: { deep_mode_months: 25, max_deep_mode_months: 120, compaction: true },
      security: {
        totp_enabled: true,
        master_key: {
          key_id: "mk_readme",
          source: "file",
          path: "/run/secrets/mia_master_key",
          rotation: "ready",
          rotate_command: "docker exec mia mia rotate-key",
        },
      },
      update_check: { enabled: false },
      about: {
        name: "MIA",
        version: "0.0.0-readme",
        license: "AGPL-3.0-only",
        data_dir: "/data",
        state_revision: "0046",
        generation: null,
        published_at: null,
        lake_format_version: 1,
        last_upgrade: null,
      },
      outbound: [],
    },
    "/api/setup": {
      completed: true,
      completed_at: `${DAY}T07:19:21Z`,
      starter_questions: [],
      mode: "demo",
      project_id: null,
      demo: { status: "done", error: null, window_start: "2025-10-01", window_end: "2026-09-30" },
      master_key: {
        key_id: "mk_readme",
        generated: true,
        served_at: `${DAY}T07:18:30Z`,
        downloadable: false,
        downloaded_at: `${DAY}T07:18:40Z`,
      },
    },
    "/api/connections": CONNECTIONS,
    "/api/projects": PROJECTS.map(([id]) => project(id)),
    "/api/actions": { pending_approval: 1, proposals: [PENDING] },
    [`/api/actions/proposals/${PROPOSAL_ID}`]: REVIEW,
    // P24.26: the demo account's synced campaign, so the change reads by its name
    "/api/actions/settings": {
      master_switch: false,
      platforms: [
        {
          platform: SOURCE,
          constraints: [],
          actions: [],
          accounts: [
            {
              connection_id: "tiktok-demo-1",
              display_name: demoAccountName(SOURCE),
              daily_budget_increase_limit: null,
              account_id: null,
              account_name: null,
              campaigns: [{ campaign_id: ENTITY.split("/")[1] ?? ENTITY, name: CAMPAIGN }],
            },
          ],
          connectable: false,
          demo: true,
        },
      ],
      limits: [],
      ceilings: [],
      events: [],
      switch_history: [],
      reauthentication:
        "MIA asks for your password again, and your authenticator code when two-factor sign-in is on, before a budget increase, adding countries or starting a paused campaign, and before any change you approve from a link your agent sends.",
      notice: "",
    },
    "/api/activity": { events: [AGENT, MEMORY_EVENT], next_cursor: null },
    "/api/activity?kind=agent": { events: [AGENT], next_cursor: null },
    "/api/activity?kind=memory": { events: [MEMORY_EVENT], next_cursor: null },
    "/api/human-links/open": NO_REQUESTS,
    "/api/unassigned": NO_UNASSIGNED,
    "/api/mcp": {
      endpoint: "http://127.0.0.1/mcp",
      public_url: null,
      projects: [],
      tokens: [],
      presets: [],
      default_preset: "read",
    },
  };
  for (const [id] of PROJECTS) {
    api[`/api/projects/${id}`] = { project: project(id), bindings: [], connections: [] };
    api[`/api/projects/${id}/memory`] = memory(id);
    api[`/api/projects/${id}/memory/proposals`] = {
      provenance: "e2e",
      project_id: id,
      proposals: [],
    };
    api[`/api/projects/${id}/repos`] = [];
  }
  api[`/api/projects/${MEMORY_PROJECT}/memory/notes/decisions`] = {
    provenance: "provenance: e2e",
    project_id: MEMORY_PROJECT,
    notes: [
      {
        ...NOTE,
        body: `# Decisions\n\n- ${DECISION_LINE}.\n`,
        links: [],
        backlinks: [],
        as_of: null,
        supersedes: null,
        verified_at: null,
        review_by: null,
        confirmed: true,
        updated_at: `${DAY}T07:27:00Z`,
        created_at: `${DAY}T07:26:00Z`,
        stale: false,
        linked_from: null,
      },
    ],
  };
  return api;
}
