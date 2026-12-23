# SPDX-License-Identifier: AGPL-3.0-only

"""MCP tool registry and the U-02 tool-name check used by writes:guard.

The server (P3) registers every tool here; ``tools/list`` is built from this registry. Approval and
execution happen only in the panel, so no tool name may contain an approve/execute word
(docs/mcp/tools.md: ``actions_approve`` / ``actions_execute`` are deliberately absent).
"""

import re

TOOLS: tuple[str, ...] = (
    "mia_overview",
    "projects_list",
    "project_resolve",
    "project_overview",
    "catalog_list",
    "catalog_describe",
    "sql_query",
    "sql_page",
    "sync_status",
    "entity_history",
    "source_query_ga4",
    "sync_request",
    "repo_list",
    "repo_tree",
    "repo_search",
    "repo_read",
    "repo_log",
    "actions_capabilities",
    "actions_list",
    "actions_get",
    "live_entity_get",
    "actions_propose",
    "actions_cancel",
    "actions_undo_propose",
    "action_verify_manual",
    "actions_review_link",
    "connection_test",
    "connection_credential_link",
    "setup_status",
    "setup_step",
    "setup_admin_link",
    "human_step_link",
    "human_requests_list",
    "sources_catalog",
    "connections_list",
    "connection_get",
    "connection_create",
    "connection_update",
    "stream_set",
    "stream_history_retry",
    "connection_discover",
    "bindings_set",
    "connection_disconnect",
    "connection_writes_disable",
    "project_create",
    "project_update",
    "project_delete",
    "app_add",
    "app_update",
    "app_remove",
    "cv_schemas_list",
    "cv_schema_add",
    "cv_schema_remove",
    "github_repos_list",
    "project_repo_add",
    "project_repo_update",
    "project_repo_remove",
    "repo_read_deny_get",
    "repo_read_deny_set",
    "unassigned_list",
    "unassigned_assign",
    "settings_get",
    "settings_set",
    "logs_get",
    "mcp_calls_list",
    "activity_list",
    "tokens_list",
    "token_revoke",
    "mcp_bundle_get",
    "mcp_token_create",
    "oauth_clients_list",
    "oauth_client_create",
    "oauth_client_revoke",
    "oauth_grant_revoke",
    "oauth_dcr_set",
    "guardrails_get",
    "guardrails_set",
    "system_doctor",
    "backup_create",
    "backups_list",
    "warehouse_rebuild",
    "lake_compact",
    "person_purge",
    "memory_index",
    "memory_read",
    "memory_search",
    "memory_history",
    "memory_export",
    "memory_settings_get",
    "memory_settings_set",
    "memory_write",
    "memory_edit",
    "memory_log",
    "memory_archive",
    "memory_restore",
    "memory_revert",
    "memory_delete",
    "memory_import",
)
"""Registered tool names: the read tools (P3.07, ``mia.mcp.read_tools.READ_TOOLS``), ``source_query_ga4``
(P5.02, ``mia.mcp.ga4_tool``), ``sync_request`` (P8.02, ``mia.mcp.sync_tool``) and the repo tools (P8.03,
``mia.mcp.repo_tools.REPO_TOOLS``) and the proposal tools (P9.01, ``mia.mcp.action_tools.ACTIONS_TOOLS``,
with ``live_entity_get``, P9.18) and ``connection_test`` (P16.04, ``mia.mcp.connection_tools``) with
``connection_credential_link`` (P16.11) and the setup tools (P16.13, ``mia.mcp.setup_tools``, with
``setup_admin_link``, P16.15), ``human_step_link`` (P17.01), ``sources_catalog`` (P17.02) and
``connections_list`` with ``connection_get`` (P17.03), ``connection_create`` (P17.04) and
``connection_update`` with ``stream_set`` (P17.05), ``stream_history_retry`` (P17.06) and
``connection_discover`` with ``bindings_set`` (P17.07), ``connection_disconnect`` with
``connection_writes_disable`` (P17.09), ``project_create`` with ``project_update`` (P17.11) and
``project_delete`` (P17.12), ``app_add``, ``app_update`` and ``app_remove`` (P17.13) and the Repos tab
tools ``github_repos_list``, ``project_repo_add``, ``project_repo_update`` and ``project_repo_remove``
(P17.14, ``mia.mcp.repo_tools.REPO_ADMIN_TOOLS``) and the read deny list tools ``repo_read_deny_get`` and
``repo_read_deny_set`` (P17.15, ``mia.mcp.repo_tools.READ_DENY_TOOLS``) and the SKAN tab tools
``cv_schemas_list``, ``cv_schema_add`` and ``cv_schema_remove`` (P17.16,
``mia.mcp.project_tools.CV_SCHEMA_TOOLS``) and the Unassigned page tools ``unassigned_list`` and
``unassigned_assign`` (P17.17, ``mia.mcp.unassigned_tools.UNASSIGNED_TOOLS``) and the Settings page tools
``settings_get`` and ``settings_set`` (P17.18, ``mia.mcp.admin_tools.ADMIN_TOOLS``) and the logs and call
audit tools ``logs_get`` and ``mcp_calls_list`` (P17.19, ``mia.mcp.admin_tools.AUDIT_TOOLS``) and the
Agents page tools ``tokens_list``, ``token_revoke`` and ``mcp_bundle_get`` (P17.20,
``mia.mcp.admin_tools.TOKEN_TOOLS``, with ``mcp_token_create``, P17.21) and the OAuth tools
``oauth_clients_list``, ``oauth_client_create``, ``oauth_client_revoke``, ``oauth_grant_revoke`` and
``oauth_dcr_set`` (P17.22, ``mia.mcp.admin_tools.OAUTH_TOOLS``) and the Guardrails page tools
``guardrails_get`` and the tighten-only ``guardrails_set`` (P17.24, ``mia.mcp.action_tools.ACTIONS_TOOLS``)
and ``actions_undo_propose`` with ``action_verify_manual`` (P17.26, ``mia.mcp.action_tools.ACTIONS_TOOLS``,
with the review link ``actions_review_link``, P17.27)
and the installation tools ``system_doctor``, ``backup_create`` and ``backups_list`` (P17.28) with
``warehouse_rebuild`` and ``lake_compact`` (P17.29) and the erasure ``person_purge`` (P17.30,
``mia.mcp.admin_tools.OPS_TOOLS``) and the memory read tools ``memory_index``, ``memory_read``,
``memory_search`` and ``memory_history`` (P18.11) with ``memory_export`` (P19.06,
``mia.mcp.memory_tools.MEMORY_READ_TOOLS``) and the memory write tools ``memory_write``, ``memory_edit``,
``memory_log``, ``memory_archive``, ``memory_restore``, ``memory_revert`` and ``memory_delete`` (P18.13)
with ``memory_import`` (P19.07, ``mia.mcp.memory_write_tools.MEMORY_WRITE_TOOLS``) and the memory settings
tools ``memory_settings_get`` and ``memory_settings_set`` (P19.05,
``mia.mcp.memory_tools.MEMORY_SETTINGS_TOOLS``) and the Activity stream ``activity_list`` (P24.03,
``mia.mcp.admin_tools.ACTIVITY_TOOLS``, scope ``read``) and the open human requests
``human_requests_list`` (P24.10, ``mia.mcp.human_tools.HUMAN_TOOLS``, scope ``read``)."""

