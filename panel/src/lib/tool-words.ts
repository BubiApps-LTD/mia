// SPDX-License-Identifier: AGPL-3.0-only

// What an agent's MCP request did, in plain words (P24.08, J-18): the panel never prints a tool name.
// One entry per registered tool (docs/mcp/tool-schemas.md); `tool-words.test.ts` fails when a tool is
// added without its words. The words name the request, not its outcome: "Asked to apply…" stays a
// request; a change is applied only after the owner's approval in the panel (U-02).

export const TOOL_WORDS: Readonly<Record<string, string>> = {
  action_verify_manual: "Checked a change made by hand",
  actions_cancel: "Withdrew a suggested change",
  actions_capabilities: "Read which ad changes MIA supports",
  actions_get: "Read a suggested change",
  actions_list: "Listed suggested changes",
  actions_propose: "Suggested an ad change",
  actions_review_link: "Made a review page for a suggested change",
  actions_undo_propose: "Suggested undoing an ad change",
  activity_list: "Read the activity",
  app_add: "Added an app",
  app_remove: "Removed an app",
  app_update: "Changed an app",
  backup_create: "Started a backup",
  backups_list: "Listed backups",
  bindings_set: "Changed which sources a project uses",
  catalog_describe: "Read a table's description",
  catalog_list: "Listed the tables",
  connection_create: "Added a connection",
  connection_credential_link: "Made a key entry page",
  connection_disconnect: "Disconnected a source",
  connection_discover: "Looked up a source's accounts",
  connection_get: "Read a connection",
  connection_test: "Tested a connection",
  connection_update: "Changed a connection",
  connection_writes_disable: "Turned off ad account changes for a connection",
  connections_list: "Listed connections",
  cv_schema_add: "Added a conversion value schema",
  cv_schema_remove: "Removed a conversion value schema",
  cv_schemas_list: "Listed conversion value schemas",
  entity_history: "Read an item's change history",
  github_repos_list: "Listed GitHub repositories",
  guardrails_get: "Read the guardrails",
  guardrails_set: "Asked to change the guardrails",
  human_requests_list: "Listed open key and review pages",
  human_step_link: "Made a page for a step only you can do",
  lake_compact: "Compacted stored files",
  live_entity_get: "Read an item live from its source",
  logs_get: "Read the logs",
  mcp_bundle_get: "Downloaded the Claude Desktop extension",
  mcp_calls_list: "Read the request log",
  mcp_token_create: "Created an agent token",
  memory_archive: "Archived a note",
  memory_delete: "Deleted a note",
  memory_edit: "Edited a note",
  memory_export: "Exported the memory",
  memory_history: "Read a note's history",
  memory_import: "Imported notes",
  memory_index: "Listed the notes",
  memory_log: "Added to the run log",
  memory_read: "Read a note",
  memory_restore: "Restored a note",
  memory_revert: "Reverted a note",
  memory_search: "Searched the notes",
  memory_settings_get: "Read the memory settings",
  memory_settings_set: "Changed the memory settings",
  memory_write: "Wrote a note",
  mia_overview: "Read the overview",
  oauth_client_create: "Registered an app for sign-in",
  oauth_client_revoke: "Removed an app's sign-in",
  oauth_clients_list: "Listed apps with sign-in",
  oauth_dcr_set: "Changed whether apps may register themselves",
  oauth_grant_revoke: "Signed out a connected app",
  person_purge: "Erased a person's data",
  project_create: "Created a project",
  project_delete: "Deleted a project",
  project_overview: "Read a project",
  project_repo_add: "Added a repository to a project",
  project_repo_remove: "Removed a repository from a project",
  project_repo_update: "Changed a project's repository",
  project_resolve: "Looked up a project by name",
  project_update: "Changed a project",
  projects_list: "Listed projects",
  repo_list: "Listed a project's repositories",
  repo_log: "Read a repository's commits",
  repo_read: "Read a repository file",
  repo_read_deny_get: "Read the files agents cannot access",
  repo_read_deny_set: "Changed the files agents cannot access",
  repo_search: "Searched a repository",
  repo_tree: "Listed a repository's files",
  settings_get: "Read the settings",
  settings_set: "Changed a setting",
  setup_admin_link: "Made the admin setup page",
  setup_status: "Read the setup status",
  setup_step: "Did a setup step",
  source_query_ga4: "Ran a Google Analytics report",
  sources_catalog: "Listed the sources MIA supports",
  sql_page: "Read more query results",
  sql_query: "Ran a query",
  stream_history_retry: "Retried a history import",
  stream_set: "Changed a data feed",
  sync_request: "Asked for a sync",
  sync_status: "Read the sync status",
  system_doctor: "Read the system check",
  token_revoke: "Revoked an agent token",
  tokens_list: "Listed agent tokens",
  unassigned_assign: "Assigned items to a project",
  unassigned_list: "Listed items without a project",
  warehouse_rebuild: "Rebuilt the tables",
};

/** The plain words of one tool; an unknown name (untrusted, S-08) is "Another request", never echoed. */
export function toolWords(tool: string): string {
  return TOOL_WORDS[tool] ?? "Another request";
}

const IDENT = /(^|[^A-Za-z0-9_])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)(?=$|[^A-Za-z0-9_])/g;

/**
 * A server-built summary with every registered tool name in it replaced by its words, lower-cased after
 * the first word ("5 calls: sql_query, sync_status" → "5 requests: ran a query, read the sync status").
 * Other identifiers (a table, a project id) stay as they are: they name the data, not MIA's internals.
 */
export function plainSummary(summary: string): string {
  const counted = summary.replace(
    /^(\d+) (call|calls):/,
    (_, n: string, noun: string) => `${n} ${noun === "call" ? "request" : "requests"}:`,
  );
  return counted.replace(IDENT, (whole, lead: string, name: string) => {
    const words = TOOL_WORDS[name];
    if (words === undefined) return whole;
    const atStart = lead === "" && counted.startsWith(name);
    return lead + (atStart ? words : words.charAt(0).toLowerCase() + words.slice(1));
  });
}
