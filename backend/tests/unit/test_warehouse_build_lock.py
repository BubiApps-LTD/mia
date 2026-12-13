# SPDX-License-Identifier: AGPL-3.0-only

"""One warehouse build at a time per data folder, across processes (P17 review r1, T-01).

``verify:smoke`` failed: the service's publisher rebuilt and published ``mia.duckdb`` (after the wizard's
demo load) while ``docker exec mia mia rebuild-warehouse`` built the same file; the CLI's publish then could
not open ``mia.duckdb`` ("Could not set lock ... held by PID 1"). Every rebuild + publish now holds the
data folder's warehouse build lock, so a CLI rebuild beside a running publish waits for it instead of
failing.
"""

import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from mia.cli import main
from mia.lake.barrier import building
from mia.mcp.ga4_tool import refresh_warehouse
from mia.state import open_state, state_path
from mia.state.generations import GenerationStore
from mia.warehouse import generations


def _cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def test_cli_rebuild_waits_for_a_running_service_publish(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "data"
    key = tmp_path / "secrets" / "mia_master_key"
    key.parent.mkdir()
    assert _cli(capsys, "init", "--data-dir", str(folder), "--key-file", str(key))[0] == 0
    assert _cli(capsys, "demo", "--data-dir", str(folder))[0] == 0

    in_publish = threading.Event()
    release = threading.Event()
    original = generations.GenerationPublisher.publish
    calls: list[str] = []

    def slow_publish(self: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append(threading.current_thread().name)
        if threading.current_thread().name == "service-publisher":
            in_publish.set()  # the service holds mia.duckdb open for its publish copy
            release.wait(timeout=30)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(generations.GenerationPublisher, "publish", slow_publish)
    engine = open_state(state_path(folder))
    errors: list[BaseException] = []

    def service() -> None:
        try:
            refresh_warehouse(folder, engine)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    thread = threading.Thread(target=service, name="service-publisher", daemon=True)
    thread.start()
    try:
        assert in_publish.wait(timeout=120), "the service publish did not start"
        threading.Timer(3.0, release.set).start()  # the service publish finishes a moment later
        # another process, as `docker exec mia mia rebuild-warehouse` is (DuckDB shares a file in one)
        run = subprocess.run(  # noqa: S603 - this interpreter, fixed arguments
            [sys.executable, "-c", "import sys; from mia.cli import main; sys.exit(main(sys.argv[1:]))",
             "rebuild-warehouse", "--data-dir", str(folder)],
            capture_output=True, text=True, timeout=600, check=False,
        )  # fmt: skip
        code, out = run.returncode, run.stdout + run.stderr
        thread.join(timeout=120)
        assert not errors, errors
        assert code == 0, out
        assert "generation published: 2" in out, out
        assert GenerationStore(engine).current().n == 2  # type: ignore[union-attr]
    finally:
        release.set()
        thread.join(timeout=120)
        engine.dispose()


def test_the_build_lock_is_reentrant_in_one_thread(tmp_path: Path) -> None:
    with building(tmp_path), building(tmp_path):
        pass
    done = threading.Event()

    def other() -> None:
        with building(tmp_path):
            done.set()

    with building(tmp_path):
        worker = threading.Thread(target=other, daemon=True)
        worker.start()
        assert not done.wait(timeout=0.3)  # another thread waits while one holds it
    worker.join(timeout=10)
    assert done.is_set()
