# SPDX-License-Identifier: AGPL-3.0-only

"""The SDK access token MIA's verifiers return (P3.02, P16.14, P21.04).

Its own module since P24.95: ``mia.mcp.tokens`` stays importable without the MCP SDK, so the ``agent-header``
helper (``mia.agent_header``) starts fast; ``mia.mcp.tokens`` still exports ``MiaAccessToken``.
"""

from mcp.server.auth.provider import AccessToken

__all__ = ["MiaAccessToken"]


class MiaAccessToken(AccessToken):
    """The SDK access token plus the token's project restriction; ``token`` holds the token ID only."""

    token_id: str
    projects: list[str] | None = None  # None = all projects (portfolio scope included)
    tables: list[str] | None = None  # None = every table; else the allowlist of logical relations
    user_level_tables: bool = True  # False = the user-level tables are refused (S-10)
    bootstrap: bool = False  # True = the setup token: only BOOTSTRAP_TOOLS admit it (P16.14)
    demo_reads: bool = False
    """Set only by ``MiaMCPServer.call_tool`` for one call of a ``BOOTSTRAP_DEMO_READS`` tool by the setup
    principal while the install holds only demo data (P21.04); never by the verifier."""
    setup_hash: str | None = None
    """The setup token only: the SHA-256 of the very token that authenticated the request, so a link it makes
    is bound to that token and dies with it, even when a newer token replaced it meanwhile (P16.15)."""
    audit_id: str | None = None
    """A setup-principal helper token only (P24.96): its own ``hlp_`` ID, which the audit records instead
    of ``token_id`` (``setup``), so its calls are the local agent's (P24.80) and never a second agent."""
    demo_portfolio: bool = False
    """Set only by ``MiaMCPServer.call_tool`` beside ``demo_reads``: a ``portfolio`` read would be admitted on
    this call path now (every project is a demo project, P21.11), so ``projects_list`` reports
    ``portfolio_access`` true although this call keeps the demo allowlist (P24.95); never by the verifier."""
