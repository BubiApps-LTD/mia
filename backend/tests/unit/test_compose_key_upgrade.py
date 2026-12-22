# SPDX-License-Identifier: AGPL-3.0-only
"""P21.09: `deploy/compose.yaml` keeps the file secret of the compose install made before P21.

Closes P21-R0-1 (a plain `git pull` and `docker compose up` of an existing install must mount the same key),
P21-FIX-1 (a legacy folder of mode 0700 with a backup file beside the key) and P21-FIX-3 (no test reads git
history: the compose file of `main` before P21 is the checked-in fixture `compose_before_p21.yaml`, a byte
copy of `deploy/compose.yaml` at `368fda6b`). The key volume `mia-keys` is the one-line `docker run` path
only. The installer's `dc()` names one compose file, so a `COMPOSE_FILE` never picks another stack (P21-R2-1).
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
COMPOSE = REPO / "deploy" / "compose.yaml"
BEFORE = REPO / "backend" / "tests" / "fixtures" / "compose_before_p21.yaml"
DOCKER = shutil.which("docker")
needs_compose = pytest.mark.skipif(DOCKER is None, reason="NOT RUN: needs docker compose")


def _load(path: Path) -> dict[str, Any]:
    parsed: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return parsed


def _volume_target(entry: str | dict[str, Any]) -> str:
    if isinstance(entry, dict):
        return str(entry.get("target", ""))
    parts = entry.split(":")
    return parts[1] if len(parts) > 1 else parts[0]


def test_the_key_handling_equals_the_compose_file_before_p21() -> None:
    now, before = _load(COMPOSE), _load(BEFORE)
    assert now["services"]["mia"].get("secrets") == before["services"]["mia"].get("secrets")
    assert now.get("secrets") == before.get("secrets")
    assert sorted(now.get("volumes", {})) == sorted(before.get("volumes", {}))
    targets = [_volume_target(v) for v in now["services"]["mia"].get("volumes", [])]
    assert "/keys" not in targets, f"the compose file mounts a key volume at /keys: {targets}"


def _secret_file(folder: Path, compose: Path, env: dict[str, str] | None = None) -> str:
    shutil.copy(compose, folder / "compose.yaml")
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("MIA_", "COMPOSE_"))}
    out = subprocess.run(  # noqa: S603 - the real Compose on a test folder
        [str(DOCKER), "compose", "config", "--format", "json"],
        cwd=folder,
        capture_output=True,
        text=True,
        check=True,
        env={**clean, **(env or {})},
    )
    conf: dict[str, Any] = json.loads(out.stdout)
    assert [s["source"] for s in conf["services"]["mia"]["secrets"]] == ["mia_master_key"], conf
    return str(conf["secrets"]["mia_master_key"]["file"])


def _legacy_folder(tmp_path: Path, *extra: str) -> Path:
    # The folder `install.sh` of `main` made: mode 0700, the key mia_master_key (0400) beside compose.yaml.
    folder = tmp_path / "mia"
    folder.mkdir()
    key = folder / "mia_master_key"
    key.write_bytes(os.urandom(32))
    key.chmod(0o400)
    for name in extra:
        (folder / name).write_bytes(os.urandom(32))
    folder.chmod(0o700)
    return folder


@needs_compose
def test_a_0700_folder_with_its_key_resolves_the_secret_to_that_file(tmp_path: Path) -> None:
    folder = _legacy_folder(tmp_path)
    key = str(folder / "mia_master_key")
    assert _secret_file(folder, BEFORE) == key
    assert _secret_file(folder, COMPOSE) == key


@needs_compose
def test_a_backup_file_beside_the_key_changes_nothing(tmp_path: Path) -> None:
    # P21-FIX-1: a backup beside the compose file is neither the secret nor a reason to skip the key file.
    folder = _legacy_folder(tmp_path, "mia_master_key.backup")
    key = str(folder / "mia_master_key")
    assert _secret_file(folder, BEFORE) == key
    assert _secret_file(folder, COMPOSE) == key


@needs_compose
def test_mia_master_key_file_names_the_key_elsewhere(tmp_path: Path) -> None:
    folder = _legacy_folder(tmp_path)
    elsewhere = tmp_path / "elsewhere" / "key"
    elsewhere.parent.mkdir()
    elsewhere.write_bytes(os.urandom(32))
    env = {"MIA_MASTER_KEY_FILE": str(elsewhere)}
    assert _secret_file(folder, BEFORE, env) == str(elsewhere)
    assert _secret_file(folder, COMPOSE, env) == str(elsewhere)


def test_installer_compose_calls_name_only_its_compose_file(tmp_path: Path) -> None:
    script = (REPO / "deploy" / "install.sh").read_text(encoding="utf-8")
    found = re.search(r"^dc\(\) \{.*\}$", script, flags=re.M)
    assert found is not None, "install.sh defines no one-line dc()"
    dc_def = found.group(0)
    assert dc_def.count("-f ") == 1, dc_def
    assert '-f "$MIA_DIR/compose.yaml"' in dc_def, dc_def
    assert "override" not in script, "install.sh still writes or loads a compose override"
    if DOCKER is None:
        return
    mia_dir, other = tmp_path / "mia", tmp_path / "other"
    mia_dir.mkdir()
    other.mkdir()
    shutil.copy(COMPOSE, mia_dir / "compose.yaml")
    (other / "compose.yaml").write_text("services:\n  web:\n    image: nginx\n", encoding="utf-8")
    out = subprocess.run(  # noqa: S603 - the installer's own dc() under POSIX sh
        ["/bin/sh", "-c", f'{dc_def}\nMIA_DIR="$1"\ndc config --services', "sh", str(mia_dir)],
        capture_output=True,
        text=True,
        env={**os.environ, "COMPOSE_FILE": str(other / "compose.yaml")},
        check=False,
    )
    assert out.stdout.split() == ["mia"], f"dc() resolves elsewhere: {out.stdout} {out.stderr}"
