# SPDX-License-Identifier: AGPL-3.0-only

"""Test isolation: a test that starts uvicorn does not change the logging of the tests after it.

``uvicorn.Config(log_level=...)`` reconfigures the global ``uvicorn`` loggers (level, handlers,
``propagate``). The autouse fixture in ``tests/conftest.py`` restores them after every test, so a later
test that expects ``uvicorn.error`` records (the redaction gate, S-02) does not depend on test order. The
two tests below run in file order: the first changes the loggers, the second sees them restored. They share
no fixture, so K2's ``--dist loadgroup`` would split them over workers; one xdist group keeps them on one
worker in file order (P17 review r1).
"""

import logging

import pytest
import uvicorn

from mia.app import create_app

pytestmark = pytest.mark.xdist_group("tests.unit.test_logger_isolation")

_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi")


def _state() -> list[tuple[str, int, bool, int, bool]]:
    return [
        (name, (lg := logging.getLogger(name)).level, lg.propagate, len(lg.handlers), lg.disabled)
        for name in _LOGGERS
    ]


_BEFORE: list[list[tuple[str, int, bool, int, bool]]] = []


def test_a_uvicorn_config_changes_the_global_loggers() -> None:
    _BEFORE.append(_state())
    uvicorn.Config(create_app(), host="127.0.0.1", port=0, log_level="warning")
    assert logging.getLogger("uvicorn.error").level == logging.WARNING
    assert _state() != _BEFORE[0]


def test_the_next_test_sees_the_uvicorn_loggers_restored(caplog: pytest.LogCaptureFixture) -> None:
    assert _BEFORE, "runs after test_a_uvicorn_config_changes_the_global_loggers"
    assert _state() == _BEFORE[0]
    caplog.set_level(logging.DEBUG)
    logging.getLogger("uvicorn.error").info("an info record still reaches the root handlers")
    assert len(caplog.records) == 1
