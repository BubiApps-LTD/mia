#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""gitleaks half of secrets:test (S-01).

Default: scan the git history of this repository and a snapshot of the working tree (tracked plus
untracked, non-ignored files, so uncommitted changes are covered too). ``--dir PATH`` scans one directory
instead (used by the planted-secret probe in ``backend/tests/gates/test_secrets.py``).

gitleaks comes from PATH when installed, else from the pinned container image. Exit codes: 0 no leak,
1 leak found, 3 NOT RUN (neither a gitleaks binary nor a Docker daemon is available).
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "ghcr.io/gitleaks/gitleaks:v8.28.0"
NOT_RUN = 3


def _docker_ok() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0


def _run(args: list[str], mounts: list[Path]) -> int:
    """Run gitleaks with ``args``; every path in ``mounts`` is visible read-only at the same path."""
    binary = shutil.which("gitleaks")
    if binary:
        cmd = [binary, *args]
    elif _docker_ok():
        cmd = ["docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}"]
        for m in dict.fromkeys(mounts):
            cmd += ["-v", f"{m}:{m}:ro"]
        cmd += [IMAGE, *args]
    else:
        print("NOT RUN: gitleaks needs a gitleaks binary on PATH or a reachable Docker daemon", file=sys.stderr)
        return NOT_RUN
    return subprocess.run(cmd, check=False).returncode  # noqa: S603 - fixed tool, fixed arguments


def scan_dir(path: Path) -> int:
    path = path.resolve()
    return _run(["dir", "--redact", "--no-banner", "--exit-code", "1", str(path)], [path])


def scan_repo() -> int:
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    history = _run(
        ["git", "--redact", "--no-banner", "--exit-code", "1", str(ROOT)], [Path(common), ROOT]
    )
    if history == NOT_RUN:
        return NOT_RUN
    files = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.split(b"\0")
    with tempfile.TemporaryDirectory(prefix="mia-gitleaks-") as tmp:
        snapshot = Path(tmp)
        for raw in files:
            if not raw:
                continue
            rel = raw.decode()
            src = ROOT / rel
            if not src.is_file() or src.is_symlink():
                continue  # deleted in the working tree, or a symlink
            dst = snapshot / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        tree = scan_dir(snapshot)
    if NOT_RUN in (history, tree):
        return NOT_RUN
    return 1 if history or tree else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, help="scan this directory instead of the repository")
    ns = parser.parse_args()
    rc = scan_dir(ns.dir) if ns.dir else scan_repo()
    print({0: "gitleaks: no leaks", 1: "gitleaks: LEAK FOUND", NOT_RUN: "gitleaks: NOT RUN"}.get(rc, f"rc={rc}"))
    return rc


if __name__ == "__main__":
    sys.exit(main())
