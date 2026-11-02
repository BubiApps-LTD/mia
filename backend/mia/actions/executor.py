# SPDX-License-Identifier: AGPL-3.0-only

"""Write executor: the only code that sends an approved action to an ad platform (U-02).

Callable only from ``ApprovalService.execute`` (the import-linter contract
``writes-executor-only-from-approval`` forbids every other importer, and ``writes:guard`` checks that
``mia.actions.approval`` reaches it only from that method). By the time it runs the approval was verified
and consumed, the guardrails and the live state were checked again and the dispatch intent holds the
entity's lock. It makes exactly one call and never retries: a call whose outcome is not known is reported
as ``unknown`` and reconciled with a live read.
"""

from dataclasses import dataclass
from typing import Final, Literal

from mia.actions.dispatch import (
    Dispatcher,
    DispatchRejectedError,
    DispatchRequest,
    ManualRequiredError,
)
from mia.vault.redact import REDACTOR

Result = Literal["sent", "rejected", "manual_required", "unknown"]
MAX_DETAIL: Final = 500


@dataclass(frozen=True)
class Sent:
    result: Result
    detail: str | None = None


def _detail(exc: Exception) -> str:
    """The platform's message for the audit log, with every known secret value redacted (S-01)."""
    text = REDACTOR.redact(str(exc)).strip() or type(exc).__name__
    return text[:MAX_DETAIL]


async def execute(dispatcher: Dispatcher, request: DispatchRequest) -> Sent:
    """Send ``request`` once. A crash (``BaseException``) propagates: the action stays ``dispatching`` and
    the startup recovery reconciles it."""
    try:
        await dispatcher(request)
    except DispatchRejectedError as exc:
        return Sent("rejected", _detail(exc))
    except ManualRequiredError as exc:
        return Sent("manual_required", _detail(exc))
    except Exception as exc:
        message = REDACTOR.redact(str(exc)).strip()[:MAX_DETAIL]
        return Sent("unknown", f"{type(exc).__name__}: {message}" if message else type(exc).__name__)
    return Sent("sent")
