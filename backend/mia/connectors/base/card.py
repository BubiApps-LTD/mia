# SPDX-License-Identifier: AGPL-3.0-only

"""What a connector offers the panel's source card (P2.06, J-02): a connection test and discovery.

A connector that a user connects in the panel implements ``CardConnector``: ``test_connection`` makes the
smallest call that proves the credential and its permissions, ``discover`` lists the accounts, apps and
properties the credential sees. Both raise the shared error kinds (``errors.py``) on failure, and
``readable_error`` turns a kind into the sentence and the fix link the card shows. The credential arrives
as the form's values (``auth.credential_schema``); a connector never logs or echoes it (S-01).

A shipped connector the app's scheduler cannot pull yet (no ``pull_stream_to_lake``) is marked
``schedulable = False`` (P14.08): its card says ``NOT_SYNCING`` and the panel refuses to save its key, so no
connection waits for pulls that would only stop. ``syncs_on_schedule`` reads the mark.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol, runtime_checkable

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
)
from mia.connectors.base.spec import ConnectorSpec

NOT_SYNCING: Final = "Not syncing in this version"
"""What the card of a connector marked ``schedulable = False`` says (P14.08)."""


def syncs_on_schedule(connector: object) -> bool:
    """Whether the panel may connect ``connector``: not marked ``schedulable = False`` (P14.08)."""
    return getattr(connector, "schedulable", True) is not False


@dataclass(frozen=True, slots=True)
class ConnectionCheck:
    """A passed connection test: what the credential reached (an account name, an app count...)."""

    message: str


@dataclass(frozen=True, slots=True)
class DiscoveredPart:
    """One part of the source the credential sees; ``selector_type`` is a project binding type."""

    selector_type: str
    selector_value: str
    label: str
    name: str | None = None
    """The name the source gives the part on its own (no ID), e.g. a Google Ads account name; optional."""
    detail: str | None = None
    """A short fact the source reports with it, e.g. the account currency; optional."""


@runtime_checkable
class CardConnector(Protocol):
    @property
    def spec(self) -> ConnectorSpec: ...

    async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck: ...

    async def discover(self, credential: Mapping[str, str]) -> Sequence[DiscoveredPart]: ...


@runtime_checkable
class UserOAuthConnector(Protocol):
    """A connector whose credential is the user's own OAuth client (``auth.type: oauth2_user``).

    The panel sends the browser to ``authorization_url`` (PKCE S256, a one-time ``state``) and hands the
    code Google redirected back with to ``complete_authorization``, which returns the credential fields to
    store (the refresh token). Neither ever puts a secret in a message (S-01).
    """

    def authorization_url(
        self, credential: Mapping[str, str], redirect_uri: str, state: str, code_challenge: str
    ) -> str: ...

    async def complete_authorization(
        self, credential: Mapping[str, str], code: str, redirect_uri: str, code_verifier: str
    ) -> Mapping[str, str]: ...


@dataclass(frozen=True, slots=True)
class ReadableError:
    """A failed test or discovery as the card shows it: what went wrong and where to fix it."""

    kind: str
    reason: str
    fix_url: str | None


def readable_error(error: ConnectorError, spec: ConnectorSpec) -> ReadableError:
    """The sentence for an error kind; credential and request problems link the official setup guide.

    The connector's own message is appended as the detail; callers redact it before it leaves the process.
    """
    guide = spec.auth.guides[0].url if spec.auth.guides else None
    detail = str(error).strip()
    name = spec.display_name
    if isinstance(error, PermissionMissing):
        missing = f" {error.permission}" if error.permission else " it needs"
        reason = (
            f"The credential works, but it lacks the permission{missing}. Grant it in {name} and test again."
        )
        fix: str | None = guide
    elif isinstance(error, AuthError):
        reason = (
            f"{name} rejected the credential. Check that it is complete and still valid, or create a new one."
        )
        fix = guide
    elif isinstance(error, RateLimited):
        wait = f" in {int(error.retry_after.total_seconds())} seconds" if error.retry_after else " later"
        reason = f"{name} is limiting requests right now. Test again{wait}."
        fix = None
    elif isinstance(error, TransientError | NotPublished):
        reason = f"{name} did not answer in time. Test again in a few minutes."
        fix = None
    elif isinstance(error, EgressRefused):
        reason = "MIA refused a call outside this connector's allowed domains (U-05). Report this as a bug."
        fix = None
    elif isinstance(error, RequestRejected):
        reason = f"{name} refused the request (HTTP {error.status}). Check the IDs entered in the form."
        fix = guide
    elif isinstance(error, BadResponse):
        reason = f"{name} answered with something MIA could not read. Test again; report it if it repeats."
        fix = None
    else:
        reason = f"The test against {name} failed."
        fix = guide
    if detail:
        reason = f"{reason} Detail: {detail}"
    return ReadableError(kind=type(error).__name__, reason=reason, fix_url=fix)
