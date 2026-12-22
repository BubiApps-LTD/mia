# SPDX-License-Identifier: AGPL-3.0-only

"""Git subprocesses: MIA's repo network path (S-11, listed in the ``egress:test`` inventory).

Every git command MIA runs goes through ``GitRunner.run``:

- **Remote policy:** the only remote is ``https://github.com/<owner>/<name>.git`` built from a validated
  repository name (``github_remote``). Before a command that talks to the remote, the URL passes the SSRF
  policy (``mia.net.ssrf.check_url``: https, no user info, every resolved address public) and git is pinned
  to exactly those addresses with ``http.curloptResolve``, so it connects only where the check looked.
- **Protocols:** ``protocol.allow=never`` with only ``https`` allowed (``GIT_ALLOW_PROTOCOL`` too): no
  ``file``, ``ssh``, ``git`` or ``ext`` transport, also not for submodules. Redirects are not followed.
- **Environment:** a scrubbed environment (no proxy variables, no user or system git config, no terminal
  prompt, no credential helper, no hooks, LFS smudge off). The token is passed as a URL-scoped
  ``Authorization`` header for ``https://github.com/`` through ``GIT_CONFIG_*`` variables, never on the
  command line and never in ``.git/config``; it is registered with the log redactor (S-01).
- **Working tree:** ``core.symlinks=false`` checks out a symlink as a plain file holding its target, so a
  repository cannot point a path outside its clone (S-04).
- **Offline reads (P8.03):** ``run(..., offline=True)`` (``repo_log``) allows no transport at all and sets
  ``GIT_NO_LAZY_FETCH``: a read of a blob-less clone never fetches a missing object from the remote.

MIA never writes to a repository it syncs: no command here pushes; the demo writes its own local copy
(``mia.demo.repo``) without git.
"""

import base64
import os
import re
import socket
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

from mia.net.ssrf import SsrfRejectedError, check_url
from mia.vault import REDACTOR

__all__ = [
    "EGRESS_HOSTS",
    "GITHUB_HOST",
    "GitAuthError",
    "GitError",
    "GitRemoteRejectedError",
    "GitRunner",
    "check_repo_name",
    "github_remote",
    "system_resolve",
]

GITHUB_HOST: Final = "github.com"
EGRESS_HOSTS: Final = frozenset({GITHUB_HOST})
TIMEOUT_SECONDS: Final = 600.0
OUTPUT_MAX: Final = 1_000
_REPO_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}")
_REMOTE_PATH: Final = re.compile(r"/([A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100})\.git")
HARDENING: Final = (
    "http.followRedirects=false",
    "init.templateDir=",
    "credential.helper=",
    "core.askPass=",
    "core.hooksPath=/dev/null",
    "core.symlinks=false",
    "core.fsmonitor=false",
    "submodule.recurse=false",
    "fetch.recurseSubmodules=false",
    "http.proxy=",
    "gc.auto=0",
    "maintenance.auto=false",
    "advice.detachedHead=false",
)
_AUTH_FAILURES: Final = (
    "authentication failed",
    "could not read username",
    "could not read password",
    "repository not found",
    "terminal prompts disabled",
    "the requested url returned error: 401",
    "the requested url returned error: 403",
)

Resolver = Callable[[str], Sequence[str]]


class GitError(Exception):
    """A git command failed; the message is redacted and safe to show (it is still untrusted text)."""


class GitAuthError(GitError):
    """GitHub refused the token or the token cannot see the repository: retrying will not help."""


class GitRemoteRejectedError(GitError):
    """The remote is outside the git egress policy (S-11); nothing was run."""


def check_repo_name(repo: str) -> str:
    """``owner/name`` as GitHub allows it; anything else (``..``, a ``.git`` suffix, a slash) is refused."""
    name = repo.partition("/")[2] if isinstance(repo, str) else ""
    if (
        not isinstance(repo, str)
        or _REPO_NAME.fullmatch(repo) is None
        or set(name) == {"."}
        or name.lower().endswith(".git")
    ):
        raise GitRemoteRejectedError(f"not a GitHub repository name: {str(repo)[:120]!r}")
    return repo


def github_remote(repo: str) -> str:
    """The only remote MIA clones from: ``https://github.com/<owner>/<name>.git``."""
    return f"https://{GITHUB_HOST}/{check_repo_name(repo)}.git"


