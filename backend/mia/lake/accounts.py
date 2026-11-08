# SPDX-License-Identifier: AGPL-3.0-only

"""Lake accounts and their parts (KARAR root cause, KR9).

A pull's ``account_id`` names the source account it read. A connector whose pulls read one part of an
account under a lake account of their own builds that id with ``part_account``: ``<account>:<part>`` is a
part of ``<account>`` (GA4 ``agent_reports``: ``<property>:<report_def_id>``). The part's id depends on more
than the connection's credential and bound parts (the agent's report definitions, saved or not), so nothing
outside the lake lists every part. Deleting a project therefore treats an account and its parts as one
family (``account_family``): a deleted lake account (``deleted_lake_accounts``) leaves the pulls of its
parts out of the warehouse too, and an account one of whose parts a remaining connection holds is kept.
"""

from typing import Final

__all__ = ["PART_SEPARATOR", "account_family", "part_account"]

PART_SEPARATOR: Final = ":"
"""Joins an account and one of its parts into the part's lake account."""


def part_account(account_id: str, part: str) -> str:
    """The lake account of ``part`` of ``account_id``."""
    return f"{account_id}{PART_SEPARATOR}{part}"


def account_family(account_id: str) -> tuple[str, ...]:
    """``account_id`` and every account it is a part of, itself first.

    ``a:b:c`` gives ``a:b:c``, ``a:b`` and ``a``; an account without a separator gives itself only."""
    pieces = account_id.split(PART_SEPARATOR)
    return tuple(PART_SEPARATOR.join(pieces[:n]) for n in range(len(pieces), 0, -1))
