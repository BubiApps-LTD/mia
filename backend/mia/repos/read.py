# SPDX-License-Identifier: AGPL-3.0-only

"""Repo reading (P8.03, S-04, ADR-0019, docs/integrations/github.md): the five read operations behind the
``repo_*`` MCP tools, over the local clones ``mia.repos.sync`` keeps under ``<data>/repos``.

- **Registered repos only:** a read names a project and a repository bound to it (case-insensitive). A
  repository bound only to another project is "not bound" (U-09). When the binding lists monorepo
  ``paths``, every read stays inside them: a path outside is refused, and without a path the tree, search
  and log cover exactly those paths.
- **Path normalization:** a path is repo-relative POSIX text. Empty and ``.`` parts are dropped; an absolute
  path, a backslash, a drive letter, a control character, a ``..`` part or a ``.git`` part (any case) is
  refused. The resolved path must lie inside the clone, and no part of it may be a symlink (git checks a
  symlink out as a plain file, ``core.symlinks=false``; a symlink found anyway is never followed).
- **Deny list:** ``DENY`` (environment files, keys, certificates, keystores, credential files) plus the
  owner's ``repos.read_deny`` setting. A pattern without ``/`` matches a file or folder name at any depth,
  one with ``/`` the repo-relative path; case is ignored. A denied path is never read, never searched
  (ripgrep gets an exclusion glob for every pattern and its results are filtered again), left out of the
  tree (counted in ``denied``) and refused as a ``repo_log`` path.
- **Limits:** files over ``MAX_FILE_BYTES`` are not read; a file with a NUL byte in its first 8 KB is
  binary and refused; ``repo_read`` returns at most ``MAX_READ_LINES`` lines of at most ``LINE_CHARS``
  characters each (a longer line is cut, reported with its length and read on with ``start_column``,
  never silently dropped); tree depth, search results
  and log length are capped; every answer is cut to the caller's token budget (the cut is reported).
- **No network:** files and folders are read from disk; search runs ripgrep (``mia.repos.ripgrep``); the log
  runs ``git log`` through ``GitRunner`` offline (no transport, no lazy fetch of a missing blob).
  Its changed-file names are read NUL-framed (``-z``), never C-quoted, before the scope and deny checks.

All repo text (file contents, file names, commit subjects, author names) is untrusted data (S-08); the MCP
layer marks it. MIA never writes to a repository it syncs; the demo writes its own local copy
(``mia.demo.repo``), which these reads treat like any clone.
"""

import fnmatch
import os
import re
import stat
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final

from sqlalchemy import Engine

from mia.repos.git import GitError, GitRunner
from mia.repos.ripgrep import PER_FILE, RipgrepError, SearchHit, run_ripgrep
from mia.repos.sync import RepoSync, RepoSyncError
from mia.state.projects import ProjectRepo, ProjectStore
from mia.state.repos import RepoSyncRecord, RepoSyncStore

__all__ = [
    "DENY",
    "LINE_CHARS",
    "MAX_FILE_BYTES",
    "MAX_READ_LINES",
    "DenyList",
    "RepoReadError",
    "RepoReader",
    "normalize_path",
]

DENY: Final = (
    ".env",
    ".env.*",
    "*.env",
    ".envrc",
    ".netrc",
    "_netrc",
    ".npmrc",
    ".pypirc",
    ".pgpass",
    ".git-credentials",
    "credentials",
    "credentials.json",
    "service-account*.json",
    "*.pem",
    "*.key",
    "*.crt",
    "*.cer",
    "*.der",
    "*.p7b",
    "*.p8",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.bks",
    "*.ppk",
    "*.gpg",
    "*.asc",
    "*.mobileprovision",
    "*.provisionprofile",
    "id_rsa*",
    "id_dsa*",
    "id_ecdsa*",
    "id_ed25519*",
    "key.properties",
    "keystore.properties",
    "*.tfstate",
    "*.tfstate.*",
)
"""Built-in read deny list (S-04): environment files, private keys, certificates, keystores, credentials."""

MAX_FILE_BYTES: Final = 2_000_000
BINARY_SNIFF: Final = 8_192
MAX_READ_LINES: Final = 2_000
LINE_CHARS: Final = 2_000
MAX_TREE_DEPTH: Final = 8
DEFAULT_TREE_DEPTH: Final = 2
MAX_TREE_ENTRIES: Final = 2_000
MAX_SEARCH_RESULTS: Final = 200
DEFAULT_SEARCH_RESULTS: Final = 50
MAX_CONTEXT: Final = 5
MAX_COMMITS: Final = 200
DEFAULT_COMMITS: Final = 30
MAX_FILES_PER_COMMIT: Final = 50
PATH_CHARS: Final = 1_000
_DRIVE: Final = re.compile(r"[A-Za-z]:")
_GLOB_CHARS: Final = 200


