# SPDX-License-Identifier: AGPL-3.0-only

"""The query sandbox (S-02, T-01, docs/mcp/sandbox.md): the only path from agent SQL to the store.

- ``precheck`` (``mia.mcp.sandbox.precheck``) parses the query and lets through exactly one read
  statement without file, extension, system or dynamic-SQL access;
- ``resolve_timeout`` applies the query timeout: 30 s by default, at most 120 s (the instance-wide
  ``max_execution_time`` ceiling the worker locks);
- ``QuerySandbox`` runs the checked text in the query worker process (``mia.supervisor``), which opens the
  published generation READ_ONLY with locked settings (``mia.warehouse.worker``). A shorter timeout is
  enforced with the worker's ``interrupt()``; a worker that does not answer at all is restarted.

The project scope, the function allowlist and the ``as_of`` rewrite are the permission-aware compiler
(P3.05) on top of this module.
"""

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
    "ALLOWED_STATEMENTS",
    "DEFAULT_TIMEOUT_S",
    "FORBIDDEN_STATEMENTS",
    "MAX_TIMEOUT_S",
    "Checked",
    "QuerySandbox",
    "SandboxRejected",
    "SandboxTimeout",
    "precheck",
    "resolve_timeout",
]
