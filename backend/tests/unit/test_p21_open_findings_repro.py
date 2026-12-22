# SPDX-License-Identifier: AGPL-3.0-only
"""Repro for the P21 review findings P21-R0-1 and P21-R2-1, kept as their regression test (ADR-0062)."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
DOCKER = shutil.which("docker")
GIT = shutil.which("git") or "/usr/bin/git"
BASE = "36aaef293ba3742c079aceb6f99ed5ac65a4bda4"  # the branch point, before P21.01
pytestmark = pytest.mark.skipif(DOCKER is None, reason="needs docker compose")


def _compose_json(folder: Path, env: dict[str, str] | None = None) -> dict[str, Any]:
    out = subprocess.run(  # noqa: S603 - the real Compose on a test folder
        [str(DOCKER), "compose", "config", "--format", "json"],
        cwd=folder,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **(env or {})},
    )
    parsed: dict[str, Any] = json.loads(out.stdout)
    return parsed


def test_r0_1_source_checkout_upgrade_still_mounts_the_existing_host_key(tmp_path: Path) -> None:
    # The BASE README install: clone, `cd mia/deploy`, create ./mia_master_key, `docker compose up`.
    deploy = tmp_path / "mia" / "deploy"
    deploy.mkdir(parents=True)
    (deploy / "mia_master_key").write_bytes(os.urandom(32))
    base = subprocess.run(  # noqa: S603 - git show of the BASE compose file
        [GIT, "-C", str(REPO), "show", f"{BASE}:deploy/compose.yaml"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    (deploy / "compose.yaml").write_text(base)
    assert "mia_master_key" in json.dumps(_compose_json(deploy)["services"]["mia"].get("secrets", []))
    # `git pull` then the same `docker compose up -d --build --wait`: the new compose file, no install.sh run.
    shutil.copy(REPO / "deploy" / "compose.yaml", deploy / "compose.yaml")
    mia = _compose_json(deploy)["services"]["mia"]
    assert "mia_master_key" in json.dumps(mia.get("secrets", [])), (
        "after the upgrade the existing host key is no longer mounted; /keys is the empty volume: "
        + json.dumps(mia.get("volumes"))
    )


def test_r2_1_installer_compose_calls_ignore_a_foreign_compose_file(tmp_path: Path) -> None:
    mia_dir = tmp_path / "mia"
    other = tmp_path / "other"
    mia_dir.mkdir()
    other.mkdir()
    shutil.copy(REPO / "deploy" / "compose.yaml", mia_dir / "compose.yaml")
    (other / "compose.yaml").write_text("services:\n  web:\n    image: nginx\n")
    script = (REPO / "deploy" / "install.sh").read_text()
    found = re.search(r"^dc\(\) \{.*\}$", script, flags=re.M)
    assert found is not None, "install.sh defines no one-line dc()"
    dc_def = found.group(0)
    out = subprocess.run(  # noqa: S603 - the installer's own dc() under POSIX sh
        ["/bin/sh", "-c", f'{dc_def}\nMIA_DIR="$1"\ndc config --services', "sh", str(mia_dir)],
        capture_output=True,
        text=True,
        env={**os.environ, "COMPOSE_FILE": str(other / "compose.yaml")},
    )
    services = out.stdout.split()
    assert "mia" in services, f"the installer's dc() resolves to the foreign stack: {services} {out.stderr}"
