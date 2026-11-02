# SPDX-License-Identifier: AGPL-3.0-only

"""The GitHub REST API calls of a fine-grained PAT connection (P8.01).

- ``check_token``: ``GET /user`` proves the token and names its user; GitHub reports the token's expiry in
  the ``GitHub-Authentication-Token-Expiration`` header (absent for a token without an expiry).
- ``list_repos``: ``GET /user/repos`` (every page, ``Link: rel="next"``): the repositories the token can read.
  A fine-grained PAT reaches one resource owner (a user or an organization); several organizations take
  several tokens, each its own connection.
- ``get_repo``: ``GET /repos/{owner}/{repo}``: the repository's canonical ``owner/name`` and default branch;
  404 means the token cannot see it.

Every call goes through the base client (T-07): https to ``api.github.com`` only (U-05), paced and retried,
with ``X-GitHub-Api-Version`` pinned to ``API_VERSION`` (T-08). The token is only ever sent in the
``Authorization`` header; no message here carries it (S-01).
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from urllib.parse import quote

from mia.connectors.base.errors import (
    AuthError,
    BadResponse,
    ConnectorError,
    EgressRefused,
    PermissionMissing,
    RateLimited,
    RequestRejected,
    TransientError,
)
from mia.connectors.base.http import HttpClient, Transport, make_client
from mia.connectors.base.spec import RateLimitSpec

SOURCE: Final = "github"
API_VERSION: Final = "2022-11-28"
HOST: Final = "api.github.com"
BASE_URL: Final = f"https://{HOST}"
EGRESS_DOMAINS: Final = frozenset({HOST})
# A PAT has 5,000 requests an hour; MIA's few panel calls stay far below it. A secondary limit answers 403
# or 429 with Retry-After.
RATE_LIMIT: Final = RateLimitSpec(
    requests_per_second=2.0,
    requests_per_hour=4000,
    quota_headers=("X-RateLimit-Remaining",),
    retry_after_headers=("Retry-After",),
    max_inline_wait=timedelta(seconds=60),
)
TOKEN_PATTERN: Final = re.compile(r"github_pat_[A-Za-z0-9_]{20,250}")
"""A fine-grained personal access token; classic tokens (``ghp_``) are refused."""
GUIDES: Final = (
    "https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#creating-a-fine-grained-personal-access-token",
)
PERMISSIONS: Final = "Contents: Read-only and Metadata: Read-only"
MAX_PAGES: Final = 50
_EXPIRY_HEADER: Final = "github-authentication-token-expiration"
_NEXT: Final = re.compile(r'<([^>]+)>\s*;\s*rel="next"')


@dataclass(frozen=True, slots=True)
class TokenCheck:
    login: str
    """The GitHub user the token belongs to."""
    expires_at: datetime | None
    """When GitHub stops accepting the token (UTC); ``None`` when GitHub reports no expiry."""


@dataclass(frozen=True, slots=True)
class GitHubRepo:
    full_name: str
    default_branch: str
    private: bool
    archived: bool


def parse_expiry(value: str | None) -> datetime | None:
    """``2026-12-31 00:00:00 UTC`` or ``2026-12-31 00:00:00 +0200`` → an aware UTC time; else ``None``."""
    if not value:
        return None
    text = value.strip()
    if text.endswith(" UTC"):
        text = text[: -len(" UTC")] + " +0000"
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S %z").astimezone(UTC)
    except ValueError:
        return None


def _decode(body: object, where: str) -> object:
    if isinstance(body, Mapping | list):
        return body
    try:
        return json.loads(body)  # type: ignore[arg-type]
    except (TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BadResponse(f"{where}: the answer is not JSON") from exc


def _repo(item: object, where: str) -> GitHubRepo:
    if not isinstance(item, Mapping):
        raise BadResponse(f"{where}: a repository is not an object")
    name, branch = item.get("full_name"), item.get("default_branch")
    if not isinstance(name, str) or "/" not in name:
        raise BadResponse(f"{where}: a repository has no full_name")
    return GitHubRepo(
        full_name=name,
        default_branch=branch if isinstance(branch, str) and branch else "main",
        private=bool(item.get("private")),
        archived=bool(item.get("archived")),
    )


class GitHubApi:
    """The GitHub REST API of one token; ``transport`` replaces the network in tests."""

    def __init__(self, *, transport: Transport | None = None) -> None:
        self._transport = transport

    def client(self) -> HttpClient:
        if self._transport is None:
            return make_client(EGRESS_DOMAINS, rate_limit=RATE_LIMIT)
        return make_client(EGRESS_DOMAINS, self._transport)

    @staticmethod
    def _headers(token: str) -> dict[str, str]:
        if TOKEN_PATTERN.fullmatch(token) is None:
            raise AuthError("this is not a fine-grained personal access token (it starts with github_pat_)")
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "mia",
        }

    async def check_token(self, token: str) -> TokenCheck:
        response = await self.client().request("GET", f"{BASE_URL}/user", headers=self._headers(token))
        body = _decode(response.body, "GitHub /user")
        login = body.get("login") if isinstance(body, Mapping) else None
        if not isinstance(login, str) or not login:
            raise BadResponse("GitHub /user: the answer names no user")
        headers = {k.lower(): v for k, v in response.headers.items()}
        return TokenCheck(login=login, expires_at=parse_expiry(headers.get(_EXPIRY_HEADER)))

    async def list_repos(self, token: str) -> list[GitHubRepo]:
        """Every repository the token can read, sorted by ``owner/name``."""
        client, headers = self.client(), self._headers(token)
        url: str | None = f"{BASE_URL}/user/repos?per_page=100&sort=full_name"
        found: dict[str, GitHubRepo] = {}
        for _ in range(MAX_PAGES):
            if url is None:
                break
            response = await client.request("GET", url, headers=headers)
            items = _decode(response.body, "GitHub /user/repos")
            if not isinstance(items, list):
                raise BadResponse("GitHub /user/repos: the answer is not a list")
            for item in items:
                repo = _repo(item, "GitHub /user/repos")
                found.setdefault(repo.full_name.lower(), repo)
            link = {k.lower(): v for k, v in response.headers.items()}.get("link", "")
            match = _NEXT.search(link)
            url = match.group(1) if match else None
        else:
            if url is not None:
                raise BadResponse(f"GitHub /user/repos: more than {MAX_PAGES} pages")
        return sorted(found.values(), key=lambda r: r.full_name.lower())

    async def get_repo(self, token: str, repo: str) -> GitHubRepo:
        """The repository ``owner/name``; ``RequestRejected`` (404) when the token cannot see it."""
        owner, _, name = repo.partition("/")
        url = f"{BASE_URL}/repos/{quote(owner, safe='')}/{quote(name, safe='')}"
        try:
            response = await self.client().request("GET", url, headers=self._headers(token))
        except RequestRejected as exc:
            if exc.status == 404:
                raise RequestRejected(
                    f"GitHub does not show {repo} to this token: check the name and that the token's"
                    " repository access includes it",
                    404,
                ) from None
            raise
        return _repo(_decode(response.body, f"GitHub {repo}"), f"GitHub {repo}")


def readable(error: ConnectorError) -> str:
    """The sentence the panel shows for a failed GitHub call (redacted by the caller)."""
    detail = str(error).strip()
    if isinstance(error, PermissionMissing):
        reason = f"GitHub refused the call: the token needs {PERMISSIONS} on the repositories."
    elif isinstance(error, AuthError):
        reason = "GitHub rejected the token. Check that it is complete and not expired, or create a new one."
    elif isinstance(error, RateLimited):
        reason = "GitHub is limiting requests right now. Try again in a minute."
    elif isinstance(error, TransientError):
        reason = "GitHub did not answer in time. Try again in a few minutes."
    elif isinstance(error, EgressRefused):
        reason = "MIA refused a call outside GitHub's API domain (U-05). Report this as a bug."
    elif isinstance(error, RequestRejected):
        reason = f"GitHub refused the request (HTTP {error.status})."
    elif isinstance(error, BadResponse):
        reason = "GitHub answered with something MIA could not read. Try again; report it if it repeats."
    else:
        reason = "The call to GitHub failed."
    return f"{reason} Detail: {detail}" if detail else reason


__all__ = [
    "API_VERSION",
    "EGRESS_DOMAINS",
    "GUIDES",
    "PERMISSIONS",
    "RATE_LIMIT",
    "SOURCE",
    "TOKEN_PATTERN",
    "GitHubApi",
    "GitHubRepo",
    "TokenCheck",
    "parse_expiry",
    "readable",
]