TOOL_SCOPES: dict[str, str] = {
    **dict.fromkeys(TOOLS, "read"),
    "sync_request": "sync",
    "connection_test": "sync",
    "connection_credential_link": "secrets",
    "setup_step": "configure",
    "setup_admin_link": "configure",
    "connection_create": "configure",
    "connection_update": "configure",
    "stream_set": "configure",
    "stream_history_retry": "sync",
    "connection_discover": "configure",
    "bindings_set": "configure",
    "connection_disconnect": "admin",
    "connection_writes_disable": "configure",
    "project_create": "configure",
    "project_update": "configure",
    "memory_settings_set": "configure",
    "project_delete": "admin",
    "app_add": "configure",
    "app_update": "configure",
    "app_remove": "configure",
    "cv_schema_add": "configure",
    "cv_schema_remove": "configure",
    "project_repo_add": "configure",
    "project_repo_update": "configure",
    "project_repo_remove": "configure",
    "repo_read_deny_set": "admin",
    "unassigned_assign": "configure",
    "settings_get": "admin",
    "settings_set": "admin",
    "system_doctor": "admin",
    "backup_create": "admin",
    "backups_list": "admin",
    "warehouse_rebuild": "admin",
    "lake_compact": "admin",
    "person_purge": "admin",
    "logs_get": "admin",
    "mcp_calls_list": "admin",
    "tokens_list": "admin",
    "token_revoke": "admin",
    "mcp_token_create": "admin",
    "oauth_clients_list": "admin",
    "oauth_client_create": "admin",
    "oauth_client_revoke": "admin",
    "oauth_grant_revoke": "admin",
    "oauth_dcr_set": "admin",
    "guardrails_set": "admin",
    "actions_propose": "propose",
    "actions_cancel": "propose",
    "actions_undo_propose": "propose",
    "action_verify_manual": "propose",
    "actions_review_link": "propose",
    **dict.fromkeys(
        (
            "memory_write",
            "memory_edit",
            "memory_log",
            "memory_archive",
            "memory_restore",
            "memory_revert",
            "memory_delete",
            "memory_import",
        ),
        "memory",
    ),
}
"""The scope each tool needs (P16.07): the one table the pre-dispatch step-up check (``mia.mcp.server``)
and the guide (P16.16) read. The tools run the same check themselves (``Caller.require``), so a call that
reaches a tool without its scope still gets a tool error naming it. ``propose`` implies ``sync``
(``mia.mcp.reader.SCOPE_IMPLIED_BY``)."""

FORBIDDEN_WORDS = frozenset(
    {
        "approve",
        "approved",
        "approval",
        "approvals",
        "apply",
        "execute",
        "executes",
        "execution",
        "executor",
        "dispatch",
    }
)

_WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")


def tool_names() -> list[str]:
    """Names of the registered MCP tools, in registration order."""
    return list(TOOLS)


def forbidden_tool_names(names: list[str]) -> list[str]:
    """Return the tool names that contain an approve/execute word token (snake_case or camelCase)."""
    return [n for n in names if {w.lower() for w in _WORD.findall(n)} & FORBIDDEN_WORDS]
