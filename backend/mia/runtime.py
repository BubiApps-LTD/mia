# SPDX-License-Identifier: AGPL-3.0-only

"""Process limits MIA needs at runtime (P11.29, docs/operations/deployment.md).

DuckDB opens every Parquet file of a raw stream in one parallel scan, so a lake with thousands of pull files
needs far more file handles than the usual soft ``nofile`` limit of 1,024. ``raise_nofile()`` lifts the soft
limit to the hard limit (capped at 1,048,576). Raising the soft limit up to the hard one needs no privilege,
so the non-root user and ``cap_drop: ALL`` (S-07) stay. The writer calls it first in ``create_app`` (the query
worker it spawns inherits the limit) and the query worker calls it again in its ``main()``.
"""

import logging
import resource
from dataclasses import dataclass
from typing import Final

NOFILE_CEILING: Final = 1_048_576
"""The highest soft ``nofile`` limit MIA asks for, also when the hard limit is unlimited."""
NOFILE_RECOMMENDED: Final = 65_536
"""Below this hard limit a lake of many small pull files can fail with "Too many open files"."""

_log = logging.getLogger("mia.runtime")


@dataclass(frozen=True)
class OpenFileLimit:
    soft: int
    hard: int
    """``resource.RLIM_INFINITY`` (-1) when unlimited."""

    @property
    def low(self) -> bool:
        """The hard limit is below ``NOFILE_RECOMMENDED``: raising the soft limit cannot help enough."""
        return self.hard != resource.RLIM_INFINITY and self.hard < NOFILE_RECOMMENDED

    @property
    def warning(self) -> str | None:
        if not self.low:
            return None
        return (
            f"The open-file limit of this server is {self.hard}; MIA needs at least {NOFILE_RECOMMENDED} "
            "to read a lake of many pull files. Set `ulimits: nofile` in the compose file "
            "(docs/operations/deployment.md)."
        )


def open_file_limit() -> OpenFileLimit:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    return OpenFileLimit(soft, hard)


def raise_nofile() -> OpenFileLimit:
    """Set the soft ``RLIMIT_NOFILE`` to ``min(hard, NOFILE_CEILING)``, log and return the result.

    It never lowers the soft limit and never fails: a refused change is logged and the current limit returned.
    """
    before = open_file_limit()
    target = NOFILE_CEILING if before.hard == resource.RLIM_INFINITY else min(before.hard, NOFILE_CEILING)
    if before.soft != resource.RLIM_INFINITY and before.soft < target:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, before.hard))
        except (ValueError, OSError) as exc:
            _log.warning("could not raise the open-file limit from %d to %d: %s", before.soft, target, exc)
    after = open_file_limit()
    _log.info("open-file limit: soft %d, hard %d", after.soft, after.hard)
    if after.warning is not None:
        _log.warning(after.warning)
    return after
