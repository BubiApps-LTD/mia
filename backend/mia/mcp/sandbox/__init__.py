# SPDX-License-Identifier: AGPL-3.0-only

"""The query sandbox (S-02, T-01, docs/mcp/sandbox.md): the only path from agent SQL to the store.

- ``precheck`` (``mia.mcp.sandbox.precheck``) parses the query and lets through exactly one read
  statement without file, extension, system or dynamic-SQL access;
- ``resolve_timeout`` applies the query timeout: 30 s by default, at most 120 s (the instance-wide
  ``max_execution_time`` ceiling the worker locks);
- ``QuerySandbox`` runs the checked text in the query worker process (``mia.supervisor``), which opens the
  published generation READ_ONLY with locked settings (``mia.warehouse.worker``). A shorter timeout is
  enforced with the worker's ``interrupt()``; a worker that does not answer at all is restarted.

- ``compile_query`` (``mia.mcp.sandbox.compiler``, P3.05) is the permission-aware compiler on top of the
  pre-check: it resolves every relation and function against the allowlists and rewrites logical names
  into project-filtered physical ones (U-09); ``resolve_scope`` gives the portfolio only to a token for
  all projects. With ``as_of`` (P7.06) it reads every ``core`` table from its ``core_as_of`` macro.
- ``Exposure``/``Policy`` (``mia.mcp.sandbox.exposure``, P3.09, S-10): ``mcp_exposure`` per column (consistent
  hash, hide), the per-token table allowlist and the "user-level tables" switch, applied by the compiler.
"""

from mia.mcp.sandbox.compiler import (
    ALLOWED_FUNCTIONS,
    Compiled,
    Filter,
    Relations,
    Rule,
    Scope,
    ScopeDenied,
    compile_query,
    parse_as_of,
    resolve_scope,
)
from mia.mcp.sandbox.exposure import Exposure, Policy
from mia.mcp.sandbox.precheck import (
    ALLOWED_STATEMENTS,
    FORBIDDEN_STATEMENTS,
    Checked,
    SandboxRejected,
    precheck,
)
from mia.mcp.sandbox.runner import (
    DEFAULT_TIMEOUT_S,
    MAX_TIMEOUT_S,
    QuerySandbox,
    SandboxTimeout,
    resolve_timeout,
)

__all__ = [
    "ALLOWED_FUNCTIONS",
    "ALLOWED_STATEMENTS",
    "DEFAULT_TIMEOUT_S",
    "FORBIDDEN_STATEMENTS",
    "MAX_TIMEOUT_S",
    "Checked",
    "Compiled",
    "Exposure",
    "Filter",
    "Policy",
    "QuerySandbox",
    "Relations",
    "Rule",
    "SandboxRejected",
    "SandboxTimeout",
    "Scope",
    "ScopeDenied",
    "compile_query",
    "parse_as_of",
    "precheck",
    "resolve_scope",
    "resolve_timeout",
]