def system_resolve(host: str) -> Sequence[str]:
    infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def _clean(text: str) -> str:
    redacted = REDACTOR.redact(text.strip())
    lines = [ln.strip() for ln in redacted.splitlines() if ln.strip()]
    return " | ".join(lines)[:OUTPUT_MAX] or "git failed without output"


class GitRunner:
    """Runs git under the egress policy. ``protocols`` other than ``https`` exist for tests only."""

    def __init__(
        self,
        home: Path,
        *,
        git: str = "git",
        protocols: Sequence[str] = ("https",),
        resolve: Resolver = system_resolve,
        timeout: float = TIMEOUT_SECONDS,
    ) -> None:
        self._home = home
        self._git = git
        self._protocols = tuple(protocols)
        self._resolve = resolve
        self._timeout = timeout

    def remote_options(self, url: str) -> list[str]:
        """Check ``url`` against the policy; returns the ``-c`` options pinning git to checked addresses."""
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError as exc:
            raise GitRemoteRejectedError(f"malformed remote URL: {exc}") from exc
        scheme = parts.scheme.lower()
        if scheme not in self._protocols:
            raise GitRemoteRejectedError(f"remote protocol {scheme or '(none)'!r} is not allowed")
        if scheme != "https":
            return []
        if parts.username is not None or parts.password is not None or "@" in parts.netloc:
            raise GitRemoteRejectedError("user info in the remote URL")
        host = (parts.hostname or "").lower()
        if host not in EGRESS_HOSTS or port not in (None, 443) or parts.query or parts.fragment:
            raise GitRemoteRejectedError(f"remote host {host or '(none)'!r} is not allowed")
        found = _REMOTE_PATH.fullmatch(parts.path)
        if found is None:
            raise GitRemoteRejectedError("the remote is not a GitHub repository URL")
        check_repo_name(found.group(1))
        try:
            checked = check_url(url, self._resolve)
        except (SsrfRejectedError, OSError) as exc:
            raise GitRemoteRejectedError(f"remote refused by the network policy: {exc}") from exc
        addresses = ",".join(f"[{a}]" if ":" in a else a for a in checked.addresses)
        return ["-c", f"http.curloptResolve={checked.host}:443:{addresses}"]

    def _config(self, offline: bool = False) -> list[str]:
        out = ["-c", "protocol.allow=never"]
        for protocol in () if offline else self._protocols:
            out += ["-c", f"protocol.{protocol}.allow=always"]
        for item in HARDENING:
            out += ["-c", item]
        return out

    def _env(self, token: str | None, offline: bool = False) -> dict[str, str]:
        self._home.mkdir(mode=0o700, parents=True, exist_ok=True)
        env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(self._home),
            "LANG": "C",
            "LC_ALL": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": ":".join(self._protocols),
            "GIT_LFS_SKIP_SMUDGE": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
        }
        if offline:
            env |= {"GIT_ALLOW_PROTOCOL": "none", "GIT_NO_LAZY_FETCH": "1"}
        if token:
            basic = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
            REDACTOR.register(token)
            REDACTOR.register(basic)
            env |= {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"http.https://{GITHUB_HOST}/.extraHeader",
                "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
            }
        return env

    def run(
        self,
        args: Sequence[str],
        *,
        cwd: Path,
        remote: str | None = None,
        token: str | None = None,
        offline: bool = False,
        errors: str = "strict",
    ) -> str:
        """Run ``git <args>`` in ``cwd``; ``remote`` is the URL the command talks to (checked first).

        ``offline`` (local reads): no transport is allowed and a missing object is never fetched lazily.
        ``errors`` is the UTF-8 decoding policy of the output (``"replace"`` for raw repo file names).
        """
        if offline and (remote is not None or token is not None):
            raise GitRemoteRejectedError("an offline git command takes no remote and no token")
        pinned = self.remote_options(remote) if remote is not None else []
        argv = [self._git, *self._config(offline), *pinned, *args]
        try:
            done = subprocess.run(  # noqa: S603 - fixed git binary, validated arguments, no shell
                argv,
                cwd=cwd,
                env=self._env(token, offline),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors=errors,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise GitError(f"git {args[0]} did not finish within {int(self._timeout)} seconds") from exc
        except OSError as exc:
            raise GitError(f"git could not be started: {exc.strerror or exc}") from exc
        if done.returncode != 0:
            message = _clean(done.stderr or done.stdout)
            if any(marker in message.lower() for marker in _AUTH_FAILURES):
                raise GitAuthError(f"GitHub refused the repository with this token: {message}")
            raise GitError(f"git {args[0]} failed: {message}")
        return done.stdout
