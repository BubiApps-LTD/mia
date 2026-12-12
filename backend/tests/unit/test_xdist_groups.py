# SPDX-License-Identifier: AGPL-3.0-only

"""K2 distributes the backend suite test by test (``--dist loadgroup``, owner decision 2026-12-12): one
file of slow tests no longer holds the whole run. A file whose tests share a module- or class-scoped fixture
stays on one worker, so that fixture is built once and its tests see it in file order, as under
``--dist loadfile``."""

from tests.conftest import xdist_group_of


def test_a_module_scoped_fixture_keeps_the_file_on_one_worker() -> None:
    scopes = {"tmp_path": "function", "world": "module", "worker_id": "session"}
    assert xdist_group_of("tests.unit.test_x", scopes) == "tests.unit.test_x"


def test_a_class_or_package_scoped_fixture_keeps_the_file_on_one_worker() -> None:
    assert xdist_group_of("tests.unit.test_x", {"server": "class"}) == "tests.unit.test_x"
    assert xdist_group_of("tests.unit.test_x", {"stack": "package"}) == "tests.unit.test_x"


def test_function_and_session_fixtures_let_each_test_go_to_any_worker() -> None:
    scopes = {"tmp_path": "function", "data_dir": "function", "tmp_path_factory": "session"}
    scopes["worker_id"] = "session"
    assert xdist_group_of("tests.unit.test_x", scopes) is None
    assert xdist_group_of("tests.unit.test_x", {}) is None


def test_the_shared_autouse_restore_fixtures_do_not_group_every_file() -> None:
    # tests/conftest.py's module-scoped autouse fixtures only restore global state; every file has them.
    scopes = {"restore_redactor_per_module": "module", "restore_uvicorn_loggers_per_module": "module"}
    assert xdist_group_of("tests.unit.test_x", scopes) is None
