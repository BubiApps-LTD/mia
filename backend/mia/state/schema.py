# SPDX-License-Identifier: AGPL-3.0-only

"""SQLAlchemy Core tables of ``state.sqlite`` at the head revision.

Revisions under ``backend/migrations/versions`` create these tables with their own frozen DDL; this module
is what the code queries. ``tests/unit/test_state.py`` fails when the two drift apart.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    text,
)

metadata = MetaData()

settings = Table(
    "settings",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", Text, nullable=False),  # JSON text
    Column("updated_at", Text, nullable=False),  # ISO 8601 UTC, e.g. 2026-10-30T21:10:00Z
)

vault_records = Table(
    "vault_records",
    metadata,
    Column("record_id", Text, primary_key=True),
    Column("key_id", Text, nullable=False),
    Column("wrapped_key", LargeBinary, nullable=False),
    Column("ciphertext", LargeBinary, nullable=False),
    Column("version", Integer, nullable=False),
    Index("ix_vault_records_key_id", "key_id"),
)

# --- scheduler (revision 0002, P1.10) ------------------------------------------------------------------

jobs = Table(
    "jobs",
    metadata,
    Column("job_id", Integer, primary_key=True, autoincrement=True),
    Column("kind", Text, nullable=False),  # pull / backfill / gap_fill / gap_scan / lake_maintenance
    Column("source_id", Text, nullable=False),
    Column("stream", Text, nullable=False),
    Column("window_start", Text),  # ISO date, inclusive; NULL = the connector's cursor decides
    Column("window_end", Text),  # ISO date, inclusive
    Column("priority", Integer, nullable=False),  # lower runs first
    Column("status", Text, nullable=False),  # queued / running / done / failed
    Column("attempts", Integer, nullable=False),
    Column("not_before", Text, nullable=False),  # ISO 8601 UTC
    Column("dedupe_key", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("started_at", Text),
    Column("finished_at", Text),
    Column("error", Text),  # redacted (S-01)
    # the reason of the last retry, kept when the job later ends done (revision 0024, P11.38); redacted
    Column("last_retry_error", Text),
    # the kind of a permanent error (revision 0025, P11.39): permission / config_unbound / egress /
    # request_rejected / auth / transient_exhausted / unknown_stream; NULL for a job without one
    Column("error_kind", Text),
    # who requested a manual job (revision 0028, P11.46): panel / mcp:<token_id> / oauth:<client>; else NULL
    Column("requested_by", Text),
    # the generation that published a done pull/backfill/gap-fill job's data (revision 0029, P11.47): set by
    # the warehouse publisher for every done job that finished before the publish's build started; else NULL
    Column("published_generation", Integer),
    # the first passed connection test after a failed job's auth/permission error (revision 0037, P15.31;
    # ISO 8601 UTC, seconds); a later test never moves it; NULL = none yet, or another kind of job
    Column("credential_checked_at", Text),
    # the rows of the lake pulls a pull/backfill/gap-fill job recorded, as the source returned them (revision
    # 0046, P24.18; ``PullRecord.rows``, nothing computed, U-01); NULL = it recorded none, or another kind
    Column("row_count", Integer),
    Index("ix_jobs_ready", "status", "priority", "not_before"),
    Index(
        "ux_jobs_active_dedupe",
        "dedupe_key",
        unique=True,
        sqlite_where=text("status IN ('queued', 'running')"),
    ),
)

stream_schedule = Table(
    "stream_schedule",
    metadata,
    Column("source_id", Text, primary_key=True),
    Column("stream", Text, primary_key=True),
    Column("next_due", Text, nullable=False),  # ISO 8601 UTC
)

# Source of `meta.gaps` (V-06): open gaps are re-queued, permanent ones closed with the retention window.
gaps = Table(
    "gaps",
    metadata,
    Column("source_id", Text, primary_key=True),
    Column("stream", Text, primary_key=True),
    Column("source_date", Text, primary_key=True),  # ISO date
    Column("status", Text, nullable=False),  # open / permanent
    Column("reason", Text, nullable=False),
    Column("detected_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
)

# --- project model (revision 0003, P1.08, U-09) --------------------------------------------------------
# The panel edits these; the writer copies them into core.projects/core.connections/core.project_bindings
# on every warehouse run (mia.warehouse.projects). Credentials stay in vault_records (U-08).

projects = Table(
    "projects",
    metadata,
    Column("project_id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("aliases", Text, nullable=False),  # JSON list of strings
    Column("description", Text),
    Column("reporting_currency_hint", Text),  # ISO 4217 code, informational
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
)

connections = Table(
    "connections",
    metadata,
    Column("connection_id", Text, primary_key=True),
    Column("source", Text, nullable=False),  # connector id
    Column("level", Text, nullable=False),  # account / project
    Column("owner_project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT")),
    Column("display_name", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("expires_at", Text),  # ISO 8601 UTC
    Column("created_at", Text, nullable=False),
    Column("sync_every_seconds", Integer),  # "Sync every" (ADR-0038); NULL = the 3-hour default
    # history import (P11.55): paused = backfill jobs stay queued; depth NULL = the connector's declared depth
    Column("history_paused", Integer, nullable=False, server_default=text("0")),
    Column("history_depth_days", Integer),
    # P11.49: salted SHA-256 of the credential's identity (mia.state.identity); NULL until a passed test
    Column("identity_hash", Text),
    # P15.05 (revision 0033): when the credential last passed a connection test (ISO 8601 UTC); NULL = never
    Column("credential_checked_at", Text),
)

project_bindings = Table(
    "project_bindings",
    metadata,
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), primary_key=True),
    Column(
        "connection_id", Text, ForeignKey("connections.connection_id", ondelete="RESTRICT"), primary_key=True
    ),
    Column("selector_type", Text, primary_key=True),
    Column("selector_value", Text, primary_key=True),
    Column("method", Text, nullable=False),  # auto / manual
    Column("created_at", Text, nullable=False),
    # A campaign belongs to one project per connection; a re-binding replaces the row (P1.08).
    Index(
        "ux_project_bindings_one_project_per_campaign",
        "connection_id",
        "selector_type",
        "selector_value",
        unique=True,
        sqlite_where=text("selector_type = 'campaign'"),
    ),
)

# --- app registry (revision 0009, P2.04, J-03) ---------------------------------------------------------
# A project's apps, entered in the panel by bundle ID/package name or picked through an account connection.
# An app belongs to one project: a store key is unique across projects (U-09). The writer copies the rows
# into core.apps on every warehouse run.

apps = Table(
    "apps",
    metadata,
    Column("app_id", Text, primary_key=True),
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), nullable=False),
    Column("name", Text, nullable=False),
    Column("platform", Text, nullable=False),  # ios / android
    Column("bundle_id", Text),  # iOS bundle ID
    Column("package_name", Text),  # Android package name
    Column("apple_adam_id", Text),  # numeric App Store ID (iOS), optional
    Column("connection_id", Text, ForeignKey("connections.connection_id", ondelete="RESTRICT")),
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    CheckConstraint("platform IN ('ios', 'android')", name="ck_apps_platform"),
    CheckConstraint(
        "(platform = 'ios' AND bundle_id IS NOT NULL AND package_name IS NULL)"
        " OR (platform = 'android' AND package_name IS NOT NULL AND bundle_id IS NULL"
        " AND apple_adam_id IS NULL)",
        name="ck_apps_store_key",
    ),
    Index("ix_apps_project_id", "project_id"),
    Index("ux_apps_bundle_id", "bundle_id", unique=True, sqlite_where=text("bundle_id IS NOT NULL")),
    Index("ux_apps_package_name", "package_name", unique=True, sqlite_where=text("package_name IS NOT NULL")),
    Index(
        "ux_apps_apple_adam_id", "apple_adam_id", unique=True, sqlite_where=text("apple_adam_id IS NOT NULL")
    ),
)

# --- project repos (revision 0012, P8.01) ----------------------------------------------------------------
# A project's GitHub repositories (app, backend, shared package), each read through one account-level GitHub
# connection (a fine-grained PAT); ``paths`` lists monorepo subpaths (JSON list, empty = the whole repo).
# The writer copies the rows into core.project_repos on every warehouse run.

project_repos = Table(
    "project_repos",
    metadata,
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), primary_key=True),
    Column("repo", Text, primary_key=True),  # owner/name as GitHub reports it
    Column(
        "connection_id", Text, ForeignKey("connections.connection_id", ondelete="RESTRICT"), nullable=False
    ),
    Column("default_branch", Text, nullable=False),
    Column("paths", Text, nullable=False),  # JSON list of repo-relative POSIX paths
    Column("role", Text, nullable=False),  # app / backend / shared
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    CheckConstraint("role IN ('app', 'backend', 'shared')", name="ck_project_repos_role"),
    Index("ix_project_repos_connection_id", "connection_id"),
)

# --- part names (revision 0020, P13.26) -------------------------------------------------------------------
# The name (and a short detail such as the currency) the source reported for a part the last discovery of a
# connection found, e.g. the Google Ads account "Snap Notes Ads" for customer 1234567890. The panel shows
# it next to the ID; it is source text and untrusted (S-08), never a credential (U-08).

part_names = Table(
    "part_names",
    metadata,
    Column(
        "connection_id", Text, ForeignKey("connections.connection_id", ondelete="RESTRICT"), primary_key=True
    ),
    Column("selector_type", Text, primary_key=True),
    Column("selector_value", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("detail", Text),
    Column("updated_at", Text, nullable=False),  # ISO 8601 UTC
)

# --- SKAN conversion value schemas (revision 0019, P6.11) -------------------------------------------------
# A conversion value schema the user entered in the panel for one iOS app of a project: what each fine or
# coarse value of a postback window meant from ``valid_from`` on (until the app's next entered version).
# ``entries`` is a JSON list of {postback_window, fine_value, coarse_value, meaning}. The writer copies the
# rows into core.user_cv_schemas on every warehouse run; hist.conversion_value_schemas versions them.

cv_schemas = Table(
    "cv_schemas",
    metadata,
    Column("schema_id", Text, primary_key=True),
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), nullable=False),
    Column("app_id", Text, ForeignKey("apps.app_id", ondelete="RESTRICT"), nullable=False),
    Column("valid_from", Text, nullable=False),  # ISO 8601 UTC
    Column("entries", Text, nullable=False),  # JSON list
    Column("note", Text),  # the user's own label, untrusted text
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    Index("ux_cv_schemas_app_valid_from", "app_id", "valid_from", unique=True),
    Index("ix_cv_schemas_project_id", "project_id"),
)

# --- repo sync (revision 0013, P8.02) ------------------------------------------------------------------
# One row per local shallow clone under <data>/repos/<owner>/<name> (keyed by the canonical owner/name, so
# projects that bind the same repository share one clone): its history depth for repo_log and the outcome
# of the last sync. Error text comes from git and is untrusted (S-08).

repo_syncs = Table(
    "repo_syncs",
    metadata,
    Column("repo", Text, primary_key=True),  # owner/name as GitHub reports it
    Column("log_depth", Integer, nullable=False, server_default=text("500")),  # commits kept for repo_log
    Column("status", Text, nullable=False, server_default=text("'never'")),  # never / ok / failed
    Column("connection_id", Text),  # the GitHub connection whose token the last sync used
    Column("branch", Text),  # the default branch checked out
    Column("head_commit", Text),  # the commit checked out by the last successful sync
    Column("commits", Integer),  # commits of history the clone holds after the last successful sync
    Column("synced_at", Text),  # ISO 8601 UTC of the last successful sync
    Column("attempted_at", Text),  # ISO 8601 UTC of the last attempt
    Column("error", Text),  # the last failure (git output, redacted); NULL after a success
    CheckConstraint("status IN ('never', 'ok', 'failed')", name="ck_repo_syncs_status"),
    CheckConstraint("log_depth BETWEEN 1 AND 10000", name="ck_repo_syncs_log_depth"),
)

# --- connection streams (revision 0010, P2.05) ----------------------------------------------------------
# What the owner changed on the Connections page for one stream of one connection: switched off, or pulled
# less often than the connector declares. No row = the declaration applies (on, declared schedule).

connection_streams = Table(
    "connection_streams",
    metadata,
    Column(
        "connection_id", Text, ForeignKey("connections.connection_id", ondelete="RESTRICT"), primary_key=True
    ),
    Column("stream", Text, primary_key=True),
    Column("enabled", Integer, nullable=False),  # 1 = pulled, 0 = switched off
    Column("every_seconds", Integer),  # schedule override; NULL = the declared ``schedule.every``
    Column("updated_at", Text, nullable=False),  # ISO 8601 UTC
    # a "Needs attention" hold after a permanent error (revision 0025, P11.39); NULL = not held
    Column("hold_kind", Text),  # the job's error_kind
    Column("hold_reason", Text),  # redacted (S-01), untrusted source text (S-08)
    Column("held_at", Text),  # ISO 8601 UTC
    Column("hold_basis", Text),  # JSON: what the hold was decided against; a change releases it
    CheckConstraint("enabled IN (0, 1)", name="ck_connection_streams_enabled_bool"),
    CheckConstraint(
        "every_seconds IS NULL OR every_seconds > 0", name="ck_connection_streams_every_positive"
    ),
)

# --- source_query_ga4 (revision 0011, P5.02) -----------------------------------------------------------
# Agent-defined GA4 reports a project ran or saved (optionally on the daily schedule) and the GA4 quota tokens
# the tool spent per property, from each answer's ``propertyQuota`` (its own budget per Pacific day and hour).

ga4_saved_reports = Table(
    "ga4_saved_reports",
    metadata,
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), primary_key=True),
    Column("property_id", Text, primary_key=True),
    Column("report_def_id", Text, primary_key=True),  # agent_<digest of the definition>
    Column("kind", Text, nullable=False),  # report / funnel
    Column("title", Text, nullable=False),
    Column("definition_json", Text, nullable=False),  # canonical JSON (mia.connectors.ga4.custom)
    Column("scheduled", Integer, nullable=False),  # 1 = pulled with the agent_reports stream
    Column("created_by", Text),  # MCP token ID (never the token)
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    Column("updated_at", Text, nullable=False),  # ISO 8601 UTC
    CheckConstraint("kind IN ('report', 'funnel')", name="ck_ga4_saved_reports_kind"),
    CheckConstraint("scheduled IN (0, 1)", name="ck_ga4_saved_reports_scheduled_bool"),
    # revision 0031 (P14.24): 1 = saved by the project, 0 = only run (every run is recorded)
    Column("saved", Integer, nullable=False, server_default=text("1")),
)

ga4_tool_usage = Table(
    "ga4_tool_usage",
    metadata,
    Column("usage_id", Integer, primary_key=True, autoincrement=True),
    Column("property_id", Text, nullable=False),
    Column("used_at", Text, nullable=False),  # ISO 8601 UTC
    Column("tokens", Integer, nullable=False),  # propertyQuota.tokensPerDay.consumed of one answer
    CheckConstraint("tokens >= 0", name="ck_ga4_tool_usage_tokens"),
    Index("ix_ga4_tool_usage_property", "property_id", "used_at"),
)

# --- published generations (revision 0004, P1.09, T-01) ------------------------------------------------
# The writer publishes a read-only copy of mia.duckdb as published/gen-<n>.duckdb and switches the pointer
# in one transaction; the query worker opens only the generation the pointer names (ADR-0022, ADR-0025).

generations = Table(
    "generations",
    metadata,
    Column("n", Integer, primary_key=True, autoincrement=False),
    Column("file", Text, nullable=False),  # file name under <data dir>/published
    Column("size_bytes", Integer, nullable=False),
    Column("published_at", Text, nullable=False),  # ISO 8601 UTC
    Column("pruned_at", Text),  # ISO 8601 UTC; set when the file is deleted
)

current_generation = Table(
    "current_generation",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("n", Integer, ForeignKey("generations.n", ondelete="RESTRICT"), nullable=False),
    Column("switched_at", Text, nullable=False),  # ISO 8601 UTC
    CheckConstraint("id = 1", name="ck_current_generation_single_row"),
)

# --- MCP bearer tokens (revision 0005, P3.02, S-03) ----------------------------------------------------
# Only the SHA-256 of a token is stored; the token itself is shown once at creation (U-08). A token is
# either for all projects (incl. portfolio scope) or restricted to the projects in mcp_token_projects.
# Since revision 0006 a token may also be limited to some tables and refused the user-level tables (S-10).

mcp_tokens = Table(
    "mcp_tokens",
    metadata,
    Column("token_id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("token_hash", Text, nullable=False),  # hex SHA-256 of the token
    Column("scopes", Text, nullable=False),  # JSON list, subset of mia.mcp.tokens.SCOPES
    Column("all_projects", Integer, nullable=False),  # 1 = all projects (portfolio included), 0 = restricted
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    Column("revoked_at", Text),  # ISO 8601 UTC; set once, a revoked token never authenticates again
    # revision 0006 (P3.09, S-10): table allowlist (JSON list; NULL = every table) and user-level switch
    Column("tables", Text),
    Column("user_level_tables", Integer, nullable=False, server_default=text("1")),
    # revision 0041 (P21.03, ADR-0058): expiry (ISO 8601 UTC; NULL = never), kind (token or helper) and the
    # setup principal flag of a helper token minted while setup is open
    Column("expires_at", Text),
    Column("kind", Text, nullable=False, server_default=text("'token'")),
    Column("setup_principal", Integer, nullable=False, server_default=text("0")),
    CheckConstraint("all_projects IN (0, 1)", name="ck_mcp_tokens_all_projects_bool"),
    Index("ux_mcp_tokens_token_hash", "token_hash", unique=True),
)

mcp_token_projects = Table(
    "mcp_token_projects",
    metadata,
    Column("token_id", Text, ForeignKey("mcp_tokens.token_id", ondelete="RESTRICT"), primary_key=True),
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), primary_key=True),
)

mcp_calls = Table(
    "mcp_calls",
    metadata,
    # revision 0007 (P3.12): the MCP audit, one row per tool call; no field holds a secret
    Column("call_id", Integer, primary_key=True, autoincrement=True),
    Column("called_at", Text, nullable=False),  # ISO 8601 UTC, when the call arrived
    Column("token_id", Text),  # the token ID (never the token); NULL when the call had no token
    Column("tool", Text, nullable=False),
    Column("arguments", Text, nullable=False),  # JSON summary of the arguments, the full SQL text included
    Column("duration_ms", Integer, nullable=False),
    Column("row_count", Integer),  # rows returned on a result page; NULL for other results
    Column("error", Text),  # the error the agent saw; NULL on success
    # revision 0044 (P24.03, X-23): the call's validated ``project`` argument; NULL = none or project unknown
    Column("project_id", Text),
    Index("ix_mcp_calls_token_id", "token_id", "call_id"),
)

# --- panel auth (revision 0008, P2.02, S-06) -----------------------------------------------------------
# One admin row. The TOTP secret lives in the vault (record ``panel.totp``), never in this table.

panel_admin = Table(
    "panel_admin",
    metadata,
    Column("admin_id", Integer, primary_key=True),  # always 1: the panel has a single user
    Column("password_hash", Text, nullable=False),  # argon2id PHC string
    Column("totp_enabled", Integer, nullable=False),  # 1 = a TOTP code is required at login
    Column("totp_last_step", Integer),  # the last accepted TOTP time step; a code is never accepted twice
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    Column("updated_at", Text, nullable=False),  # ISO 8601 UTC
    CheckConstraint("admin_id = 1", name="ck_panel_admin_single"),
    CheckConstraint("totp_enabled IN (0, 1)", name="ck_panel_admin_totp_bool"),
)

panel_sessions = Table(
    "panel_sessions",
    metadata,
    Column("session_id", Text, primary_key=True),  # public ID for listing and revoking; not the cookie
    Column("token_hash", Text, nullable=False),  # hex SHA-256 of the cookie value
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    Column("last_seen_at", Text, nullable=False),  # ISO 8601 UTC; idle expiry counts from here
    Column("expires_at", Text, nullable=False),  # ISO 8601 UTC; absolute expiry
    Column("revoked_at", Text),  # ISO 8601 UTC; set once, a revoked session never authenticates again
    Column("user_agent", Text),  # shown in the session list (truncated)
    Index("ux_panel_sessions_token_hash", "token_hash", unique=True),
)

# --- write proposals (revision 0014, P9.01, U-02, S-05) --------------------------------------------------
# A proposal is one agent plan: one or more actions on ad entities of one project, each approved or rejected
# separately in the panel. Every action keeps its payload (params, the live state read at proposal time, the
# expected state after it and its inverse) unchanged for life; only ``status`` moves along the state machine
# (mia.actions.state_machine), and every move is one row of the append-only ``action_events`` log. Triggers
# refuse deleting a proposal or an action, changing an action's payload and changing or deleting an event.

ACTION_STATUSES = (
    "pending_approval",
    "approved",
    "dispatching",
    "applied",
    "failed",
    "partially_applied",
    "unknown",
    "reconciled_applied",
    "reconciled_failed",
    "reconciled_partially_applied",
    "stale",
    "expired",
    "rejected",
    "cancelled",
    "manual_required",
)

action_proposals = Table(
    "action_proposals",
    metadata,
    Column("proposal_id", Text, primary_key=True),
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), nullable=False),
    Column("token_id", Text, nullable=False),  # the MCP token that proposed it
    Column("idempotency_key", Text),  # the agent's key: the same key returns the same proposal
    Column("rationale", Text, nullable=False),  # agent text, shown as plain text below the diff (S-08)
    Column("evidence", Text, nullable=False),  # JSON: evidence queries and their result snapshots
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    Column("expires_at", Text, nullable=False),  # ISO 8601 UTC; pending actions expire then
    Index("ix_action_proposals_project_id", "project_id", "created_at"),
    Index(
        "ux_action_proposals_idempotency",
        "token_id",
        "project_id",
        "idempotency_key",
        unique=True,
        sqlite_where=text("idempotency_key IS NOT NULL"),
    ),
)

proposal_actions = Table(
    "proposal_actions",
    metadata,
    Column("action_id", Text, primary_key=True),
    Column(
        "proposal_id", Text, ForeignKey("action_proposals.proposal_id", ondelete="RESTRICT"), nullable=False
    ),
    Column("seq", Integer, nullable=False),  # position in the plan, from 1
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), nullable=False),
    Column(
        "connection_id", Text, ForeignKey("connections.connection_id", ondelete="RESTRICT"), nullable=False
    ),
    Column("source", Text, nullable=False),  # connector id: google_ads / meta_ads / apple_ads / tiktok_ads
    Column("entity", Text, nullable=False),  # <kind>/<id> as the connector's live_get takes it
    Column("entity_kind", Text, nullable=False),
    Column("campaign_id", Text, nullable=False),  # the campaign whose project binding was checked (U-09)
    Column("action_type", Text, nullable=False),  # set_status / set_daily_budget / ... (action catalog)
    Column("params", Text, nullable=False),  # JSON
    Column("before_state", Text, nullable=False),  # JSON: the touched live fields at proposal time
    Column("after_state", Text, nullable=False),  # JSON: the expected values after the action
    Column("inverse", Text, nullable=False),  # JSON: {action_type, params} restoring before_state
    Column("warnings", Text, nullable=False),  # JSON list of platform warnings
    Column("live_read_at", Text, nullable=False),  # ISO 8601 UTC of the live read
    Column("payload_digest", Text, nullable=False),  # hex SHA-256 the approval is bound to (P9.03)
    Column("status", Text, nullable=False),
    Column("updated_at", Text, nullable=False),  # ISO 8601 UTC of the last status change
    # revision 0015 (P9.02): the guardrail checks at proposal time (JSON list), the daily budget increase
    # the action reserves against its account limit (decimal text) in ``budget_currency``, and whether its
    # approval needs re-authentication; fixed like the payload.
    Column("guardrails", Text, nullable=False, server_default="[]"),
    Column("budget_increase", Text),
    Column("budget_currency", Text),
    Column("reauth_required", Integer, nullable=False, server_default="0"),
    CheckConstraint(
        "status IN (" + ", ".join(f"'{s}'" for s in ACTION_STATUSES) + ")", name="ck_proposal_actions_status"
    ),
    UniqueConstraint("proposal_id", "seq", name="uq_proposal_actions_seq"),
    Index("ix_proposal_actions_entity", "source", "connection_id", "entity", "status"),
    Index("ix_proposal_actions_status", "project_id", "status"),
)

action_events = Table(
    "action_events",
    metadata,
    Column("event_id", Integer, primary_key=True, autoincrement=True),
    Column("action_id", Text, ForeignKey("proposal_actions.action_id", ondelete="RESTRICT"), nullable=False),
    Column("at", Text, nullable=False),  # ISO 8601 UTC
    Column("from_status", Text),  # NULL for the proposal itself
    Column("to_status", Text, nullable=False),
    Column("actor", Text, nullable=False),  # token:<id> / panel:<session> / system
    Column("detail", Text),
    Column("reason_code", Text),  # a rejection's code (P24.12, revision 0043); NULL otherwise
    # the values read back after a send, a reconciliation or a manual check (P24.28, revision 0045): JSON
    # {read_at, fields:[{field, expected, live, held}]}; NULL otherwise
    Column("read_back", Text),
    Index("ix_action_events_action_id", "action_id", "event_id"),
)

# --- live entity reads (revision 0032, P9.18) --------------------------------------------------------------
# Every live read ``live_entity_get`` served: one entity's values from the ad platform's API, after its
# campaign was checked to belong to the project (U-09). The writer copies them into ``hist.live_entity_reads``
# (``mia.warehouse.live_reads``); deleting the project deletes its rows (KR9). No token or credential (U-08).

live_entity_reads = Table(
    "live_entity_reads",
    metadata,
    Column("read_id", Text, primary_key=True),
    Column("project_id", Text, nullable=False),
    Column("connection_id", Text, nullable=False),
    Column("source", Text, nullable=False),  # connector id: google_ads / meta_ads / apple_ads / tiktok_ads
    Column("entity_kind", Text, nullable=False),  # campaign / ad_group / adset / adgroup / ad / keyword
    Column("entity_id", Text, nullable=False),
    Column("campaign_id", Text, nullable=False),  # the campaign whose project binding was checked (U-09)
    Column("fields", Text, nullable=False),  # JSON: the values the platform returned
    Column("read_at", Text, nullable=False),  # ISO 8601 UTC of the live read
    Index("ix_live_entity_reads_project_id", "project_id", "read_at"),
)

# --- project deletion (revision 0021, P12.17) --------------------------------------------------------------
# Names the project ``ProjectStore.delete_project`` is removing, inside that one transaction only: the
# triggers that keep proposals, actions, events, approvals and dispatch intents immutable let a row go only
# while its project is named here. Outside that transaction the table is empty.

project_deletions = Table(
    "project_deletions",
    metadata,
    Column("project_id", Text, primary_key=True),
)

# --- lake accounts of connections and of deleted projects (revision 0023, KARAR review r1, KR9) ----------
# ``connection_lake_accounts``: the lake accounts each connection's pulls wrote (the app's pull handler).
# ``deleted_lake_accounts``: accounts of a deleted project's own connections that no remaining connection
# pulls or binds; the warehouse leaves their pulls up to ``deleted_at`` out of ``raw`` (raw files stay, U-04).

connection_lake_accounts = Table(
    "connection_lake_accounts",
    metadata,
    Column("connection_id", Text, primary_key=True),
    Column("source", Text, primary_key=True),
    Column("account_id", Text, primary_key=True),
)

deleted_lake_accounts = Table(
    "deleted_lake_accounts",
    metadata,
    Column("source", Text, primary_key=True),
    Column("account_id", Text, primary_key=True),
    Column("deleted_at", Text, primary_key=True),  # ISO 8601 UTC with microseconds
)

# --- write usage of deleted projects (revision 0022, KARAR review r1, S-05) -------------------------------
# What a deleted project's actions still hold against the installation-wide write guardrails: applied
# actions of the last 24 hours (counted from their application) and open manual steps (counted from the
# deletion). ``mia.actions.guardrails.reservation`` counts them; no project id is kept.

write_usage = Table(
    "write_usage",
    metadata,
    Column("action_id", Text, primary_key=True),
    Column("connection_id", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("entity", Text, nullable=False),
    Column("action_type", Text, nullable=False),
    Column("budget_increase", Text),  # decimal text, like proposal_actions.budget_increase
    Column("budget_currency", Text),
    Column("counted_from", Text, nullable=False),  # ISO 8601 UTC
    Index("ix_write_usage_counted_from", "counted_from"),
)

# --- write guardrails (revision 0015, P9.02, S-05) --------------------------------------------------------
# The master switch, enablement and numeric limits are ``settings`` keys ``writes.*``
# (mia.actions.guardrails).
# Per-entity daily budget ceilings (scope ``entity``) and per-account daily increase limits (scope
# ``account``, entity '') live here; every guardrail setting change is one append-only event.

write_budget_limits = Table(
    "write_budget_limits",
    metadata,
    Column(
        "connection_id",
        Text,
        ForeignKey("connections.connection_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("scope", Text, primary_key=True),  # entity | account
    Column("entity", Text, primary_key=True),  # <kind>/<id>; '' for the account limit
    Column("amount", Text, nullable=False),  # decimal text in whole currency units
    Column("currency", Text, nullable=False),  # ISO 4217
    Column("updated_at", Text, nullable=False),  # ISO 8601 UTC
    CheckConstraint("scope IN ('entity', 'account')", name="ck_write_budget_limits_scope"),
    CheckConstraint("(scope = 'account') = (entity = '')", name="ck_write_budget_limits_entity"),
)

write_setting_events = Table(
    "write_setting_events",
    metadata,
    Column("event_id", Integer, primary_key=True, autoincrement=True),
    Column("at", Text, nullable=False),  # ISO 8601 UTC
    Column("actor", Text, nullable=False),  # panel:<session> / cli / system
    Column("setting", Text, nullable=False),  # e.g. writes.master_switch, budget_ceiling:<conn>:<entity>
    Column("value", Text, nullable=False),  # JSON of the new value (null = cleared)
)

# --- approvals and dispatch intents (revision 0016, P9.03, U-02, S-05) -----------------------------------
# One HMAC-signed, single-use approval per action, bound to its payload digest; only ``consumed_at`` is set,
# once. The dispatch intent is written before the platform API is called; while ``released_at`` is NULL it
# is the entity's lock (one unreleased dispatch per entity). Triggers refuse deleting either and any other
# change.

action_approvals = Table(
    "action_approvals",
    metadata,
    Column("approval_id", Text, primary_key=True),
    Column(
        "action_id",
        Text,
        ForeignKey("proposal_actions.action_id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    ),
    Column("payload_digest", Text, nullable=False),  # the action's digest the approval is bound to
    Column("session_id", Text, nullable=False),  # the panel session that approved it
    Column("approved_at", Text, nullable=False),  # ISO 8601 UTC
    Column("reauthenticated", Integer, nullable=False),  # 1 = password or TOTP confirmed for this approval
    Column("signature", Text, nullable=False),  # hex HMAC-SHA256 over the fields above
    Column("consumed_at", Text),  # ISO 8601 UTC of the one execution it allowed
)

action_dispatches = Table(
    "action_dispatches",
    metadata,
    Column(
        "action_id", Text, ForeignKey("proposal_actions.action_id", ondelete="RESTRICT"), primary_key=True
    ),
    Column(
        "approval_id", Text, ForeignKey("action_approvals.approval_id", ondelete="RESTRICT"), nullable=False
    ),
    Column("source", Text, nullable=False),
    Column("connection_id", Text, nullable=False),
    Column("entity", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),  # sent to platforms that support one
    Column("intent_at", Text, nullable=False),  # ISO 8601 UTC, written before the API call
    Column("released_at", Text),  # ISO 8601 UTC once the outcome is known; NULL = the entity is locked
    Column("outcome", Text),  # the action's status when released
    Index(
        "ux_action_dispatches_entity_lock",
        "source",
        "connection_id",
        "entity",
        unique=True,
        sqlite_where=text("released_at IS NULL"),
    ),
)

# --- OAuth 2.1 authorization server (revision 0017, P10.01, S-03) ---------------------------------------
# Only SHA-256 hashes of codes and tokens are stored (U-08). A code is single-use; a grant is what the owner
# allowed one client; a replayed code or rotated refresh token revokes the grant.

oauth_grants = Table(
    "oauth_grants",
    metadata,
    Column("grant_id", Text, primary_key=True),
    Column("client_id", Text, nullable=False),
    Column("scopes", Text, nullable=False),  # JSON list, subset of mia.mcp.tokens.SCOPES
    Column("resource", Text, nullable=False),  # RFC 8707 resource the tokens are bound to
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    Column("revoked_at", Text),  # ISO 8601 UTC; a revoked grant's tokens never authenticate again
    # revision 0035 (P17.23, U-09): 1 = every project (portfolio included), 0 = oauth_grant_projects only
    Column("all_projects", Integer, nullable=False, server_default=text("1")),
)

oauth_grant_projects = Table(
    "oauth_grant_projects",
    metadata,
    Column("grant_id", Text, ForeignKey("oauth_grants.grant_id", ondelete="RESTRICT"), primary_key=True),
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), primary_key=True),
)

oauth_codes = Table(
    "oauth_codes",
    metadata,
    Column("code_hash", Text, primary_key=True),  # hex SHA-256 of the authorization code
    Column("client_id", Text, nullable=False),
    Column("redirect_uri", Text, nullable=False),
    Column("code_challenge", Text, nullable=False),  # PKCE S256 challenge
    Column("scopes", Text, nullable=False),  # JSON list
    Column("resource", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
    Column("used_at", Text),  # set once, on the exchange
    Column("grant_id", Text, ForeignKey("oauth_grants.grant_id", ondelete="RESTRICT")),
    # revision 0035 (P17.23): the projects chosen on the consent page, JSON list; NULL = every project
    Column("projects", Text),
)

oauth_tokens = Table(
    "oauth_tokens",
    metadata,
    Column("token_hash", Text, primary_key=True),  # hex SHA-256 of the access or refresh token
    Column("grant_id", Text, ForeignKey("oauth_grants.grant_id", ondelete="RESTRICT"), nullable=False),
    Column("kind", Text, nullable=False),  # access / refresh
    Column("created_at", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
    Column("used_at", Text),  # a refresh token's rotation time; reuse after it revokes the grant
    CheckConstraint("kind IN ('access', 'refresh')", name="ck_oauth_tokens_kind"),
    Index("ix_oauth_tokens_grant_id", "grant_id"),
)

# Revision 0018 (P10.02): clients registered in the panel or, when the opt-in DCR endpoint is on, through RFC
# 7591. A CIMD client (an https client_id) is never stored. Only the SHA-256 of a client secret (U-08).

oauth_clients = Table(
    "oauth_clients",
    metadata,
    Column("client_id", Text, primary_key=True),
    Column("kind", Text, nullable=False),  # registered / dynamic
    Column("name", Text, nullable=False),
    Column("redirect_uris", Text, nullable=False),  # JSON list, exact match
    Column("secret_hash", Text),  # NULL = public client (PKCE only)
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    Column("revoked_at", Text),  # ISO 8601 UTC; a revoked client's grants are revoked with it
    CheckConstraint("kind IN ('registered', 'dynamic')", name="ck_oauth_clients_kind"),
)

# --- single-use human links (revision 0034, P16.08, U-08, S-01) -----------------------------------------
# Every link MIA sends a human: credential entry, OAuth sign-in, admin setup, token reveal, action review and
# irreversible-operation confirm (mia.state.human_links). Only the SHA-256 of the clear ID is stored; a vault
# record sealed for a link is ``human_link.<link_hash>`` and goes when the expired link is swept.

HUMAN_LINK_PURPOSES = ("credential", "oauth", "admin_setup", "token_reveal", "review", "confirm")
HUMAN_LINK_OUTCOMES = (
    "pending",
    "saved_and_tested",
    "saved_test_failed",
    "approved_and_applied",
    "rejected",
    "failed",
    "done",
    "expired",
)

human_links = Table(
    "human_links",
    metadata,
    Column("link_hash", Text, primary_key=True),  # hex SHA-256 of the random 256-bit clear ID
    Column("purpose", Text, nullable=False),  # one of HUMAN_LINK_PURPOSES
    Column("subject", Text),  # connection, action, token or operation ID; NULL for admin setup
    Column("payload_digest", Text),  # review and confirm: the digest; credential: WRITE_KEY_MARK (P17.10)
    Column("principal", Text, nullable=False),  # token ID, OAuth grant or ``setup`` that asked for it
    Column("project_id", Text),  # NULL for installation-wide links
    Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    Column("expires_at", Text, nullable=False),  # ISO 8601 UTC; 15 minutes, 60 for admin_setup
    Column("used_at", Text),  # ISO 8601 UTC; set once, by the compare-and-set of ``consume``
    Column("outcome", Text, nullable=False, server_default=text("'pending'")),  # one of HUMAN_LINK_OUTCOMES
    Column("outcome_reason", Text),  # redacted; untrusted source text when a test failed
    # 1: sent by URL elicitation (revision 0040, P16.26), so a client without URL mode never received it
    Column("elicited", Integer, nullable=False, server_default=text("0")),
    # the first link of the step a printed replacement link stands in for (revision 0042, P16 review r1);
    # NULL for a link that replaces none, so independent requests with the same binding stay apart
    Column("replaces", Text),
    CheckConstraint(
        "purpose IN ('credential', 'oauth', 'admin_setup', 'token_reveal', 'review', 'confirm')",
        name="ck_human_links_purpose",
    ),
    CheckConstraint(
        "outcome IN ('pending', 'saved_and_tested', 'saved_test_failed', 'approved_and_applied', "
        "'rejected', 'failed', 'done', 'expired')",
        name="ck_human_links_outcome",
    ),
    Index("ix_human_links_expires_at", "expires_at"),
)

# --- project memory (revision 0036, P18.03, ADR-0050) ------------------------------------------------------
# ``memory_notes`` holds the current state of each note; ``memory_revisions`` one full snapshot per write,
# append-only by trigger (UPDATE and DELETE pass only while the project is named in ``project_deletions`` or
# the note in ``memory_note_deletions``); ``memory_proposals`` the writes held for review (ADR-0052). The
# FTS5 external-content table ``memory_fts`` (title, summary, body; rowid = ``note_id``) is not modelled here:
# ``mia.memory.store`` keeps it with raw SQL in the write's own transaction.

MEMORY_AUTHOR_KINDS = ("agent", "owner", "import", "system")
MEMORY_ACTIONS = ("create", "update", "archive", "restore", "revert", "delete")


def _memory_snapshot() -> list[Column]:  # type: ignore[type-arg]
    """The note fields every revision and proposal carries in full."""
    return [
        Column("kind", Text, nullable=False),  # hub kind, ``topic`` or ``runlog`` (P18.04)
        Column("title", Text, nullable=False),
        Column("summary", Text, nullable=False),  # one line: the note's index line
        Column("body", Text, nullable=False),  # Markdown
        Column("status", Text, nullable=False),  # active / archived
        Column("verified_at", Text),  # ISO 8601 UTC
        Column("review_by", Text),  # ISO date
        Column("as_of", Text),  # ISO date the facts describe
        Column("supersedes", Text),  # slug
        Column("links", Text, nullable=False),  # JSON list of linked slugs
    ]


def _memory_author() -> list[Column]:  # type: ignore[type-arg]
    return [
        Column("author_kind", Text, nullable=False),  # one of MEMORY_AUTHOR_KINDS
        Column("actor", Text),  # token ID, OAuth client or panel session
        Column("client_name", Text),  # self-reported MCP client name, at most 64 bytes, served escaped
        Column("reason", Text),  # required for agents
        Column("sources", Text, nullable=False),  # JSON list: conversation, sql:<id>, repo:..., panel ...
        Column("created_at", Text, nullable=False),  # ISO 8601 UTC
    ]


_MEMORY_AUTHOR_CHECK = "author_kind IN ('agent', 'owner', 'import', 'system')"
_MEMORY_ACTION_CHECK = "action IN ('create', 'update', 'archive', 'restore', 'revert', 'delete')"

memory_notes = Table(
    "memory_notes",
    metadata,
    Column("note_id", Integer, primary_key=True),  # rowid of the full-text index
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), nullable=False),
    Column("slug", Text, nullable=False),
    *_memory_snapshot(),
    Column("confirmed_revision", Integer),  # the revision a person confirmed, or NULL
    Column("current_revision", Integer, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    UniqueConstraint("project_id", "slug", name="uq_memory_notes_project_slug"),
    CheckConstraint("status IN ('active', 'archived')", name="ck_memory_notes_status"),
)

memory_revisions = Table(
    "memory_revisions",
    metadata,
    Column("revision_id", Integer, primary_key=True),
    Column("note_id", Integer, ForeignKey("memory_notes.note_id", ondelete="RESTRICT"), nullable=False),
    Column("project_id", Text, nullable=False),
    Column("slug", Text, nullable=False),
    Column("revision", Integer, nullable=False),  # 1, 2, 3 ... per note
    Column("base_revision", Integer),  # the revision the writer read; NULL on create
    Column("action", Text, nullable=False),  # one of MEMORY_ACTIONS
    Column("reverted_from", Integer),  # revert: the revision whose snapshot was copied
    *_memory_snapshot(),
    *_memory_author(),
    UniqueConstraint("note_id", "revision", name="uq_memory_revisions_note_revision"),
    CheckConstraint(_MEMORY_AUTHOR_CHECK, name="ck_memory_revisions_author_kind"),
    CheckConstraint(_MEMORY_ACTION_CHECK, name="ck_memory_revisions_action"),
    CheckConstraint(
        "author_kind <> 'agent' OR (reason IS NOT NULL AND reason <> '')",
        name="ck_memory_revisions_agent_reason",
    ),
    Index("ix_memory_revisions_project_id", "project_id", "created_at"),
)

memory_proposals = Table(
    "memory_proposals",
    metadata,
    Column("proposal_id", Text, primary_key=True),
    Column("project_id", Text, ForeignKey("projects.project_id", ondelete="RESTRICT"), nullable=False),
    Column("slug", Text, nullable=False),
    Column("note_id", Integer),  # NULL when the held write creates the note
    Column("base_revision", Integer),
    Column("action", Text, nullable=False),
    Column("reverted_from", Integer),
    *_memory_snapshot(),
    *_memory_author(),
    Column("proposal_status", Text, nullable=False),  # pending / approved / rejected
    Column("decided_at", Text),  # ISO 8601 UTC of the panel decision
    Column("decided_by", Text),  # panel session
    Column("decision_note", Text),
    Column("distinct_from", Text),  # JSON list of a held create's distinct_from; NULL = none (0038)
    Column("rotated", Text),  # JSON list of the runlog entries a held append rotated out; NULL = none (0039)
    Column("decision_code", Text),  # a rejection's code (P24.12, revision 0043); NULL otherwise
    CheckConstraint(_MEMORY_AUTHOR_CHECK, name="ck_memory_proposals_author_kind"),
    CheckConstraint(_MEMORY_ACTION_CHECK, name="ck_memory_proposals_action"),
    CheckConstraint(
        "proposal_status IN ('pending', 'approved', 'rejected')", name="ck_memory_proposals_status"
    ),
    Index("ix_memory_proposals_project_id", "project_id", "proposal_status", "created_at"),
)

memory_note_deletions = Table(
    "memory_note_deletions",
    metadata,
    Column("note_id", Integer, primary_key=True),
)
