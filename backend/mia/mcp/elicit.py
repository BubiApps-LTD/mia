# SPDX-License-Identifier: AGPL-3.0-only

"""Asking the human from a tool: URL and form elicitation (P16.09, ADR-0043, docs/mcp/server.md).

A step that must stay with the human (a secret, a sign-in, an approval, a confirm) never passes through the
agent. A tool asks for it with one helper and returns its result in place of the tool result:

- ``need_url(context, link_url, message, link_id=..., purpose=..., panel_page=...)`` returns an MCP
  2026-07-28 ``InputRequiredResult`` with one URL request (the single-use page of P16.08) when the call
  declares ``elicitation.url``. ``need_confirm(context, schema, message, panel_page=...)`` returns one form
  request when the call declares form mode (``elicitation.form``, or a bare ``elicitation: {}``). A form never
  carries a secret field (the spec forbids secrets in form mode) and is used only for the reversible changes
  of docs/product/mcp-panel-parity-tasks.md "Who confirms what".
- ``requestState`` holds only the link ID (or the ``confirm`` marker), never data. The SDK's
  ``RequestStateBoundary`` seals it (AES-256-GCM, bound to the tool, its arguments and the token's principal);
  ``state_security`` derives the sealing key from the master key, so state minted before a restart stays
  valid and a tampered or foreign state is refused with "Invalid or expired requestState".
- On the retry ``asked_link(context)`` gives the tool its link ID back, and ``confirmation(context)`` the
  human's form answer.
- A client without URL mode (or a 2025-era call) gets the printed single-use link (P16.10, M32 option 1,
  ADR-0043 (B)): ``need_url`` given the link's ``expires_at`` returns a ``PrintedLink`` (the link, its
  expiry and the sentence for the human) that the tool serves as an ordinary result. The link is not
  pre-authenticated: its page asks for the panel session. Such a client has no ``requestState``, so its next
  call finds the link by its binding (``earlier_link``) and reports the link's outcome; the link itself is
  never repeated (only its hash is stored). A fresh one is made when the last one ran out unused, or when
  the call asks for it, or when the last one is unused and was sent by URL elicitation (P16.26: a client
  that closed may never have shown it; a tool creates its link with ``elicited=declares_url(context)``).
  A caller
  that passes no ``expires_at`` keeps the tool error that names the panel page, and no link is shown.
- claude.ai limits (ADR-0043): one request per result, a link under 8 KiB, and a tool error instead of
  asking again with the link the human was already sent.
- The audit row (``mia.mcp.server``) records ``input_required`` with the request key, which is the link's
  purpose (``credential``, ``oauth`` ...) or ``confirm``; never the link (``input_required_note``).
- ``need_human_confirm(context, operation, summary, payload, ...)`` (P16.22) is for an irreversible CLI job
  with no panel screen (``mia.manage.confirm.CONFIRMED_OPERATIONS``): it makes a ``confirm`` link bound to
  the operation, the token and the request digest, seals the request in the vault under the link and asks
  by ``need_url``. Nothing runs from the call; the job runs only from the confirm page
  (``mia.panel_api.confirm_page``). The retry with the returned ``requestState`` gets a ``ConfirmStatus``:
  ``pending``, ``done``, ``failed`` (redacted reason) or ``expired``.
"""

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.request_state import AESGCMRequestStateCodec, InvalidRequestState, RequestStateSecurity
from mcp.types import (
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitRequestURLParams,
    ElicitResult,
    InputRequiredResult,
)
from mcp_types.version import is_version_at_least
from pydantic import BaseModel, Field
from sqlalchemy import Engine

from mia.manage.confirm import CONFIRMED_OPERATIONS, check_request, seal_request
from mia.mcp.untrusted import escape, field_mark
from mia.state.human_links import DEFAULT_TTL, HumanLinkStore, LinkState
from mia.state.schema import HUMAN_LINK_PURPOSES
from mia.vault import Vault

