# SPDX-License-Identifier: AGPL-3.0-only

"""P21 review r1: the documented master key backup command never makes a world-readable copy.

README.md and docs/operations/backup-restore.md show a one-line copy of the key out of the key volume. A
plain shell redirection creates the file with the operator's umask (``0644`` under the usual ``022``), so the
raw key was readable by every local user. Each documented line runs here under umask 022 with a stub docker.
P21 review r2: re-running the line to refresh a backup left by the old command (mode ``0644``) must narrow it
too; a redirection into an existing file keeps that file's mode.
P25.39: the line writes the backup into the home folder, never into the folder it runs in (the README runs it
in the git checkout), and the checkout ignores every ``mia_master_key*`` file.
"""

import fnmatch
import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
DOCS = (
    "README.md",
    "docs/quickstart.md",
    "docs/operations/deployment.md",
    "docs/operations/backup-restore.md",
)
COMMAND = re.compile(r"`([^`]*docker exec mia cat /keys/mia_master_key[^`]*)`")
BLOCK = re.compile(r"```bash\n([^`]*docker exec mia cat /keys/mia_master_key[^`]*)```")


def _commands() -> list[tuple[str, str]]:
    found = []
    for doc in DOCS:
        text = (ROOT / doc).read_text(encoding="utf-8")
        blocks = BLOCK.findall(text)
        inline = COMMAND.findall(BLOCK.sub("", text))
        found += [(doc, m.strip()) for m in blocks + inline]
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
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "HOME": str(work)}
    elsewhere = tmp_path / "checkout"
    elsewhere.mkdir()
    done = subprocess.run(  # noqa: S603 - the documented line, run against a stub docker
        ["/bin/sh", "-c", f"umask 022; {command}"], cwd=elsewhere, env=env, capture_output=True, check=False
    )
    assert list(elsewhere.iterdir()) == [], (doc, command)  # nothing lands in the folder it ran in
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
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "HOME": str(work)}
    # The backup the old command left: the same file name, mode 0644 under umask 022.
    [name] = re.findall(r">\s*([^\s)]+)", command)
    old = work / Path(name).name
    old.write_bytes(b"OLDBYTES")
    old.chmod(0o644)
    elsewhere = tmp_path / "checkout"
    elsewhere.mkdir()
    done = subprocess.run(  # noqa: S603 - the documented line, run against a stub docker
        ["/bin/sh", "-c", f"umask 022; {command}"], cwd=elsewhere, env=env, capture_output=True, check=False
    )
    assert list(elsewhere.iterdir()) == [], (doc, command)  # nothing lands in the folder it ran in
    assert done.returncode == 0, (doc, done.stderr)
    [backup] = list(work.iterdir())
    assert backup.read_bytes() == b"NEWBYTES"
    assert stat.S_IMODE(backup.stat().st_mode) & 0o077 == 0, (doc, command, oct(backup.stat().st_mode))


@pytest.mark.parametrize(("doc", "command"), _commands())
def test_the_backup_never_takes_the_name_of_the_host_key(doc: str, command: str) -> None:
    # ADR-0062: deploy/compose.yaml mounts the file `mia_master_key` beside it as the install's key. A backup
    # by that name, written in that folder (README step 1 ends there), would replace the compose key.
    [name] = re.findall(r">\s*([^\s)]+)", command)
    assert Path(name).name != "mia_master_key", (doc, command)


@pytest.mark.parametrize(("doc", "command"), _commands())
def test_the_backup_goes_to_the_home_folder(doc: str, command: str) -> None:
    names = re.findall(r"(?:touch|chmod 600|>)\s*([^\s)]+)", command)
    assert names, (doc, command)
    assert all(name.startswith("~/") for name in names), (doc, command)


def test_the_checkout_ignores_every_master_key_file() -> None:
    patterns = [
        line.strip()
        for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    for name in ("mia_master_key", "mia_master_key.backup", "mia_master_key.backup.Xa81Qz"):
        assert any(fnmatch.fnmatch(name, p) for p in patterns), (name, patterns)
