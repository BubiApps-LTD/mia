# SPDX-License-Identifier: AGPL-3.0-only

"""K2 distributes the backend suite test by test (``--dist loadgroup``, owner decision 2026-12-12): one
file of slow tests no longer holds the whole run. A file whose tests share a module- or class-scoped fixture
stays on one worker, so that fixture is built once and its tests see it in file order, as under
``--dist loadfile``."""

import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import in_shard, xdist_group_of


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


def test_loadgroup_keeps_a_marked_group_on_one_worker(tmp_path: Path) -> None:
    """P17 review r1: pytest-xdist 3.8 under pytest 9.2 ignored every ``xdist_group`` (it renamed node ids
    pytest no longer reads), so K2 split files that share state over workers. The group must hold."""
    (tmp_path / "test_pair.py").write_text(
        "import os\n"
        "import pytest\n\n"
        'pytestmark = pytest.mark.xdist_group("pair")\n'
        "SEEN = []\n\n"
        "def test_first():\n"
        '    SEEN.append(os.environ["PYTEST_XDIST_WORKER"])\n\n'
        "def test_second():\n"
        "    assert SEEN, 'ran on another worker than test_first'\n",
        encoding="utf-8",
    )
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    run = subprocess.run(  # noqa: S603 - this interpreter, fixed arguments
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly",
         "-n", "2", "--dist", "loadgroup", str(tmp_path / "test_pair.py")],
        cwd=tmp_path, capture_output=True, text=True, timeout=300, check=False,
    )  # fmt: skip
    assert run.returncode == 0, run.stdout + run.stderr


def test_every_test_file_is_in_exactly_one_shard() -> None:
    root = Path(__file__).resolve().parents[1]
    files = [f"tests/{p.relative_to(root).as_posix()}" for p in root.rglob("test_*.py")]
    assert len(files) > 100
    sizes = [sum(in_shard(f, f"{n}/6") for f in files) for n in range(1, 7)]
    assert sum(sizes) == len(files)
    assert all(sizes)
    for bad in ("0/6", "7/6"):
        with pytest.raises(ValueError, match="MIA_PYTEST_SHARD"):
            in_shard(files[0], bad)