__all__ = [
    "CONFIRM",
    "CONFIRM_PATH",
    "MAX_LINK_BYTES",
    "ConfirmStatus",
    "EarlierStep",
    "MasterKeyStateCodec",
    "PrintedLink",
    "asked_link",
    "confirmation",
    "declares_form",
    "declares_url",
    "earlier_link",
    "earlier_step",
    "input_required_note",
    "loopback_hint",
    "need_confirm",
    "need_human_confirm",
    "need_url",
    "state_security",
]

INPUT_REQUIRED_VERSION: Final = "2026-07-28"
MAX_LINK_BYTES: Final = 8 * 1024
"""claude.ai refuses longer URL requests (ADR-0043)."""
CONFIRM: Final = "confirm"
"""The request key and ``requestState`` of a form confirm."""
_LINK_STATE: Final = "link:"
CONFIRM_PATH: Final = "/confirm/"
"""The single-use confirm page of an irreversible job (``mia.panel_api.confirm_page``)."""
_STATE_KDF_INFO: Final = b"mia/mcp/request-state/v1"
_ORIGIN = re.compile(r"^(?:https://[^/\s]+|http://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?)/\S*$")
_SECRET_NAME = re.compile(r"secret|password|passwd|token|api.?key|private.?key|credential|totp|otp", re.I)
_FORM_TYPES: Final = frozenset({"string", "number", "integer", "boolean"})


def _modern(context: Context[Any, Any]) -> bool:
    version = context.protocol_version
    return version is not None and is_version_at_least(version, INPUT_REQUIRED_VERSION)


def declares_url(context: Context[Any, Any]) -> bool:
    """The call is 2026-07-28 or later and its client capabilities declare ``elicitation.url``."""
    capabilities = context.client_capabilities
    elicitation = capabilities.elicitation if capabilities is not None else None
    return _modern(context) and elicitation is not None and elicitation.url is not None


def declares_form(context: Context[Any, Any]) -> bool:
    """The call is 2026-07-28 or later and declares form mode (``form``, or a bare ``elicitation: {}``)."""
    capabilities = context.client_capabilities
    elicitation = capabilities.elicitation if capabilities is not None else None
    if not _modern(context) or elicitation is None:
        return False
    return elicitation.form is not None or elicitation.url is None


def _cannot_open(panel_page: str, what: str) -> ToolError:
    return ToolError(
        f"This client cannot open MIA's secure page: it declares no {what} elicitation. "
        f"Ask the human to open the MIA panel at {panel_page} and finish the step there."
    )


def asked_link(context: Context[Any, Any]) -> str | None:
    """The link ID this call asked the human with on an earlier round (unsealed by the SDK), or ``None``."""
    state = context.request_state
    if isinstance(state, str) and state.startswith(_LINK_STATE):
        return state.removeprefix(_LINK_STATE) or None
    return None


@dataclass(frozen=True)
class PrintedLink:
    """``need_url``'s answer for a client without URL elicitation (P16.10): the tool serves it as an ordinary
    result, and the agent shows ``link`` to the human as plain text."""

    link: str
    expires_at: str
    """ISO 8601 UTC."""
    message: str
    """The sentence for the human: what the page is for, that they sign in to MIA there, single use."""


@dataclass(frozen=True)
class EarlierStep:
    """``earlier_step``'s answer: the link whose outcome this call reports, or the link it must replace."""

    report: LinkState | None
    """The earlier link whose outcome is the step's; ``None`` when the tool makes a link."""
    replaces: LinkState | None = None
    """An unused, pending link URL elicitation sent (P16.26) that a printed replacement stands in for."""


