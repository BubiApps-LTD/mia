# SPDX-License-Identifier: AGPL-3.0-only

"""Shared test setup: the app loads its master key (S-01) and opens ``state.sqlite`` (T-05) on startup, so
every test gets its own key file and data folder."""

import logging
import os
import secrets
import zlib
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from hypothesis import settings

from mia.app import MASTER_KEY_PATH_ENV
from mia.state import DATA_DIR_ENV

# K2 runs pytest with one worker per core (pytest-xdist, P0.18); under that load a hypothesis example can
# exceed the 200 ms default deadline without being slow on its own, so parallel runs drop the deadline.
# Example counts and every assertion stay the same; serial runs keep the default deadline. K1 runs its pytest
# steps as processes side by side (verify.sh sets MIA_PYTEST_PARALLEL), which is the same load.
settings.register_profile("parallel", deadline=None)
if os.environ.get("PYTEST_XDIST_WORKER") or os.environ.get("MIA_PYTEST_PARALLEL"):
    settings.load_profile("parallel")

# K2 distributes the suite test by test with `--dist loadgroup` (owner decision 2026-12-12): under
# `--dist loadfile` the slowest file (~24 min of a ~25 min run) held the whole K2. A file whose tests share
# a module-, class- or package-scoped fixture keeps them on one worker (one xdist group per file), so that
# fixture is built once and its tests run in file order, as before. The module-scoped autouse fixtures
# below only restore global state after a module and do not group a file.
_SHARED_SCOPES = frozenset({"module", "class", "package"})
_RESTORE_ONLY = frozenset({"restore_redactor_per_module", "restore_uvicorn_loggers_per_module"})


def xdist_group_of(module: str, scopes: Mapping[str, str]) -> str | None:
    """The xdist group of a test of ``module`` that uses fixtures with these scopes, or None (any worker)."""
    shared = any(scope in _SHARED_SCOPES and name not in _RESTORE_ONLY for name, scope in scopes.items())
    return module if shared else None


def in_shard(path: str, shard: str) -> bool:
    """Whether the test file ``path`` belongs to ``shard`` (``"2/6"``): CI splits the suite over machines
    by file (ADR-0066); a stable hash, so every file is in exactly one shard."""
    index, count = map(int, shard.split("/"))
    if not 1 <= index <= count:
        message = f"MIA_PYTEST_SHARD {shard!r}: the index is 1 to the count"
        raise ValueError(message)
    return zlib.crc32(path.encode()) % count == index - 1


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if shard := os.environ.get("MIA_PYTEST_SHARD"):
        items[:] = [i for i in items if in_shard(i.nodeid.split("::")[0], shard)]
    if not config.pluginmanager.hasplugin("xdist"):
        return
    for item in items:
        info = getattr(item, "_fixtureinfo", None)
        module = getattr(item, "module", None)
        if info is None or module is None:
            continue
        scopes = {name: defs[-1].scope for name, defs in info.name2fixturedefs.items() if defs}
        group = xdist_group_of(module.__name__, scopes)
        if group is not None:
            item.add_marker(pytest.mark.xdist_group(group))


@pytest.fixture(autouse=True)
def master_key_file(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fresh 0400 master key file; ``create_app()`` without arguments reads it instead of /run/secrets."""
    path = tmp_path_factory.mktemp("secrets") / "mia_master_key"
    path.write_bytes(secrets.token_bytes(32))
    os.chmod(path, 0o400)
    monkeypatch.setenv(MASTER_KEY_PATH_ENV, str(path))
    return path


@pytest.fixture(autouse=True)
def data_dir(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty data folder; ``create_app()`` and the CLI open ``state.sqlite`` there instead of /data."""
    path = tmp_path_factory.mktemp("data")
    monkeypatch.setenv(DATA_DIR_ENV, str(path))
    return path


@pytest.fixture(autouse=True, scope="session")
def no_app_scheduler() -> Iterator[None]:
    """``create_app()`` runs no scheduler in tests (a bound repository would be fetched from github.com);
    the wiring test passes ``scheduler=True``.

    Session-scoped: a module-scoped site is built before any function-scoped fixture runs, so its app would
    run the scheduler, and lake maintenance would republish the warehouse over the rows a fixture planted."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("mia.app.RUN_SCHEDULER", False)
        patch.setattr("mia.app.ADD_BUILTINS", False)  # P14.06: no built-in ECB pull from the network
        yield


@pytest.fixture(autouse=True)
def fresh_publish_backoff() -> Iterator[None]:
    """The writer's warehouse publish backoff (P11.32) lives in the process: a test whose refresh fails
    must not hold back the next test's rebuilds."""
    from mia.warehouse.publish_state import PUBLISH_BACKOFF

    PUBLISH_BACKOFF.reset()
    yield
    PUBLISH_BACKOFF.reset()


def _restoring_redactor() -> Iterator[None]:
    """Forget the secrets registered with the process-wide ``REDACTOR`` meanwhile (S-01).

    The vault registers every value it stores, and tests store short fake credentials such as "bad"; left
    registered, they redact a later test's vendor text ("bad window") depending on test order.
    """
    from mia.vault.redact import REDACTOR

    saved = REDACTOR._forms
    yield
    with REDACTOR._lock:
        REDACTOR._forms = saved


@pytest.fixture(autouse=True, scope="module")
def restore_redactor_per_module() -> Iterator[None]:
    """Secrets a module-scoped fixture registered."""
    yield from _restoring_redactor()


@pytest.fixture(autouse=True)
def restore_redactor() -> Iterator[None]:
    """Secrets a test or a function-scoped fixture registered."""
    yield from _restoring_redactor()


_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi")


def _restoring_uvicorn_loggers() -> Iterator[None]:
    """Undo what ``uvicorn.Config(log_level=...)`` does to the global ``uvicorn`` loggers.

    A test that starts a server would otherwise change the level, handlers and ``propagate`` of these
    loggers for every later test, and a test that expects their records would depend on test order.
    """
    saved = []
    for name in _UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        saved.append((logger, logger.level, logger.propagate, list(logger.handlers), logger.disabled))
    yield
    for logger, level, propagate, handlers, disabled in saved:
        logger.setLevel(level)
        logger.propagate = propagate
        logger.handlers[:] = handlers
        logger.disabled = disabled


@pytest.fixture(autouse=True, scope="module")
def restore_uvicorn_loggers_per_module() -> Iterator[None]:
    """Module-scoped servers (autouse runs before them, so this restores after their teardown)."""
    yield from _restoring_uvicorn_loggers()


@pytest.fixture(autouse=True)
def restore_uvicorn_loggers() -> Iterator[None]:
    """Servers started by a test or a function-scoped fixture."""
    yield from _restoring_uvicorn_loggers()
