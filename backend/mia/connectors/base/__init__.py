# SPDX-License-Identifier: AGPL-3.0-only

"""Connector base: the ``connector.yaml`` schema, the allowlisted HTTP client and its helpers.

This package is the only place in ``mia`` that may import an HTTP library (T-07, import-linter) and one of
the network paths of ``egress:test`` (U-05, S-11).
"""

from mia.connectors.base.errors import (
    AuthError,
    BadResponse,
    ConnectorError,
    EgressRefused,
    NotPublished,
    PermissionMissing,
    RateLimited,
    RequestRejected,
    TransientError,
    UnknownStream,
    job_signal,
)
from mia.connectors.base.http import (
    DEFAULT_RATE_LIMIT,
    HttpClient,
    HttpxTransport,
    Request,
    Response,
    Transport,
    TransportFailure,
    host_allowed,
    make_client,
)
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.connectors.base.plannable import ConnectionFacts, not_plannable
from mia.connectors.base.ratelimit import RequestBucket
from mia.connectors.base.retry import RETRY_TABLE, Outcome, RetryRule, classify, requested_wait
from mia.connectors.base.spec import (
    AuthType,
    Category,
    ConnectionLevel,
    ConnectorSpec,
    Cursor,
    GuideLink,
    GuideStep,
    ReplacementMode,
    SpecError,
    StreamSpec,
    load_spec,
    parse_spec,
)
from mia.connectors.base.windows import (
    attribution_window,
    backfill_windows,
    deep_reconcile_window,
    pull_window,
    split_window,
)

__all__ = [
    "DEFAULT_RATE_LIMIT",
    "RETRY_TABLE",
    "AuthError",
    "AuthType",
    "BadResponse",
    "Category",
    "ConnectionFacts",
    "ConnectionLevel",
    "ConnectorError",
    "ConnectorSpec",
    "Cursor",
    "EgressRefused",
    "EntityNotFoundError",
    "GuideLink",
    "GuideStep",
    "HttpClient",
    "HttpxTransport",
    "LiveEntity",
    "NotPublished",
    "Outcome",
    "PermissionMissing",
    "RateLimited",
    "ReplacementMode",
    "Request",
    "RequestBucket",
    "RequestRejected",
    "Response",
    "RetryRule",
    "SpecError",
    "StreamSpec",
    "TransientError",
    "Transport",
    "TransportFailure",
    "UnknownStream",
    "attribution_window",
    "backfill_windows",
    "classify",
    "deep_reconcile_window",
    "host_allowed",
    "job_signal",
    "load_spec",
    "make_client",
    "not_plannable",
    "parse_spec",
    "pull_window",
    "requested_wait",
    "split_window",
]