def earlier_link(
    context: Context[Any, Any],
    engine: Engine,
    *,
    purposes: tuple[str, ...],
    principal: str,
    subject: str | None,
    payload_digest: str | None = None,
    project_id: str | None = None,
    new_link: bool = False,
    now: datetime | None = None,
) -> LinkState | None:
    """The printed link an earlier call made for the same step, whose outcome this call reports.

    ``None`` (make a link) when the call declares URL mode (it learns outcomes through ``requestState``),
    carries a ``requestState``, asks for ``new_link``, finds no earlier link, or finds one that ran out unused
    (nobody can open it any more, so the tool makes a new one) or one still unused that URL elicitation sent
    (P16.26: this client never received it, and the client that did may have closed before showing it). A used
    elicited link is reported: its outcome is the step's. When the newest link is an unused replacement
    (``HumanLinkStore.replace``) and a link of its step was opened after it was made, the opened one is
    reported (P16.29, P16 review r1)."""
    return earlier_step(
        context,
        engine,
        purposes=purposes,
        principal=principal,
        subject=subject,
        payload_digest=payload_digest,
        project_id=project_id,
        new_link=new_link,
        now=now,
    ).report


def earlier_step(
    context: Context[Any, Any],
    engine: Engine,
    *,
    purposes: tuple[str, ...],
    principal: str,
    subject: str | None,
    payload_digest: str | None = None,
    project_id: str | None = None,
    new_link: bool = False,
    now: datetime | None = None,
) -> EarlierStep:
    """``earlier_link`` that also names the unused elicited link a new printed link replaces (P16 review r1),
    so the tool makes it with ``HumanLinkStore.replace``: bound to the same step, and never once that link was
    used. Only a replacement made that way gives way to a link of its own step opened after it was made."""
    if new_link or declares_url(context) or context.request_state is not None:
        return EarlierStep(None)
    earlier = HumanLinkStore(engine).latest(
        purposes=purposes,
        principal=principal,
        subject=subject,
        payload_digest=payload_digest,
        project_id=project_id,
        now=now,
    )
    if earlier is not None and not earlier.used and earlier.replaces is not None:
        # P16.29: the human may finish an older link after a newer one replaced it (revision 0040 marks a
        # printed link from revision 0039 as elicited, so its poll prints a replacement); the step is the
        # older link's, never the newer unused one's
        opened = HumanLinkStore(engine).latest(
            purposes=purposes,
            principal=principal,
            subject=subject,
            payload_digest=payload_digest,
            project_id=project_id,
            used_only=True,
            # only the replacement's own step (P16 review r1): a link of another request with the same
            # binding, finished in the same second, is never this step's outcome
            step=earlier.step,
            now=now,
        )
        if opened is not None and opened.used_at is not None and opened.used_at >= earlier.link.created_at:
            return EarlierStep(opened)
    if earlier is None or earlier.outcome == "expired":
        return EarlierStep(None)
    if earlier.elicited and not earlier.used and earlier.outcome == "pending":
        return EarlierStep(None, replaces=earlier)
    return EarlierStep(earlier)


def need_url(
    context: Context[Any, Any],
    link_url: str,
    message: str,
    *,
    link_id: str,
    purpose: str,
    panel_page: str,
    expires_at: datetime | None = None,
) -> InputRequiredResult | PrintedLink:
    """Ask the human to open ``link_url`` (MIA's single-use page) through the client's URL elicitation.

    Without URL mode, a call given the link's ``expires_at`` gets a ``PrintedLink`` (P16.10); without
    ``expires_at`` it raises ``ToolError`` naming ``panel_page``. Raises ``ToolError`` too when the link is
    not an absolute MIA URL under 8 KiB, and when this round already carries the same link (the human was
    sent it: the tool reports the outcome or makes a new link, it never repeats one).
    """
    if purpose not in HUMAN_LINK_PURPOSES:
        raise ValueError(f"unknown link purpose {purpose!r}")
    url_mode = declares_url(context)
    if not url_mode and expires_at is None:
        raise _cannot_open(panel_page, "URL")
    if not _ORIGIN.match(link_url) or len(link_url.encode()) >= MAX_LINK_BYTES:
        raise ToolError("MIA could not build a valid link for this step; check the public URL in Settings")
    if not link_id or link_id not in link_url:
        raise ValueError("the link URL must carry its link ID")
    if not url_mode and expires_at is not None:
        return PrintedLink(
            link=link_url,
            expires_at=expires_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            message=message,
        )
    if asked_link(context) == link_id:
        raise ToolError(
            "The human was already sent this link and has not finished the step; "
            "call the tool again without requestState for a new link."
        )
    request = ElicitRequest(params=ElicitRequestURLParams(message=message, url=link_url))
    return InputRequiredResult(input_requests={purpose: request}, request_state=_LINK_STATE + link_id)