class RepoReadError(Exception):
    """A refused or failed read; the message is safe to show (repo text in it is escaped by the caller)."""


def normalize_path(raw: object) -> str:
    """A repo-relative POSIX path: ``""`` is the repository root. Escapes are refused (S-04)."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise RepoReadError("path must be text")
    if len(raw) > PATH_CHARS:
        raise RepoReadError(f"path is longer than {PATH_CHARS} characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise RepoReadError("path must not contain control characters")
    if "\\" in raw:
        raise RepoReadError("path uses / as separator; a backslash is not allowed")
    if raw.startswith("/") or _DRIVE.match(raw):
        raise RepoReadError("path must be relative to the repository root, not absolute")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise RepoReadError("path must not contain '..'")
    if any(p.lower() == ".git" for p in parts):
        raise RepoReadError("the .git folder is not readable")
    return "/".join(parts)


def _inside(path: str, root: str) -> bool:
    return root == "" or path == root or path.startswith(root + "/")


@dataclass(frozen=True)
class DenyList:
    patterns: tuple[str, ...]

    @classmethod
    def of(cls, extra: Iterable[str] = ()) -> "DenyList":
        return cls(tuple(dict.fromkeys([*DENY, *extra])))

    def denies(self, path: str) -> bool:
        """Whether ``path`` (repo-relative) or any folder above it matches a pattern."""
        if not path:
            return False
        lowered = path.lower()
        parts = lowered.split("/")
        for pattern in self.patterns:
            pat = pattern.lower()
            if "/" in pat:
                prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
                if any(fnmatch.fnmatchcase(p, pat) for p in prefixes):
                    return True
            elif any(fnmatch.fnmatchcase(part, pat) for part in parts):
                return True
        return False

    def ripgrep_globs(self) -> list[str]:
        return [f"!{p}" for p in self.patterns]


@dataclass(frozen=True)
class Clone:
    project_id: str
    binding: ProjectRepo
    root: Path
    record: RepoSyncRecord


@dataclass
class Cut:
    """What a budget or limit left out of an answer."""

    truncated: bool = False
    notes: list[str] = field(default_factory=list)

    def note(self, text: str) -> None:
        self.truncated = True
        if text not in self.notes:
            self.notes.append(text)


def _iso_utc(text: str) -> str:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return text
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _bounded(value: int | None, default: int, low: int, high: int, name: str) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise RepoReadError(f"{name} must be a whole number from {low} to {high}")
    return value


def _cut_line(text: str) -> str:
    return text if len(text) <= LINE_CHARS else text[:LINE_CHARS] + "..."


class RepoReader:
    """The read side of the repo clones; every method takes the project the caller may use."""

    def __init__(
        self,
        sync: RepoSync,
        *,
        runner: GitRunner | None = None,
        deny: Callable[[], Sequence[str]] = tuple,
        rg: str | None = None,
    ) -> None:
        self._sync = sync
        self._runner = runner or GitRunner(sync.repos_dir.parent / "tmp" / "git-home")
        self._deny = deny
        self._rg = rg

    # --- scope ----------------------------------------------------------------------------------------------

    def engine(self) -> Engine:
        return self._sync.engine()

    def deny_list(self) -> DenyList:
        return DenyList.of(self._deny())

    def bindings(self, project_id: str) -> list[ProjectRepo]:
        try:
            snapshot = ProjectStore(self._sync.engine()).snapshot()
        except RepoSyncError as exc:
            raise RepoReadError(str(exc)) from exc
        return sorted((r for r in snapshot.repos if r.project_id == project_id), key=lambda r: r.repo.lower())

    def records(self) -> dict[str, RepoSyncRecord]:
        return {r.repo: r for r in RepoSyncStore(self._sync.engine()).all()}

    def clone(self, project_id: str, repo: object) -> Clone:
        if not isinstance(repo, str) or not repo.strip():
            raise RepoReadError(
                "repo is required: owner/name of a repository bound to the project (repo_list)"
            )
        wanted = repo.strip().lower()
        binding = next((b for b in self.bindings(project_id) if b.repo.lower() == wanted), None)
        if binding is None:
            raise RepoReadError("that repository is not bound to this project; see repo_list")
        record = RepoSyncStore(self._sync.engine()).get(binding.repo)
        root = self._sync.clone_path(binding.repo)
        if record is None or record.head_commit is None or not (root / ".git").is_dir():
            raise RepoReadError("the repository has not been synced yet; call sync_request, then try again")
        if root.is_symlink():
            raise RepoReadError("the local clone is not a plain folder; run sync_request")
        return Clone(project_id, binding, root, record)

    def _scoped(self, clone: Clone, raw: object, deny: DenyList) -> str:
        """Normalize ``raw`` and check it against the binding's paths and the deny list."""
        path = normalize_path(raw)
        roots = clone.binding.paths
        if path and roots and not any(_inside(path, r) for r in roots):
            raise RepoReadError(f"path is outside this project's paths in the repository: {', '.join(roots)}")
        if deny.denies(path):
            raise RepoReadError("that path is on the read deny list (keys, certificates, environment files)")
        return path

    def _resolve(self, clone: Clone, path: str) -> Path:
        """The on-disk path of ``path``: inside the clone, no symlink on the way (S-04)."""
        base = clone.root.resolve(strict=True)
        current = base
        for part in PurePosixPath(path).parts if path else ():
            current = current / part
            try:
                mode = current.lstat().st_mode
            except FileNotFoundError as exc:
                raise RepoReadError("no such path in the repository") from exc
            except OSError as exc:
                raise RepoReadError("the path could not be read") from exc
            if stat.S_ISLNK(mode):
                raise RepoReadError("the path is a symbolic link; links are never followed")
        real = Path(os.path.realpath(current))
        if real != base and base not in real.parents:
            raise RepoReadError("the path leaves the repository")
        return current

    def _resolve_history(self, clone: Clone, path: str) -> None:
        """A log path may name a deleted file; only an existing symlink on the way is refused."""
        try:
            self._resolve(clone, path)
        except RepoReadError as exc:
            if "no such path" not in str(exc):
                raise

    def _roots(self, clone: Clone, path: str) -> list[str]:
        """The paths a tree, search or log covers: ``path``, else the binding's paths, else the root."""
        if path:
            return [path]
        return list(clone.binding.paths) or [""]

    # --- repo_list -----------------------------------------------------------------------------------------

    def list(self, project_ids: Sequence[str]) -> list[dict[str, Any]]:
        records = self.records()
        out = []
        for project_id in project_ids:
            for b in self.bindings(project_id):
                rec = records.get(b.repo)
                out.append(
                    {
                        "project_id": project_id,
                        "repo": b.repo,
                        "connection_id": b.connection_id,
                        "role": b.role,
                        "paths": list(b.paths),
                        "default_branch": b.default_branch,
                        "sync_status": rec.status if rec is not None else "never",
                        "synced_at": rec.synced_at if rec is not None else None,
                        "head_commit": rec.head_commit if rec is not None else None,
                        "commits": rec.commits if rec is not None else None,
                        "log_depth": rec.log_depth if rec is not None else None,
                        "error": rec.error if rec is not None else None,
                    }
                )
        return out

    # --- repo_tree -----------------------------------------------------------------------------------------

    def tree(
        self, project_id: str, repo: object, path: object = None, depth: int | None = None
    ) -> dict[str, Any]:
        clone = self.clone(project_id, repo)
        deny = self.deny_list()
        rel = self._scoped(clone, path, deny)
        max_depth = _bounded(depth, DEFAULT_TREE_DEPTH, 1, MAX_TREE_DEPTH, "depth")
        entries: list[dict[str, Any]] = []
        denied = 0
        cut = Cut()
        for root in self._roots(clone, rel):
            start = self._resolve(clone, root)
            if not start.is_dir():
                raise RepoReadError("path is a file; use repo_read")
            if root and rel == "":
                entries.append({"path": root, "type": "dir", "size": None})
            stack: list[tuple[Path, str, int]] = [(start, root, 1)]
            while stack:
                folder, prefix, level = stack.pop()
                try:
                    items = sorted(os.scandir(folder), key=lambda e: e.name)
                except OSError:
                    continue
                children = []
                for item in items:
                    child = f"{prefix}/{item.name}" if prefix else item.name
                    if item.name.lower() == ".git" or item.is_symlink():
                        continue
                    if deny.denies(child):
                        denied += 1
                        continue
                    if len(entries) >= MAX_TREE_ENTRIES:
                        cut.note(f"more than {MAX_TREE_ENTRIES} entries: give a path or a smaller depth")
                        break
                    if item.is_dir(follow_symlinks=False):
                        entries.append({"path": child, "type": "dir", "size": None})
                        if level < max_depth:
                            children.append((Path(item.path), child, level + 1))
                    elif item.is_file(follow_symlinks=False):
                        size = item.stat(follow_symlinks=False).st_size
                        entries.append({"path": child, "type": "file", "size": size})
                stack.extend(reversed(children))
        entries.sort(key=lambda e: e["path"])
        return {
            "clone": clone,
            "path": rel,
            "depth": max_depth,
            "entries": entries,
            "denied": denied,
            "cut": cut,
        }

    # --- repo_read -----------------------------------------------------------------------------------------

    def read(
        self,
        project_id: str,
        repo: object,
        path: object,
        start_line: int | None = None,
        end_line: int | None = None,
        *,
        start_column: int | None = None,
    ) -> dict[str, Any]:
        """Lines ``start_line``..``end_line``; ``start_column`` (1-based character) applies to the first one.

        Every returned line holds at most ``LINE_CHARS`` characters; ``clipped`` lists ``(line, chars)`` for
        each line that was cut, ``chars`` being its full length, so the caller can read on by column.
        """
        clone = self.clone(project_id, repo)
        rel = self._scoped(clone, path, self.deny_list())
        if not rel:
            raise RepoReadError("path is required: a file in the repository (see repo_tree)")
        target = self._resolve(clone, rel)
        if not target.is_file():
            raise RepoReadError("path is a folder; use repo_tree")
        start = _bounded(start_line, 1, 1, 10_000_000, "start_line")
        if end_line is not None:
            end = _bounded(end_line, 0, start, 10_000_000, "end_line")
        else:
            end = start + MAX_READ_LINES - 1
        if end - start + 1 > MAX_READ_LINES:
            raise RepoReadError(f"at most {MAX_READ_LINES} lines per read; narrow the range")
        column = _bounded(start_column, 1, 1, MAX_FILE_BYTES, "start_column")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(target, flags)
        except OSError as exc:
            raise RepoReadError("the file could not be opened") from exc
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise RepoReadError("path is not a regular file")
            if info.st_size > MAX_FILE_BYTES:
                raise RepoReadError(
                    f"the file is {info.st_size} bytes, over the {MAX_FILE_BYTES}-byte read limit; "
                    "use repo_search to find the lines you need"
                )
            data = handle.read(MAX_FILE_BYTES + 1)
        if b"\x00" in data[:BINARY_SNIFF]:
            raise RepoReadError("the file is binary; binary files are not read")
        text = data.decode("utf-8", errors="replace")
        # Lines end at "\n" only (as in editors, ripgrep and git), never at a Unicode line separator.
        all_lines = [ln.removesuffix("\r") for ln in text.split("\n")]
        if all_lines and all_lines[-1] == "":
            all_lines.pop()
        total = len(all_lines)
        chosen = all_lines[start - 1 : end]
        lines: list[str] = []
        clipped: list[tuple[int, int]] = []
        for number, line in enumerate(chosen, start):
            offset = column - 1 if number == start else 0
            if len(line) - offset > LINE_CHARS:
                clipped.append((number, len(line)))
            lines.append(line[offset : offset + LINE_CHARS])
        return {
            "clone": clone,
            "path": rel,
            "size": info.st_size,
            "total_lines": total,
            "start_line": start,
            "start_column": column,
            "lines": lines,
            "clipped": clipped,
        }

    # --- repo_search ---------------------------------------------------------------------------------------

    def search(
        self,
        project_id: str,
        repo: object,
        pattern: object,
        *,
        path: object = None,
        glob: object = None,
        fixed_strings: bool = False,
        case_insensitive: bool = False,
        context: int | None = None,
        max_results: int | None = None,
    ) -> dict[str, Any]:
        clone = self.clone(project_id, repo)
        deny = self.deny_list()
        rel = self._scoped(clone, path, deny)
        if not isinstance(pattern, str) or not pattern:
            raise RepoReadError("pattern is required: a regular expression (or text with fixed_strings)")
        if len(pattern) > 1_000 or "\x00" in pattern:
            raise RepoReadError("pattern is at most 1,000 characters without NUL")
        globs: list[str] = []
        if glob is not None:
            if not isinstance(glob, str) or not glob.strip() or len(glob) > _GLOB_CHARS:
                raise RepoReadError(
                    f"glob must be a pattern of at most {_GLOB_CHARS} characters, e.g. *.swift"
                )
            g = glob.strip()
            if g.startswith("/") or "\\" in g or ".." in g.split("/") or any(ord(c) < 32 for c in g):
                raise RepoReadError("glob must be repo-relative without '..' or a backslash")
            globs.append(g)
        lines_around = _bounded(context, 0, 0, MAX_CONTEXT, "context")
        limit = _bounded(max_results, DEFAULT_SEARCH_RESULTS, 1, MAX_SEARCH_RESULTS, "max_results")
        roots = self._roots(clone, rel)
        for root in roots:
            self._resolve(clone, root)
        try:
            found = run_ripgrep(
                clone.root,
                pattern,
                roots=[r or "." for r in roots],
                include=globs,
                exclude=[*deny.ripgrep_globs(), "!.git"],
                fixed_strings=fixed_strings,
                case_insensitive=case_insensitive,
                context=lines_around,
                limit=limit,
                max_filesize=MAX_FILE_BYTES,
                rg=self._rg,
            )
        except RipgrepError as exc:
            raise RepoReadError(str(exc)) from exc

        def allowed(raw: str) -> str | None:
            try:
                checked = normalize_path(raw.removeprefix("./"))
            except RepoReadError:
                return None
            if deny.denies(checked) or not any(_inside(checked, r) for r in roots):
                return None
            return checked

        safe: list[SearchHit] = []
        for hit in found.hits:
            checked = allowed(hit.path)
            if checked is not None:
                safe.append(SearchHit(checked, hit.line, _cut_line(hit.text), hit.match))
        cut = Cut()
        if found.more:
            cut.note(f"more than {limit} matches: narrow the pattern, path or glob, or raise max_results")
        capped = sum(allowed(p) is not None for p in found.capped)
        if capped:  # file names stay out of the note: they are untrusted repo text (S-08)
            cut.note(
                f"{capped} file(s) have more than {PER_FILE} matching lines and only the first {PER_FILE} "
                "of each are shown: narrow the pattern or the path"
            )
        return {"clone": clone, "path": rel, "pattern": pattern, "hits": safe, "cut": cut}

    # --- repo_log ------------------------------------------------------------------------------------------

    def log(
        self,
        project_id: str,
        repo: object,
        *,
        path: object = None,
        max_commits: int | None = None,
        skip: int | None = None,
    ) -> dict[str, Any]:
        clone = self.clone(project_id, repo)
        rel = self._scoped(clone, path, self.deny_list())
        if rel:
            self._resolve_history(clone, rel)
        count = _bounded(max_commits, DEFAULT_COMMITS, 1, MAX_COMMITS, "max_commits")
        offset = _bounded(skip, 0, 0, 100_000, "skip")
        roots = [r for r in self._roots(clone, rel) if r]
        # raw names may hold any byte but NUL (S-08): a fixed separator in a name could split a commit or
        # forge one, so the header marker and field separator carry a per-call random nonce no name predicts
        nonce = os.urandom(16).hex()
        mark, sep = f"\x1e{nonce}\x1f", f"\x1f{nonce}\x1f"
        args = [
            "log",
            "--no-renames",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--name-only",
            "-z",  # NUL-framed raw names: no C-quoting of non-ASCII, quotes, tabs or newlines
            f"--format={mark}%H{sep}%P{sep}%an{sep}%aI{sep}%s",
            f"--max-count={count + 1}",
            f"--skip={offset}",
            "HEAD",
            "--",
            *(f":(literal){r}" for r in roots),
        ]
        try:
            # raw names may hold bytes that are not UTF-8: each becomes U+FFFD, never a decoding crash
            out = self._runner.run(args, cwd=clone.root, offline=True, errors="replace")
        except GitError as exc:
            raise RepoReadError(f"git log failed: {exc}") from exc
        deny = self.deny_list()
        commits: list[dict[str, Any]] = []

        def add(head: str, files: list[str]) -> None:
            fields = head.split(sep)
            if len(fields) != 5:
                return
            sha, parents, author, when, subject = fields
            shown = [
                f for f in files if (not roots or any(_inside(f, r) for r in roots)) and not deny.denies(f)
            ]
            commits.append(
                {
                    "commit": sha,
                    "parents": parents.split() if parents else [],
                    "author": author,
                    "date": _iso_utc(when),
                    "subject": subject,
                    "files": shown[:MAX_FILES_PER_COMMIT],
                    "files_total": len(shown),
                }
            )

        # with -z a commit is "<mark><header>\0", then (if it touched files) "\n" and one "<name>\0" per file;
        # the stream is read token by token on NUL, the only byte a raw name cannot hold
        head: str | None = None
        files: list[str] = []
        for token in out.split("\0"):
            if token.startswith(mark):
                if head is not None:
                    add(head, files)
                head, files = token[len(mark) :], []
            elif head is not None:
                name = token.removeprefix("\n") if not files else token
                if name:
                    files.append(name)
        if head is not None:
            add(head, files)
        cut = Cut()
        if len(commits) > count:
            commits = commits[:count]
            cut.note(f"more commits: call again with skip={offset + count}")
        return {"clone": clone, "path": rel, "commits": commits, "skip": offset, "cut": cut}
