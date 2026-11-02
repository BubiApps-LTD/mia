# SPDX-License-Identifier: AGPL-3.0-only

"""GitHub (P8.01, docs/integrations/github.md): the account-level fine-grained PAT connection.

GitHub is not a lake source: no stream lands in raw. MIA calls the GitHub REST API only to prove a token
(and read its expiry), to list the repositories it can read and to look one up when a project binds it.
Repository content is read from a local shallow clone (ADR-0019, P8.02), never through the API.
"""

from mia.connectors.github.api import (
    API_VERSION,
    EGRESS_DOMAINS,
    GUIDES,
    RATE_LIMIT,
    SOURCE,
    TOKEN_PATTERN,
    GitHubApi,
    GitHubRepo,
    TokenCheck,
    readable,
)

__all__ = [
    "API_VERSION",
    "EGRESS_DOMAINS",
    "GUIDES",
    "RATE_LIMIT",
    "SOURCE",
    "TOKEN_PATTERN",
    "GitHubApi",
    "GitHubRepo",
    "TokenCheck",
    "readable",
]
