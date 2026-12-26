# SPDX-License-Identifier: AGPL-3.0-only

"""The demo repository (P22.05, ADR-0059 D4): a local git copy of the recipe app that ``mia demo`` writes.

The recipe app's code lives in ``mia/demo/repo/<slug>/``: ``tree/`` holds the files at HEAD and
``history.yaml`` the commits (author date with its UTC offset, subject, and the files each commit changes).
A change is ``tree`` (the file as in ``tree/``), ``delete``, ``{text: ...}`` (the whole file) or
``{replace: [[old, new], ...]}`` applied to the file as the commit before left it (``from: tree`` starts
from the HEAD file instead); each ``old`` must occur exactly once. Replaying the history must end on
exactly ``tree/``, so the fixture cannot drift from its own HEAD.

**Writer.** ``write_demo_repository`` writes the history into ``<data>/repos/<owner>/<name>`` with a
standard-library loose-object writer (zlib + SHA-1: blobs, trees, commits, ``refs/heads/main``, ``HEAD``,
a ``config`` with no remote, no hooks folder, no ``git`` subprocess), plus the working tree at HEAD. The
commit dates are the reference dates moved by the story shift (``mia.demo.story.calendar``), so two runs with
the same window give the same commit hashes. It then binds the repository to the recipe project through the
demo's GitHub connection, records it in ``demo.repositories`` first (so the binding never sets
``setup.real_data_seen``) and writes a ``repo_syncs`` record with the HEAD commit, which is what the
``repo_*`` read tools need.

**Never overwritten.** A second run with the same HEAD writes nothing. A folder at the target path that is
not the demo's own copy (another HEAD, or not a git folder) and a binding of the same name that is not the
demo's are left untouched, and the outcome says so (``mia demo`` prints it).

**The planner skips it.** ``mia.repos.sync.RepoSync`` leaves repositories in ``demo.repositories`` out of
the hourly plan and never prunes them; ``sync_request`` answers ``DEMO_NOTE`` and queues nothing.

MIA never writes to a repository it syncs; the demo writes its own local copy.
"""

import hashlib
import os
import secrets
import shutil
import struct
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Final

import yaml

from mia.demo.identity import STORY_PROJECT_ID, repository_name
from mia.repos.sync import DEMO_NOTE, DEMO_SYNC, PARTIAL_DIR
from mia.state.demo import demo_connections, demo_repositories, mark_demo_repositories
from mia.state.projects import ProjectStore
from mia.state.repos import RepoSyncStore

__all__ = [
    "DEMO_GITHUB_CONNECTION",
    "DEMO_NOTE",
    "DEMO_REPO",
    "DEMO_SLUG",
    "DEMO_SYNC",
    "DemoRepoOutcome",
    "RepoBuild",
    "build_repository",
    "load_history",
    "story_facts",
    "write_demo_repository",
]

DEMO_SLUG: Final = STORY_PROJECT_ID.removeprefix("prj-")
DEMO_REPO: Final = repository_name(DEMO_SLUG)
"""``demo-studio/<recipe slug>``: the one demo repository."""
DEMO_GITHUB_CONNECTION: Final = "conn-github-demo"
"""The demo's GitHub connection ("Demo Studio · GitHub"): created and marked by ``register_projects``."""
DEMO_GITHUB_NAME: Final = "Demo Studio · GitHub"
BRANCH: Final = "main"
FIXTURES: Final = Path(__file__).with_name("repo")
_GIT_CONFIG: Final = b"[core]\n\trepositoryformatversion = 0\n\tfilemode = false\n\tbare = false\n"


class DemoRepoError(Exception):
    """The fixture is malformed (a bug in the shipped data, never a user condition)."""


@dataclass(frozen=True)
class Commit:
    when: datetime
    subject: str
    changes: Mapping[str, Any]
    pr: int | None


@dataclass(frozen=True)
class History:
    slug: str
    author: str
    commits: tuple[Commit, ...]
    tree: Mapping[str, bytes]


