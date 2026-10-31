# SPDX-License-Identifier: AGPL-3.0-only

"""Approval service: the single entry point from a panel approval to the executor (U-02, S-05).

P9.03 adds HMAC-signed single-use approvals, re-checks, staleness, dispatch intent and read-back.
"""

from mia.actions import executor


class ApprovalService:
    """Runs an action only after a per-action human approval recorded in the panel."""

    def execute(self, approval_id: str) -> None:
        """Execute the action bound to ``approval_id``. Not implemented before P9.03."""
        executor.execute(approval_id)