def _check_form_schema(schema: Mapping[str, Any]) -> None:
    if schema.get("type") != "object" or not isinstance(schema.get("properties"), Mapping):
        raise ValueError("a confirm form is a flat object schema")
    for name, prop in schema["properties"].items():
        if _SECRET_NAME.search(str(name)) or not isinstance(prop, Mapping):
            raise ValueError(f"a confirm form never asks for a secret ({name!r}); use a URL page")
        if prop.get("type") not in _FORM_TYPES or prop.get("format") == "password" or prop.get("writeOnly"):
            raise ValueError(f"a confirm form field is a plain value, never a secret ({name!r})")


def need_confirm(
    context: Context[Any, Any], schema: Mapping[str, Any], message: str, *, panel_page: str
) -> InputRequiredResult:
    """Ask the human to confirm a reversible change through the client's form elicitation.

    Raises ``ToolError`` naming ``panel_page`` when the call declares no form mode, and ``ValueError``
    when the schema could carry a secret (form mode never does, U-08)."""
    _check_form_schema(schema)
    if not declares_form(context):
        raise _cannot_open(panel_page, "form")
    request = ElicitRequest(params=ElicitRequestFormParams(message=message, requested_schema=dict(schema)))
    return InputRequiredResult(input_requests={CONFIRM: request}, request_state=CONFIRM)


def confirmation(context: Context[Any, Any]) -> ElicitResult | None:
    """The human's answer to this call's form confirm, or ``None`` when none was asked or answered."""
    if context.request_state != CONFIRM:
        return None
    answer = (context.input_responses or {}).get(CONFIRM)
    return answer if isinstance(answer, ElicitResult) else None


class ConfirmStatus(BaseModel):
    """What the agent learns about a confirm it asked for: the outcome, never the human's answer."""

    provenance: str = Field(description="Where this answer comes from (U-03).")
    untrusted: dict[str, object] = Field(
        default_factory=lambda: field_mark(["reason"]), description="Fields holding untrusted text (S-08)."
    )
    operation: str = Field(description="The operation the human was asked to confirm.")
    outcome: str = Field(description="pending, done, failed or expired.")
    reason: str | None = Field(description="Why the job failed (redacted, untrusted); null otherwise.")


def _status_of(
    links: HumanLinkStore, link_id: str, operation: str, principal: str, now: datetime
) -> ConfirmStatus:
    link = links.find(link_id)
    if link is not None and (
        link.purpose != "confirm" or link.subject != operation or link.principal != principal
    ):
        raise ToolError("that link was not made for this operation and token")
    outcome = links.outcome(link_id, now=now) if link is not None else "expired"
    if outcome not in ("pending", "done", "failed", "expired"):
        outcome = "expired"
    reason = links.outcome_reason(link_id) if outcome == "failed" else None
    return ConfirmStatus(
        provenance=(
            "provenance: the state of MIA's single-use confirm link for this operation, read by MIA at "
            f"{now.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}"
        ),
        operation=operation,
        outcome=outcome,
        reason=None if reason is None else escape(reason),
    )


