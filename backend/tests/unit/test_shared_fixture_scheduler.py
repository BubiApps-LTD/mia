# SPDX-License-Identifier: AGPL-3.0-only

"""An app a module-scoped fixture builds runs no scheduler either: its lake maintenance would republish the
warehouse over the rows the fixture planted, and its built-in pulls would reach the network."""

import pytest

import mia.app


@pytest.fixture(scope="module")
def switches() -> tuple[bool, bool]:
    return mia.app.RUN_SCHEDULER, mia.app.ADD_BUILTINS


def test_a_module_scoped_app_runs_no_scheduler(switches: tuple[bool, bool]) -> None:
    assert switches == (False, False)
