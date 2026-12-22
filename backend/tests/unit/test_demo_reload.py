# SPDX-License-Identifier: AGPL-3.0-only

"""P22 review r1: ``mia demo`` over a folder that already holds a demo.

- A demo an earlier MIA version wrote (the project names before P22.01) holds the same seeded store IDs
  under other project IDs. A rerun refuses before it writes anything and names the way out (P22-R0-1),
  instead of registering the new projects halfway and stopping on the first App Store binding.
- The seed of the first load is kept with the demo window: the panel's load and the demo sandbox use the seed
  ``mia demo --seed`` wrote, and a rerun with another seed is refused (P22-R0-2).
"""

import json
from datetime import date
from pathlib import Path

import pytest

from mia import cli
from mia.demo.generator import DemoConflictError, build_world, register_projects
from mia.demo.identity import DEFAULT_SEED, build_identity, project_slug
from mia.demo.sandbox import DemoSandbox
from mia.manage.setup import load_demo
from mia.state import open_state, state_path
from mia.state.demo import mark_demo_projects
from mia.state.projects import ProjectStore
from mia.state.settings import get_setting, set_setting
from mia.state.setup import DEMO_KEY, demo_seed

END = "2026-09-30"
# the demo project names before P22.01, in seed order (kept out of living files, test_demo_identity.py)
_RETIRED = Path(__file__).resolve().parents[1] / "fixtures" / "retired_demo_names.json"
_LEGACY_NAMES: tuple[str, ...] = tuple(json.loads(_RETIRED.read_text(encoding="utf-8"))["names"])
_LEGACY = tuple(project_slug(name) for name in _LEGACY_NAMES)


def _legacy_demo(folder: Path) -> None:
    """The project model an earlier ``mia demo`` left: other project IDs, the same seeded App Store IDs."""
    engine = open_state(state_path(folder))
    try:
        store = ProjectStore(engine)
        identity = build_identity()
        made: list[str] = []
        for index, slug in enumerate(_LEGACY):
            pid = f"prj-{slug}"
            store.create_project(_LEGACY_NAMES[index], project_id=pid)
            made.append(pid)
            for app in identity.apps:
                if app.project_id != identity.projects[index].project_id or app.platform != "ios":
                    continue
                store.add_app(
                    pid,
                    app_id=f"app-{slug}-ios",
                    platform="ios",
                    name=app.name,
                    bundle_id=f"com.demostudio.{slug.replace('-', '')}",
                    apple_adam_id=app.apple_adam_id,
                )
        mark_demo_projects(engine, made)
    finally:
        engine.dispose()


def _project_ids(folder: Path) -> set[str]:
    engine = open_state(state_path(folder))
    try:
        return {p.project_id for p in ProjectStore(engine).snapshot().projects}
    finally:
        engine.dispose()


def test_a_demo_of_an_earlier_version_is_refused_before_anything_is_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _legacy_demo(tmp_path)
    before = _project_ids(tmp_path)

    assert cli.main(["demo", "--data-dir", str(tmp_path), "--end", END]) == 2

    err = capsys.readouterr().err
    assert "earlier MIA version" in err
    assert f"prj-{_LEGACY[0]}" in err
    assert "new data folder" in err
    assert _project_ids(tmp_path) == before  # no new project registered halfway
    lake = tmp_path / "lake"
    assert not lake.exists() or not any(p.is_file() for p in lake.rglob("*"))


def test_register_projects_raises_the_conflict_before_creating_a_project(tmp_path: Path) -> None:
    _legacy_demo(tmp_path)
    world = build_world(DEFAULT_SEED, end=date(2026, 9, 30))
    engine = open_state(state_path(tmp_path))
    try:
        store = ProjectStore(engine)
        with pytest.raises(DemoConflictError):
            register_projects(store, world)
        assert {p.project_id for p in store.snapshot().projects} == {f"prj-{s}" for s in _LEGACY}
    finally:
        engine.dispose()


def test_the_panel_load_and_the_sandbox_keep_the_cli_seed(tmp_path: Path) -> None:
    assert cli.main(["demo", "--data-dir", str(tmp_path), "--seed", "42", "--end", END]) == 0
    engine = open_state(state_path(tmp_path))
    try:
        assert demo_seed(engine) == 42
        load_demo(tmp_path, engine)  # the panel's load: no conflict with the apps --seed 42 registered
        assert {p.project_id for p in ProjectStore(engine).snapshot().projects} == {
            p.project_id for p in build_identity(42).projects
        }
        sandbox = DemoSandbox(lambda: engine)
        seeded = {c.campaign_id for c in build_identity(42).campaigns}
        assert {c.campaign_id for c in sandbox.identity().campaigns} == seeded
        assert seeded != {c.campaign_id for c in build_identity(DEFAULT_SEED).campaigns}
    finally:
        engine.dispose()


def test_a_rerun_with_another_seed_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["demo", "--data-dir", str(tmp_path), "--seed", "42", "--end", END]) == 0
    assert cli.main(["demo", "--data-dir", str(tmp_path), "--seed", "7"]) == 2
    assert "seed" in capsys.readouterr().err
    assert cli.main(["demo", "--data-dir", str(tmp_path)]) == 0  # no --seed: the stored one


def test_a_folder_without_a_stored_seed_takes_the_truths_file_seed(tmp_path: Path) -> None:
    assert cli.main(["demo", "--data-dir", str(tmp_path), "--seed", "42", "--end", END]) == 0
    engine = open_state(state_path(tmp_path))
    try:
        demo = dict(get_setting(engine, DEMO_KEY) or {})
        demo.pop("seed", None)
        set_setting(engine, DEMO_KEY, demo)  # a state written before the seed was stored
        assert demo_seed(engine) is None
        load_demo(tmp_path, engine)
        assert demo_seed(engine) == 42
    finally:
        engine.dispose()
