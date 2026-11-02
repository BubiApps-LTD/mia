# SPDX-License-Identifier: AGPL-3.0-only

"""A fake GitHub REST API for tests (a transport for the base client; never a server, no network).

It answers like the documented API (https://docs.github.com/en/rest):

- ``GET /user``: ``{"login"}`` with ``GitHub-Authentication-Token-Expiration`` when the token expires.
- ``GET /user/repos?per_page=&page=``: the token's repositories, ``page_size`` a page, with a
  ``Link: <…>; rel="next"`` header while more pages remain.
- ``GET /repos/{owner}/{repo}``: the repository (names compared without case, as GitHub does); 404 when the
  token cannot see it.
- A token the API does not know is 401. Every value is synthetic.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final
from urllib.parse import parse_qs, unquote, urlsplit

from mia.connectors.base.http import Request, Response

JSON: Final = {"Content-Type": "application/json"}


@dataclass
class FakeToken:
    login: str
    repos: Sequence[Mapping[str, object]]
    expires: str | None = None
    """The expiry header's value, e.g. ``2027-01-31 00:00:00 UTC``."""


@dataclass
class FakeGitHubApi:
    tokens: dict[str, FakeToken] = field(default_factory=dict)
    page_size: int = 100
    calls: list[str] = field(default_factory=list)

    async def __call__(self, request: Request) -> Response:
        parts = urlsplit(request.url)
        self.calls.append(f"{request.method} {parts.path}")
        auth = dict(request.headers).get("Authorization", "")
        token = self.tokens.get(auth.removeprefix("Bearer "))
        if token is None:
            return Response(401, {"message": "Bad credentials"}, JSON)
        if parts.path == "/user":
            headers = dict(JSON)
            if token.expires is not None:
                headers["GitHub-Authentication-Token-Expiration"] = token.expires
            return Response(200, {"login": token.login, "id": 1}, headers)
        if parts.path == "/user/repos":
            page = int(parse_qs(parts.query).get("page", ["1"])[0])
            start = (page - 1) * self.page_size
            items = list(token.repos[start : start + self.page_size])
            headers = dict(JSON)
            if start + self.page_size < len(token.repos):
                after = f"https://api.github.com/user/repos?per_page={self.page_size}&page={page + 1}"
                headers["Link"] = f'<{after}>; rel="next"'
            return Response(200, json.dumps(items).encode(), headers)
        if parts.path.startswith("/repos/"):
            wanted = unquote(parts.path.removeprefix("/repos/")).lower()
            for repo in token.repos:
                if str(repo["full_name"]).lower() == wanted:
                    return Response(200, dict(repo), JSON)
            return Response(404, {"message": "Not Found"}, JSON)
        return Response(404, {"message": "Not Found"}, JSON)


def repo(full_name: str, *, default_branch: str = "main", private: bool = True) -> dict[str, object]:
    return {
        "full_name": full_name,
        "default_branch": default_branch,
        "private": private,
        "archived": False,
    }
