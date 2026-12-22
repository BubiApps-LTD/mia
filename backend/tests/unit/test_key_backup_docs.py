# SPDX-License-Identifier: AGPL-3.0-only

"""P21 review r1: the documented master key backup command never makes a world-readable copy.

README.md and docs/operations/backup-restore.md show a one-line copy of the key out of the key volume. A
plain shell redirection creates the file with the operator's umask (``0644`` under the usual ``022``), so the
raw key was readable by every local user. Each documented line runs here under umask 022 with a stub docker.
P21 review r2: re-running the line to refresh a backup left by the old command (mode ``0644``) must narrow it
too; a redirection into an existing file keeps that file's mode.
"""

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
DOCS = ("README.md", "docs/operations/backup-restore.md")
COMMAND = re.compile(r"`([^`]*docker exec mia cat /keys/mia_master_key[^`]*)`")


def _commands() -> list[tuple[str, str]]:
    found = [(doc, m) for doc in DOCS for m in COMMAND.findall((ROOT / doc).read_text(encoding="utf-8"))]
    assert {doc for doc, _ in found} == set(DOCS), found
    return found


@pytest.mark.parametrize(("doc", "command"), _commands())
def test_the_documented_key_backup_is_readable_by_its_owner_only(
    doc: str, command: str, tmp_path: Path
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text("#!/bin/sh\nprintf KEYBYTES\n", encoding="utf-8")
    docker.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    done = subprocess.run(  # noqa: S603 - the documented line, run against a stub docker
        ["/bin/sh", "-c", f"umask 022; {command}"], cwd=work, env=env, capture_output=True, check=False
    )
    assert done.returncode == 0, (doc, done.stderr)
    [backup] = list(work.iterdir())
    assert backup.read_bytes() == b"KEYBYTES"
    assert stat.S_IMODE(backup.stat().st_mode) & 0o077 == 0, (doc, command, oct(backup.stat().st_mode))


@pytest.mark.parametrize(("doc", "command"), _commands())
def test_refreshing_an_old_world_readable_backup_narrows_it(doc: str, command: str, tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text("#!/bin/sh\nprintf NEWBYTES\n", encoding="utf-8")
    docker.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    # The backup the old command left: the same file name, mode 0644 under umask 022.
    [name] = re.findall(r">\s*([^\s)]+)", command)
    (work / name).write_bytes(b"OLDBYTES")
    (work / name).chmod(0o644)
    done = subprocess.run(  # noqa: S603 - the documented line, run against a stub docker
        ["/bin/sh", "-c", f"umask 022; {command}"], cwd=work, env=env, capture_output=True, check=False
    )
    assert done.returncode == 0, (doc, done.stderr)
    [backup] = list(work.iterdir())
    assert backup.read_bytes() == b"NEWBYTES"
    assert stat.S_IMODE(backup.stat().st_mode) & 0o077 == 0, (doc, command, oct(backup.stat().st_mode))


@pytest.mark.parametrize(("doc", "command"), _commands())
def test_the_backup_never_takes_the_name_of_the_host_key(doc: str, command: str) -> None:
    # P21 root cause (ADR-0062): deploy/compose.yaml mounts its folder and MIA reads a file `mia_master_key`
    # there as the install's key. A backup by that name, written in that folder (README step 1 ends there),
    # would become the key of the next start: unreadable for uid 10001 (mode 0600, the operator's) or stale.
    [name] = re.findall(r">\s*([^\s)]+)", command)
    assert Path(name).name != "mia_master_key", (doc, command)