def need_human_confirm(
    context: Context[Any, Any],
    operation: str,
    summary: str,
    payload: Mapping[str, Any],
    *,
    engine: Engine,
    vault: Vault,
    principal: str,
    base_url: str,
    project_id: str | None = None,
    now: datetime | None = None,
) -> InputRequiredResult | ConfirmStatus:
    """Ask the human to confirm an irreversible job on MIA's single-use page; nothing runs from the call.

    ``operation`` must be in ``CONFIRMED_OPERATIONS``; ``summary`` and ``payload`` are what the page shows
    (marked as written by the agent, S-08) and what the job gets. On the retry this returns the link's
    ``ConfirmStatus``. ``base_url`` is ``page_origin(engine)``: the public URL, else the loopback address
    (P20.02). A client without URL mode gets a tool error naming the CLI command and no link is made."""
    at = datetime.now(UTC) if now is None else now
    links = HumanLinkStore(engine)
    asked = asked_link(context)
    if asked is not None:
        return _status_of(links, asked, operation, principal, at)
    digest = check_request(operation, summary, payload)
    job = CONFIRMED_OPERATIONS[operation]
    if not declares_url(context):
        raise ToolError(
            "This client cannot open MIA's secure page: it declares no URL elicitation. Ask the human to "
            f"run `{job.cli}` on the MIA server instead."
        )
    link = links.create(
        "confirm",
        principal=principal,
        subject=operation,
        payload_digest=digest,
        project_id=project_id,
        now=at,
    )
    seal_request(vault, link.link_hash, operation, summary, payload)
    asked_human = need_url(
        context,
        f"{base_url.rstrip('/')}{CONFIRM_PATH}{link.link_id}",
        f"Open MIA's page to confirm: {job.title}. You sign in to MIA there and enter your password or "
        "code again; nothing runs until you confirm. The link works once, for 15 minutes."
        + loopback_hint(base_url.rstrip("/")),
        link_id=link.link_id,
        purpose="confirm",
        panel_page=CONFIRM_PATH,
    )
    if not isinstance(asked_human, InputRequiredResult):  # URL mode was checked above, no expires_at given
        raise ToolError("MIA could not ask for the confirm; try again")
    return asked_human


def loopback_hint(origin: str) -> str:
    """The step text of a link on the loopback address (no public URL, P20.02), so a human on another machine
    never opens their own localhost; empty for a public HTTPS link. Plain ``http`` is loopback only (S-09)."""
    parts = urlsplit(origin)
    if parts.scheme != "http":
        return ""
    port = parts.port or 80
    return (
        f" Open it on the MIA host, or through `ssh -L {port}:127.0.0.1:{port} <server>` from your computer."
    )


def input_required_note(result: InputRequiredResult) -> str:
    """The audit text of an asking result: the request keys (link purpose or ``confirm``), never the link."""
    keys = sorted((result.input_requests or {}).keys())
    return "input_required: " + (", ".join(keys) if keys else "state only")


def _derive_state_key(master: bytes) -> bytes:
    return HKDF(algorithm=SHA256(), length=32, salt=None, info=_STATE_KDF_INFO).derive(master)


class MasterKeyStateCodec:
    """``RequestStateCodec`` under a key derived from the master key, read when first needed.

    The master key is loaded in the app's lifespan, after the server is built, so the codec reads it
    through ``key``. While no key is loaded nothing is sealed (an internal error) and nothing unseals."""

    def __init__(self, key: Callable[[], bytes | None]) -> None:
        self._key = key
        self._cached: tuple[bytes, AESGCMRequestStateCodec] | None = None

    def _codec(self) -> AESGCMRequestStateCodec | None:
        master = self._key()
        if master is None:
            return None
        fingerprint = hashlib.sha256(master).digest()
        if self._cached is None or self._cached[0] != fingerprint:
            self._cached = (fingerprint, AESGCMRequestStateCodec([_derive_state_key(master)]))
        return self._cached[1]

    def seal(self, payload: bytes) -> str:
        codec = self._codec()
        if codec is None:
            raise RuntimeError("the master key is not loaded")
        return codec.seal(payload)

    def unseal(self, token: str) -> bytes:
        codec = self._codec()
        if codec is None:
            raise InvalidRequestState("no key")
        return codec.unseal(token)


def state_security(key: Callable[[], bytes | None]) -> RequestStateSecurity:
    """The server's ``requestState`` policy: master-key-derived sealing, valid as long as a link (15 min)."""
    return RequestStateSecurity(codec=MasterKeyStateCodec(key), ttl=DEFAULT_TTL.total_seconds())
