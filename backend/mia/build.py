# SPDX-License-Identifier: AGPL-3.0-only

"""The build identity of the running code (P14.05).

``__version__`` is the package version and stays the same across many images, so it cannot tell a new
build apart. ``build_id()`` is ``<__version__>+<fingerprint>``: the first 12 hex digits of a SHA-256 over the
package's ``.py``, ``.sql`` and ``.yaml`` files (their sorted relative paths and contents). It needs no git
and no build argument, so a source install and the image get one the same way, and any code change gives a
new one. A stream hold records it in its basis, so a hold set by an older build lapses on the first start of
a new build (``mia.state.holds``). The fingerprint is computed once per process and package root.
"""

import functools
import hashlib
from pathlib import Path
from typing import Final

from mia import __version__

__all__ = ["PACKAGE_ROOT", "build_id"]

PACKAGE_ROOT: Path = Path(__file__).resolve().parent
"""The installed ``mia`` package whose files make the fingerprint."""

_SUFFIXES: Final = frozenset({".py", ".sql", ".yaml"})
_DIGITS: Final = 12


@functools.cache
def _fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    files = sorted(
        (p.relative_to(root).as_posix(), p)
        for p in root.rglob("*")
        if p.suffix in _SUFFIXES and p.is_file() and "__pycache__" not in p.parts
    )
    for rel, path in files:
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:_DIGITS]


def build_id(root: Path | None = None) -> str:
    """``<__version__>+<12 hex digits>`` of the package at ``root`` (default: the installed package)."""
    return f"{__version__}+{_fingerprint((root or PACKAGE_ROOT).resolve())}"
