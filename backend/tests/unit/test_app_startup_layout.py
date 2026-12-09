# SPDX-License-Identifier: AGPL-3.0-only

"""P14.29: a compose install never runs ``mia init``, so the service start creates the data folder layout.

Before the fix only ``mia init`` made the layout folders; on the pilot ``mia doctor`` therefore always warned
'missing folders: repos, exports, logs (run `mia init`)'.
"""

import stat
from pathlib import Path

from fastapi.testclient import TestClient

from mia import doctor
from mia.app import create_app
from mia.datadir import FOLDER_MODE, LAYOUT, ensure_layout


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_service_start_creates_the_data_layout(tmp_path: Path, master_key_file: Path) -> None:
    folder = tmp_path / "data"
    folder.mkdir(mode=FOLDER_MODE)
    assert [p.name for p in folder.iterdir()] == []
    with TestClient(create_app(data_dir=folder, master_key_path=master_key_file)) as client:
        assert client.get("/healthz").status_code == 200
    for name in LAYOUT:
        assert (folder / name).is_dir(), name
        assert _mode(folder / name) == FOLDER_MODE, name
    check = doctor.check_disk(folder)
    assert check.status is doctor.Status.OK, check.detail
    assert "missing folders" not in check.detail


def test_ensure_layout_is_idempotent_and_keeps_existing_contents(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    assert ensure_layout(folder) == LAYOUT
    marker = folder / "repos" / "keep.txt"
    marker.write_text("x")
    (folder / "logs").rmdir()
    assert ensure_layout(folder) == ("logs",)
    assert ensure_layout(folder) == ()
    assert marker.read_text() == "x"
    assert _mode(folder) == FOLDER_MODE
    assert all(_mode(folder / name) == FOLDER_MODE for name in LAYOUT)


def test_doctor_hint_on_a_missing_folder_names_the_service_restart(tmp_path: Path) -> None:
    ensure_layout(tmp_path)
    (tmp_path / "exports").rmdir()
    check = doctor.check_disk(tmp_path)
    assert check.status is doctor.Status.WARN
    assert "missing folders: exports (restart the service or run `mia init`)" in check.detail
