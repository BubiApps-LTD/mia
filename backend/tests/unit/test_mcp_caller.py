# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P3.18: ``Caller.of`` fails closed for an unknown token type (U-09).

A custom ``token_verifier`` given to ``create_app`` may return a plain SDK ``AccessToken``, which carries no
project restriction. Such a token reads no project and not the portfolio, sees no project in the listing and
no table in the allowlist; a MIA token keeps its own restriction.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from mcp.server.auth.provider import AccessToken
from sqlalchemy.engine import Engine

from mia.mcp.reader import Caller, ReadError, ReadService
from mia.mcp.tokens import MiaAccessToken
from mia.state import open_state, state_path

PLAIN = AccessToken(token="tok_plain", client_id="tok_plain", scopes=["read"])  # noqa: S106


@pytest.fixture
def engine(data_dir: Path) -> Iterator[Engine]:
    engine = open_state(state_path(data_dir))
    try:
        yield engine
    finally:
        engine.dispose()


def test_a_plain_access_token_maps_to_no_project_and_no_table() -> None:
    caller = Caller.of(PLAIN)
    assert caller.projects == ()
    assert caller.tables == ()
    assert caller.user_level_tables is False
    assert not caller.may_read("prj-any")
    token = caller.access_token()
    assert token.projects == []
    assert token.tables == []


@pytest.mark.parametrize("project", ["prj-any", "portfolio"])
def test_a_plain_access_token_is_refused_for_project_and_portfolio(engine: Engine, project: str) -> None:
    service = ReadService(lambda: engine, lambda: None)
    caller = Caller.of(PLAIN)
    with pytest.raises(ReadError, match=r"may not read|portfolio scope needs"):
        service.sync_status(caller, project)
    with pytest.raises(ReadError, match=r"may not read|portfolio scope needs"):
        service.project_overview(caller, project)


def test_a_plain_access_token_lists_no_project(engine: Engine) -> None:
    service = ReadService(lambda: engine, lambda: None)
    listing = service.projects_list(Caller.of(PLAIN))
    assert listing["portfolio_access"] is False
    assert listing["projects"] == []


def test_a_mia_token_keeps_its_restriction() -> None:
    tid = "tok_" + "a"
    every = MiaAccessToken(token=tid, client_id=tid, token_id=tid, scopes=["read"])
    assert Caller.of(every).projects is None
    narrow = MiaAccessToken(
        token=tid,
        client_id=tid,
        token_id=tid,
        scopes=["read"],
        projects=["prj-a"],
        tables=["core.x"],
        user_level_tables=False,
    )
    caller = Caller.of(narrow)
    assert caller.projects == ("prj-a",)
    assert caller.tables == ("core.x",)
    assert caller.user_level_tables is False


def test_no_token_is_refused() -> None:
    with pytest.raises(ReadError, match="not authenticated"):
        Caller.of(None)
