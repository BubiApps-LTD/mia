# SPDX-License-Identifier: AGPL-3.0-only

"""Meta's rate-limit signals and error codes (docs/connectors/meta-ads.md, "Rate limit").

Meta reports how much of its budget a caller used in three JSON headers, on errors and successes alike:

- ``X-Business-Use-Case-Usage``: per business object a list of use cases (``ads_insights``,
  ``ads_management``…) with ``call_count``, ``total_cputime``, ``total_time`` (percent of the hourly budget)
  and ``estimated_time_to_regain_access`` (minutes; > 0 while the use case is blocked).
- ``X-FB-Ads-Insights-Throttle``: ``app_id_util_pct`` and ``acc_id_util_pct`` of the Insights quota.
- ``X-Ad-Account-Usage``: ``acc_id_util_pct`` and ``reset_time_duration`` (seconds).

``usage()`` reads them into one ``Usage``; ``Usage.wait()`` is how long MIA holds the next request: the
regain time while Meta blocks, a pause when any budget is at ``SLOW_DOWN_PCT`` or more, else nothing. Errors
come as an HTTP 4xx/5xx with ``{"error": {"code", "error_subcode", "message"}}``; ``classify()`` names the
ones MIA acts on.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Any, Final

BUC_HEADER: Final = "X-Business-Use-Case-Usage"
INSIGHTS_HEADER: Final = "X-FB-Ads-Insights-Throttle"
ACCOUNT_HEADER: Final = "X-Ad-Account-Usage"
QUOTA_HEADERS: Final = (BUC_HEADER, INSIGHTS_HEADER, ACCOUNT_HEADER)

SLOW_DOWN_PCT: Final = 90.0
"""At this share of any budget MIA pauses instead of running into Meta's block."""
SLOW_DOWN_WAIT: Final = timedelta(minutes=5)
"""The pause at ``SLOW_DOWN_PCT`` when Meta names no reset time."""
BLOCKED_WAIT: Final = timedelta(minutes=15)
"""The wait after a throttling error when Meta's headers name none."""

RATE_LIMIT_CODES: Final = frozenset({4, 17, 32, 613, *range(80000, 80015)})
"""Application (4), user (17), page (32), custom (613) and Business Use Case (80000-80014) limits."""
INSIGHTS_LIMIT_SUBCODES: Final = frozenset({1504022, 1504039})
"""The app-level Insights limit (error 4 with these subcodes)."""
AUTH_CODES: Final = frozenset({102, 190})
"""An expired, revoked or malformed access token (``OAuthException``)."""
PERMISSION_CODES: Final = frozenset({10, *range(200, 300)})
MISSING_OBJECT_SUBCODE: Final = 33
"""``error 100/33``: the ad account does not exist or the token may not read it."""
TOO_MUCH_DATA_SUBCODES: Final = frozenset({99, 1487534})
"""``error 1`` with these subcodes, or with "reduce the amount of data" in the message: a smaller report
helps."""


class MetaError(StrEnum):
    RATE_LIMITED = "rate_limited"
    AUTH = "auth"
    PERMISSION = "permission"
    TOO_MUCH_DATA = "too_much_data"


@dataclass(frozen=True, slots=True)
class GraphError:
    code: int | None
    subcode: int | None
    message: str


def graph_error(body: object) -> GraphError | None:
    """The ``error`` object of a Graph API answer, or ``None`` when the body is not one."""
    decoded: object = body
    if isinstance(body, bytes | bytearray | str):
        try:
            decoded = json.loads(body)
        except (UnicodeDecodeError, ValueError):
            return None
    error = decoded.get("error") if isinstance(decoded, Mapping) else None
    if not isinstance(error, Mapping):
        return None

    def _int(value: object) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    return GraphError(
        _int(error.get("code")), _int(error.get("error_subcode")), str(error.get("message") or "")
    )


def classify(error: GraphError) -> MetaError | None:
    if error.code in RATE_LIMIT_CODES:
        return MetaError.RATE_LIMITED
    if error.code in AUTH_CODES:
        return MetaError.AUTH
    if error.code in PERMISSION_CODES or (error.code == 100 and error.subcode == MISSING_OBJECT_SUBCODE):
        return MetaError.PERMISSION
    if error.code == 1 and (
        error.subcode in TOO_MUCH_DATA_SUBCODES or "reduce the amount of data" in error.message.lower()
    ):
        return MetaError.TOO_MUCH_DATA
    if error.subcode in TOO_MUCH_DATA_SUBCODES - {99}:
        return MetaError.TOO_MUCH_DATA
    return None


@dataclass(frozen=True, slots=True)
class Usage:
    """The highest budget share Meta reports (percent), its block time and the access tier it names."""

    highest_pct: float = 0.0
    regain: timedelta | None = None
    reset: timedelta | None = None
    access_tier: str | None = None

    def wait(self) -> timedelta | None:
        """How long the next request waits: the regain time, a pause near the limit, else ``None``."""
        if self.regain is not None and self.regain > timedelta(0):
            return self.regain
        if self.highest_pct >= SLOW_DOWN_PCT:
            return self.reset if self.reset is not None and self.reset > timedelta(0) else SLOW_DOWN_WAIT
        return None


def _decoded(value: str | None) -> Any:
    if not value:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return None


def _pct(value: object) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def usage(headers: Mapping[str, str]) -> Usage:
    """The ``Usage`` of an answer's headers (names compared without case; unreadable values are ignored)."""
    lowered = {k.lower(): v for k, v in headers.items()}
    shares: list[float] = []
    regain: timedelta | None = None
    reset: timedelta | None = None
    tier: str | None = None
    buc = _decoded(lowered.get(BUC_HEADER.lower()))
    if isinstance(buc, Mapping):
        for cases in buc.values():
            for case in cases if isinstance(cases, list) else []:
                if not isinstance(case, Mapping):
                    continue
                shares += [_pct(case.get(k)) for k in ("call_count", "total_cputime", "total_time")]
                minutes = _pct(case.get("estimated_time_to_regain_access"))
                if minutes > 0:
                    regain = max(regain or timedelta(0), timedelta(minutes=minutes))
                tier = tier or (str(case["ads_api_access_tier"]) if case.get("ads_api_access_tier") else None)
    for name in (INSIGHTS_HEADER, ACCOUNT_HEADER):
        body = _decoded(lowered.get(name.lower()))
        if not isinstance(body, Mapping):
            continue
        shares += [_pct(body.get(k)) for k in ("app_id_util_pct", "acc_id_util_pct")]
        seconds = _pct(body.get("reset_time_duration"))
        if seconds > 0:
            reset = max(reset or timedelta(0), timedelta(seconds=seconds))
        tier = tier or (str(body["ads_api_access_tier"]) if body.get("ads_api_access_tier") else None)
    return Usage(max(shares, default=0.0), regain, reset, tier)
