# SPDX-License-Identifier: AGPL-3.0-only

"""ripgrep over a local clone (P8.03, ADR-0019): ``repo_search`` never calls the GitHub code search API.

The binary is the ``ripgrep`` wheel's ``rg`` in MIA's virtualenv (a locked dependency, so the image and
the tests run the same version). A local child process, not a network path (listed in the ``egress:test``
inventory for its ``subprocess`` import): ``rg --json`` runs in the clone with a scrubbed environment (no
``RIPGREP_CONFIG_PATH``, ``--no-config``),
never follows a symlink, skips binary files and files over the size limit, searches hidden files but never
``.git``, and gets an exclusion glob for every read deny list pattern (S-04; the caller filters again).
The pattern is passed with ``--regexp=`` so it can never be read as an option; ripgrep's regex engine has
no backtracking, so a hostile pattern cannot run away. Output is read as a stream and the process is
stopped once ``limit`` matches are in or after ``TIMEOUT_SECONDS``. A file keeps at most ``PER_FILE``
matching lines; ripgrep is asked for one more so a file cut by that cap is reported (P8.05), never passed
off as a complete answer.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

__all__ = ["PER_FILE", "TIMEOUT_SECONDS", "RipgrepError", "SearchHit", "SearchResult", "run_ripgrep"]

TIMEOUT_SECONDS: Final = 30.0
MAX_COLUMNS: Final = 2_000
PER_FILE: Final = 50


class RipgrepError(Exception):
    """ripgrep is missing, the pattern is invalid or the search failed; the message is safe to show."""


@dataclass(frozen=True)
class SearchHit:
    path: str
    line: int
    text: str
    match: bool
    """True for a matching line, False for a context line."""


@dataclass(frozen=True)
class SearchResult:
    hits: list[SearchHit]
    more: bool
    """True when more than ``limit`` lines matched."""
    capped: tuple[str, ...]
    """Files (in ripgrep's path form) with more than ``PER_FILE`` matching lines; only the first are kept."""


def find_rg() -> str | None:
    """The ``rg`` of the ``ripgrep`` wheel next to the interpreter (the image's venv), else one on PATH."""
    beside = Path(sys.executable).parent / "rg"
    if beside.is_file() and os.access(beside, os.X_OK):
        return str(beside)
    return shutil.which("rg")


def _text(part: object) -> str | None:
    if isinstance(part, dict) and isinstance(part.get("text"), str):
        return str(part["text"])
    return None  # non-UTF-8 bytes (``{"bytes": ...}``) are skipped


def run_ripgrep(
    cwd: Path,
    pattern: str,
    *,
    roots: Sequence[str],
    include: Sequence[str] = (),
    exclude: Sequence[str] = (),
    fixed_strings: bool = False,
    case_insensitive: bool = False,
    context: int = 0,
    limit: int = 50,
    max_filesize: int = 2_000_000,
    rg: str | None = None,
    timeout: float = TIMEOUT_SECONDS,
) -> SearchResult:
    """Matching lines (with ``context`` lines around them), whether ``limit`` cut them and which files the
    per-file cap cut."""
    binary = rg or find_rg()
    if binary is None:
        raise RipgrepError("ripgrep (rg) is not installed; repo_search needs it")
    argv = [
        binary,
        "--json",
        "--no-config",
        "--hidden",
        "--no-follow",
        "--no-messages",
        "--glob-case-insensitive",
        f"--max-filesize={max_filesize}",
        f"--max-columns={MAX_COLUMNS}",
        f"--max-count={PER_FILE + 1}",  # the extra match only reveals the cap
        "--sort=path",
    ]
    if fixed_strings:
        argv.append("--fixed-strings")
    if case_insensitive:
        argv.append("--ignore-case")
    if context:
        argv.append(f"--context={context}")
    argv += [f"--glob={g}" for g in include]
    argv += [f"--glob={g}" for g in exclude]
    argv += [f"--regexp={pattern}", "--", *roots]
    env = {"PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    try:
        proc = subprocess.Popen(  # noqa: S603 - fixed rg binary, options built here, no shell
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        raise RipgrepError(f"ripgrep could not be started: {exc.strerror or exc}") from exc
    timer = threading.Timer(timeout, proc.kill)
    timer.start()
    hits: list[SearchHit] = []
    matches = 0
    more = False
    pending: list[SearchHit] = []  # context lines read after the limit was reached
    per_file: dict[str, int] = {}
    last_kept: dict[str, int] = {}  # line of the last kept match per file
    capped: list[str] = []
    try:
        assert proc.stdout is not None  # noqa: S101 - PIPE
        for raw in proc.stdout:
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            kind = event.get("type")
            if kind not in ("match", "context"):
                continue
            data = event.get("data") or {}
            path = _text(data.get("path"))
            line_text = _text(data.get("lines"))
            number = data.get("line_number")
            if path is None or line_text is None or not isinstance(number, int):
                continue
            hit = SearchHit(path, number, line_text.rstrip("\r\n"), kind == "match")
            if per_file.get(path, 0) >= PER_FILE:  # past the per-file cap: trailing context of the last only
                if hit.match and path not in capped:
                    capped.append(path)
                if hit.match or number > last_kept[path] + context:
                    continue
            elif hit.match and matches < limit:
                per_file[path] = per_file.get(path, 0) + 1
                last_kept[path] = number
            if matches < limit:
                hits.append(hit)
                matches += hit.match
            elif hit.match:
                more = True
                break
            else:
                pending.append(hit)
        if hits:  # trailing context of the last kept match only
            last = next(h for h in reversed(hits) if h.match) if matches else hits[-1]
            hits.extend(
                h for h in pending if h.path == last.path and last.line < h.line <= last.line + context
            )
    finally:
        if proc.poll() is None:
            proc.kill()
        _, err = proc.communicate()
        timed_out = not timer.is_alive() and proc.returncode not in (0, 1) and not more
        timer.cancel()
    if timed_out:
        raise RipgrepError(
            f"the search did not finish within {int(timeout)} seconds; narrow the path or glob"
        )
    if not more and proc.returncode not in (0, 1):
        message = err.decode("utf-8", errors="replace").strip().splitlines()
        detail = " | ".join(m.strip() for m in message if m.strip())[:500] or "no output"
        raise RipgrepError(f"the search failed: {detail}")
    return SearchResult(hits, more, tuple(capped))