@dataclass(frozen=True)
class RepoBuild:
    head: str
    commits: int
    objects: Mapping[str, bytes]
    """SHA-1 -> the uncompressed object (header and body)."""
    files: Mapping[str, bytes]
    """The working tree at HEAD."""
    log: tuple[tuple[str, datetime, str, tuple[str, ...]], ...]
    """(sha, author date, subject, changed paths) per commit, oldest first."""


@dataclass(frozen=True)
class DemoRepoOutcome:
    status: str
    """``written``, ``unchanged``, ``refused`` or ``no_story`` (the window is shorter than the story)."""
    repo: str
    message: str
    head: str | None = None


def _safe_path(path: object) -> str:
    if not isinstance(path, str) or not path:
        raise DemoRepoError(f"bad fixture path {path!r}")
    parts = PurePosixPath(path).parts
    if path.startswith("/") or "\\" in path or any(p in ("", ".", "..", ".git") for p in parts):
        raise DemoRepoError(f"bad fixture path {path!r}")
    return path


def _read_tree(root: Path) -> dict[str, bytes]:
    out = {}
    for item in sorted(root.rglob("*")):
        if item.is_file():
            out[_safe_path(item.relative_to(root).as_posix())] = item.read_bytes()
    return out


def load_history(slug: str = DEMO_SLUG) -> History:
    """The fixture of ``slug``: its HEAD files and its commits (reference dates)."""
    folder = FIXTURES / slug
    doc = yaml.safe_load((folder / "history.yaml").read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or not isinstance(doc.get("commits"), list):
        raise DemoRepoError("history.yaml needs an author and a commits list")
    commits = []
    for raw in doc["commits"]:
        when = datetime.fromisoformat(str(raw["date"]))
        if when.tzinfo is None:
            raise DemoRepoError(f"commit {raw['subject']!r}: the date needs its UTC offset")
        changes = raw.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise DemoRepoError(f"commit {raw['subject']!r}: no changes")
        commits.append(Commit(when, str(raw["subject"]), {_safe_path(k): v for k, v in changes.items()},
                              raw.get("pr")))  # fmt: skip
    return History(slug, str(doc["author"]), tuple(commits), _read_tree(folder / "tree"))


def _apply(current: bytes | None, change: object, head: bytes | None, where: str) -> bytes | None:
    if change == "tree":
        if head is None:
            raise DemoRepoError(f"{where}: not in tree/")
        return head
    if change == "delete":
        return None
    if not isinstance(change, dict):
        raise DemoRepoError(f"{where}: unknown change {change!r}")
    if "text" in change:
        return str(change["text"]).encode("utf-8")
    base = head if change.get("from") == "tree" else current
    if base is None:
        raise DemoRepoError(f"{where}: nothing to edit")
    text = base.decode("utf-8")
    for pair in change.get("replace", ()):
        old, new = (str(v) for v in pair)
        if text.count(old) != 1:
            raise DemoRepoError(f"{where}: {old[:60]!r} occurs {text.count(old)} times, not once")
        text = text.replace(old, new)
    return text.encode("utf-8")


def _object(kind: str, body: bytes, objects: dict[str, bytes]) -> str:
    raw = f"{kind} {len(body)}".encode() + b"\0" + body
    sha = hashlib.sha1(raw, usedforsecurity=False).hexdigest()
    objects[sha] = raw
    return sha


def _tree(files: Mapping[str, bytes], objects: dict[str, bytes]) -> str:
    """The tree object of ``files`` (nested), in git's order: a folder sorts as its name plus ``/``."""
    blobs: dict[str, bytes] = {}
    folders: dict[str, dict[str, bytes]] = {}
    for path, data in files.items():
        head, _, rest = path.partition("/")
        if rest:
            folders.setdefault(head, {})[rest] = data
        else:
            blobs[head] = data
    entries = [(name, b"100644", _object("blob", data, objects)) for name, data in blobs.items()]
    entries += [(name + "/", b"40000", _tree(sub, objects)) for name, sub in folders.items()]
    body = b"".join(
        mode + b" " + name.rstrip("/").encode() + b"\0" + bytes.fromhex(sha)
        for name, mode, sha in sorted(entries, key=lambda e: e[0].encode())
    )
    return _object("tree", body, objects)


def _stamp(when: datetime) -> str:
    offset = when.utcoffset() or timedelta(0)
    minutes = int(offset.total_seconds()) // 60
    sign = "+" if minutes >= 0 else "-"
    return f"{int(when.timestamp())} {sign}{abs(minutes) // 60:02d}{abs(minutes) % 60:02d}"


def build_repository(shift_days: int, history: History | None = None) -> RepoBuild:
    """Replay the history with every date moved by ``shift_days``; pure: the same input, the same hashes."""
    history = history or load_history()
    files: dict[str, bytes] = {}
    objects: dict[str, bytes] = {}
    parent: str | None = None
    log = []
    for commit in history.commits:
        for path, change in commit.changes.items():
            new = _apply(files.get(path), change, history.tree.get(path), f"{commit.subject!r} {path}")
            if new is None:
                files.pop(path, None)
            else:
                files[path] = new
        when = commit.when + timedelta(days=shift_days)
        signature = f"{history.author} {_stamp(when)}"
        body = f"tree {_tree(files, objects)}\n"
        body += f"parent {parent}\n" if parent else ""
        body += f"author {signature}\ncommitter {signature}\n\n{commit.subject}\n"
        parent = _object("commit", body.encode("utf-8"), objects)
        log.append((parent, when, commit.subject, tuple(sorted(commit.changes))))
    if parent is None:
        raise DemoRepoError("the history has no commit")
    if files != dict(history.tree):
        drift = sorted(set(files) ^ set(history.tree))
        drift = drift or sorted(p for p in files if files[p] != history.tree[p])
        raise DemoRepoError(f"replaying history.yaml does not end on tree/: {', '.join(drift)}")
    return RepoBuild(parent, len(history.commits), objects, dict(files), tuple(log))


def story_facts(shift_days: int, history: History | None = None) -> dict[str, Any]:
    """``stories.recipe.repository`` of the known truths: seeded fixture facts (never computed, U-01).

    J-06: ``(#212)`` in the subject is the pull-request number of a squash merge, so text says "PR #212"."""
    history = history or load_history()
    story = next(c for c in history.commits if c.pr is not None)
    head_file, guard_file = "src/paywall/usePaywallPackages.ts", "src/paywall/PaywallScreen.tsx"

    def line_of(path: str, start: str) -> str:
        lines = history.tree[path].decode("utf-8").splitlines()
        return next(line.strip() for line in lines if line.strip().startswith(start))

    return {
        "repo": DEMO_REPO,
        "branch": BRANCH,
        "commits": len(history.commits),
        "pr_number": story.pr,
        "commit_subject": story.subject,
        "commit_date": (story.when + timedelta(days=shift_days)).date().isoformat(),
        "commit_paths": sorted(story.changes),
        "bug_file": head_file,
        "bug_line": line_of(head_file, "const TRIAL_PRODUCT_ID"),
        "guard_file": guard_file,
        "guard_line": line_of(guard_file, "if (!selected) return"),
    }


def _index(files: Mapping[str, bytes]) -> bytes:
    """A version-2 index of the HEAD files with zero stat data (git re-checks them by content), so ``git
    status`` in the copy is clean and two runs write the same bytes."""
    body = b"DIRC" + struct.pack(">II", 2, len(files))
    for path in sorted(files, key=lambda p: p.encode()):
        data = files[path]
        name = path.encode()
        sha = hashlib.sha1(f"blob {len(data)}".encode() + b"\0" + data, usedforsecurity=False).digest()
        entry = struct.pack(">10I", 0, 0, 0, 0, 0, 0, 0o100644, 0, 0, len(data)) + sha
        entry += struct.pack(">H", min(len(name), 0xFFF)) + name
        entry += b"\0" * (8 - len(entry) % 8)
        body += entry
    return body + hashlib.sha1(body, usedforsecurity=False).digest()


def _head_of(folder: Path) -> str | None:
    ref = folder / ".git" / "refs" / "heads" / BRANCH
    try:
        return ref.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None


def _write_folder(dest: Path, build: RepoBuild, repos_dir: Path) -> None:
    """The repository into a staging folder, renamed into place only when complete."""
    partial = repos_dir / PARTIAL_DIR
    partial.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = partial / f"demo-{secrets.token_hex(4)}"
    try:
        git = tmp / ".git"
        for sub in ("objects", "refs/heads", "refs/tags"):
            (git / sub).mkdir(mode=0o700, parents=True)
        for sha, raw in build.objects.items():
            loose = git / "objects" / sha[:2] / sha[2:]
            loose.parent.mkdir(mode=0o700, exist_ok=True)
            loose.write_bytes(zlib.compress(raw, 9))
        (git / "HEAD").write_bytes(f"ref: refs/heads/{BRANCH}\n".encode())
        (git / "refs" / "heads" / BRANCH).write_bytes(f"{build.head}\n".encode())
        (git / "config").write_bytes(_GIT_CONFIG)
        (git / "index").write_bytes(_index(build.files))
        for path, data in build.files.items():
            target = tmp.joinpath(*PurePosixPath(path).parts)
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            target.write_bytes(data)
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.rename(tmp, dest)  # a non-empty folder that appeared at dest meanwhile makes this fail
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


def write_demo_repository(
    data_dir: Path,
    store: ProjectStore,
    *,
    shift_days: int | None,
    clock: Callable[[], datetime],
) -> DemoRepoOutcome:
    """``mia demo``'s repository step; ``shift_days`` is the story shift, ``None`` when the window holds no
    story (nothing is written then)."""
    if shift_days is None:
        return DemoRepoOutcome("no_story", DEMO_REPO, "demo repository: the window is shorter than the story")
    engine = store.engine
    snapshot = store.snapshot()
    if STORY_PROJECT_ID not in {p.project_id for p in snapshot.projects}:
        return DemoRepoOutcome("refused", DEMO_REPO, "demo repository: the recipe project does not exist")
    if DEMO_GITHUB_CONNECTION not in demo_connections(engine):
        return DemoRepoOutcome(
            "refused",
            DEMO_REPO,
            f"demo repository: connection {DEMO_GITHUB_CONNECTION} is not the demo's own; nothing written",
        )
    ours = DEMO_REPO.lower() in demo_repositories(engine)
    same_name = [b for b in snapshot.repos if b.repo.lower() == DEMO_REPO.lower()]
    foreign = [
        b
        for b in same_name
        if not ours or b.project_id != STORY_PROJECT_ID or b.connection_id != DEMO_GITHUB_CONNECTION
    ]
    if foreign:
        return DemoRepoOutcome(
            "refused",
            DEMO_REPO,
            f"demo repository: {DEMO_REPO} is bound already and is not the demo's own copy; left untouched",
        )
    build = build_repository(shift_days)
    repos_dir = data_dir / "repos"
    owner, _, name = DEMO_REPO.partition("/")
    dest = repos_dir / owner / name
    status = "written"
    if dest.exists() or dest.is_symlink():
        if dest.is_symlink() or _head_of(dest) != build.head:
            return DemoRepoOutcome(
                "refused",
                DEMO_REPO,
                f"demo repository: {dest} holds something that is not the demo's own copy; left untouched",
            )
        status = "unchanged"
    else:
        _write_folder(dest, build, repos_dir)
    # demo.repositories first: the binding then never sets setup.real_data_seen (P21.04)
    mark_demo_repositories(engine, [DEMO_REPO])
    if not same_name:
        store.bind_repo(
            STORY_PROJECT_ID, DEMO_GITHUB_CONNECTION, DEMO_REPO, default_branch=BRANCH, role="app"
        )
    syncs = RepoSyncStore(engine)
    record = syncs.get(DEMO_REPO)
    if record is None or record.head_commit != build.head or record.status != "ok":
        syncs.record_success(
            DEMO_REPO,
            connection_id=DEMO_GITHUB_CONNECTION,
            branch=BRANCH,
            head_commit=build.head,
            commits=build.commits,
            now=clock(),
        )
    message = (
        f"demo repository: {DEMO_REPO} written ({build.commits} commits, local only, never synced)"
        if status == "written"
        else f"demo repository: {DEMO_REPO} already in place, nothing written"
    )
    return DemoRepoOutcome(status, DEMO_REPO, message, build.head)
