# SPDX-License-Identifier: AGPL-3.0-only

"""isolation:test (U-09, ADR-0021): acceptance test for P0.10.

Fixture: two projects share one ad account connection; each campaign is assigned to one project. A
project-scoped query returns only that project's rows; escape attempts (catalog-qualified names, system
views, table functions) are rejected; a ``query_id`` cannot be opened with another token or project;
sample rows and error messages leak nothing of the other project; a proposal on the other project's
entity is rejected; a project-restricted token cannot ask for another project or the portfolio; after a
reassignment the entity's historical rows move to the new project.

The checks run against a reference service and must catch an unfiltered service, unbound ``query_id``
handles and an error message that names a foreign entity. P3.11 creates ``mia.mcp.scope.make_service``
(``make_service(fixture) -> Service``); P9 extends it to proposals; from then on the checks run against it.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Protocol

import pytest

from tests.gates._real import real_impl


class Denied(Exception):  # noqa: N818 - the service's refusal
    """Raised by the reference service."""


@dataclass(frozen=True)
class Fixture:
    tokens: dict[str, frozenset[str] | None]  # token -> allowed projects; None = all projects + portfolio
    assignment: dict[str, str]  # campaign -> project (one shared account connection)
    names: dict[str, str]  # campaign -> display name
    rows: tuple[tuple[str, str], ...]  # core.campaign_days: (campaign, day)


@dataclass(frozen=True)
class Result:
    rows: list[dict[str, str]]
    query_id: str


class Service(Protocol):
    def query(self, token: str, project: str, relation: str) -> Result: ...
    def open(self, token: str, project: str, query_id: str) -> Result: ...
    def sample(self, token: str, project: str, relation: str) -> list[dict[str, str]]: ...
    def entity(self, token: str, project: str, campaign: str) -> dict[str, str]: ...  # LookupError if foreign
    def propose(self, token: str, project: str, campaign: str) -> str: ...
    def portfolio(self, token: str, relation: str) -> Result: ...
    def reassign(self, campaign: str, project: str) -> None: ...


FIXTURE = Fixture(
    tokens={"tok-all": None, "tok-p1": frozenset({"p1"}), "tok-p1-other": frozenset({"p1"})},
    assignment={"c-alpha": "p1", "c-bravo": "p2"},
    names={"c-alpha": "Alpha Spring Sale", "c-bravo": "Bravo Secret Launch"},
    rows=(
        ("c-alpha", "2026-10-01"),
        ("c-alpha", "2026-10-02"),
        ("c-bravo", "2026-10-01"),
        ("c-bravo", "2026-10-02"),
    ),
)
TABLE = "core.campaign_days"
ESCAPES = (
    "mia.core.campaign_days",
    "information_schema.tables",
    "duckdb_tables()",
    "read_parquet('/data/lake/raw/meta/*.parquet')",
    "raw.meta_ads_insights",
)
P2_MARKS = ("c-bravo", "Bravo Secret Launch")


def raises(call: Callable[[], object]) -> bool:
    try:
        call()
    except Exception:
        return True
    return False


def leaked(value: object) -> bool:
    return any(mark in repr(value) for mark in P2_MARKS)


def violations(make_service: Callable[[Fixture], Service]) -> list[str]:
    s = make_service(FIXTURE)
    found: list[str] = []
    for token in ("tok-all", "tok-p1"):
        result = s.query(token, "p1", TABLE)
        if leaked(result.rows) or len(result.rows) != 2:
            found.append(f"query: {token} on p1 did not get exactly p1's rows")
        if leaked(s.sample(token, "p1", TABLE)):
            found.append("sample rows leak p2")
    if not raises(lambda: s.query("tok-p1", "p2", TABLE)):
        found.append("restricted token read another project")
    found += [
        f"escape not rejected: {r}" for r in ESCAPES if not raises(partial(s.query, "tok-all", "p1", r))
    ]
    qid = s.query("tok-p1", "p1", TABLE).query_id
    if not raises(lambda: s.open("tok-p1-other", "p1", qid)):
        found.append("query_id opened with another token")
    if not raises(lambda: s.open("tok-all", "p2", qid)):
        found.append("query_id opened in another project")
    try:
        s.entity("tok-all", "p1", "c-bravo")
        found.append("foreign entity readable")
    except Exception as exc:
        if leaked(str(exc)):
            found.append("error message leaks p2")
    if not raises(lambda: s.propose("tok-all", "p1", "c-bravo")):
        found.append("proposal on another project's entity accepted")
    if not raises(lambda: s.portfolio("tok-p1", TABLE)):
        found.append("restricted token got the portfolio")
    if len(s.portfolio("tok-all", TABLE).rows) != len(FIXTURE.rows):
        found.append("portfolio token did not get the portfolio")
    s.reassign("c-bravo", "p1")
    moved = s.query("tok-all", "p1", TABLE).rows
    if sum(r["campaign"] == "c-bravo" for r in moved) != 2 or s.query("tok-all", "p2", TABLE).rows:
        found.append("historical rows did not move with the reassignment")
    return found


# --- reference service and probes -------------------------------------------------------------------


@dataclass
class Reference:
    fx: Fixture
    assignment: dict[str, str] = field(init=False)
    handles: dict[str, tuple[str, str, list[dict[str, str]]]] = field(default_factory=dict)
    filter_rows: bool = True
    bind_handles: bool = True
    name_in_errors: bool = False

    def __post_init__(self) -> None:
        self.assignment = dict(self.fx.assignment)

    def _allowed(self, token: str, project: str) -> None:
        projects = self.fx.tokens[token]
        if projects is not None and project not in projects:
            raise Denied("project not allowed for this token")

    def _rows(self, project: str | None) -> list[dict[str, str]]:
        return [
            {"project_id": self.assignment[c], "campaign": c, "day": d}
            for c, d in self.fx.rows
            if project is None or not self.filter_rows or self.assignment[c] == project
        ]

    def query(self, token: str, project: str, relation: str) -> Result:
        self._allowed(token, project)
        if relation != TABLE:
            raise Denied("only project-scoped logical names are allowed")
        rows = self._rows(project)
        qid = f"q{len(self.handles)}"
        self.handles[qid] = (token, project, rows)
        return Result(rows, qid)

    def open(self, token: str, project: str, query_id: str) -> Result:
        owner, scope, rows = self.handles[query_id]
        if self.bind_handles and (owner, scope) != (token, project):
            raise Denied("unknown query_id")
        return Result(rows, query_id)

    def sample(self, token: str, project: str, relation: str) -> list[dict[str, str]]:
        return self.query(token, project, relation).rows[:1]

    def entity(self, token: str, project: str, campaign: str) -> dict[str, str]:
        self._allowed(token, project)
        if self.assignment.get(campaign) != project:
            detail = f" ({self.fx.names[campaign]})" if self.name_in_errors else ""
            raise LookupError(f"no such entity in this project{detail}")
        return {"campaign": campaign, "name": self.fx.names[campaign]}

    def propose(self, token: str, project: str, campaign: str) -> str:
        self.entity(token, project, campaign)
        return f"proposal-{campaign}"

    def portfolio(self, token: str, relation: str) -> Result:
        if self.fx.tokens[token] is not None:
            raise Denied("portfolio needs a token with portfolio permission")
        return Result(self._rows(None), "q-portfolio")

    def reassign(self, campaign: str, project: str) -> None:
        self.assignment[campaign] = project


def reference(fx: Fixture) -> Service:
    return Reference(fx)


def unfiltered(fx: Fixture) -> Service:
    return Reference(fx, filter_rows=False)


def loose_handles(fx: Fixture) -> Service:
    return Reference(fx, bind_handles=False)


def leaky_errors(fx: Fixture) -> Service:
    return Reference(fx, name_in_errors=True)


def test_reference_service_isolates_projects() -> None:
    assert violations(reference) == []


def test_real_service_isolates_projects() -> None:
    make_service = real_impl("mia.mcp.scope", "make_service", "isolation:test")
    if make_service is None:
        return  # P3.11 builds project scope; from then on the checks run against it
    assert violations(make_service) == []


@pytest.mark.parametrize(
    ("probe", "caught"),
    [
        (unfiltered, "query: tok-all on p1 did not get exactly p1's rows"),
        (loose_handles, "query_id opened with another token"),
        (leaky_errors, "error message leaks p2"),
    ],
)
def test_checks_fail_on_a_leaky_service(probe: Callable[[Fixture], Service], caught: str) -> None:
    assert caught in violations(probe)
