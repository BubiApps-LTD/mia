# SPDX-License-Identifier: AGPL-3.0-only

"""Write executor: the only code that will send an approved action to an ad platform.

Callable only from ``ApprovalService.execute`` (U-02). The import-linter contract
``writes-executor-only-from-approval`` forbids every other importer. The dispatch logic arrives in P9.03.
"""


def execute(approval_id: str) -> None:
    """Dispatch the action bound to a consumed approval. Not implemented before P9.03."""
    raise NotImplementedError(f"write execution is not available yet (approval {approval_id})")
