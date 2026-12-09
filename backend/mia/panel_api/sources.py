# SPDX-License-Identifier: AGPL-3.0-only

"""Source cards (P2.06, J-02; docs/panel/panel.md#source-cards). Every route needs a session.

- ``GET /api/sources``: one card per shipped connector in the wizard's category order (revenue, store,
  ads, analytics, ad revenue, MMP): the step-by-step guide to the official console, the credential form
  generated from ``auth.credential_schema``, the source's constraint notice and its existing connections.
- ``POST /api/sources/{source}/connections``: create a connection with its credential (sealed in the
  vault, never shown again, U-08). A project-level connection names its owner project.
- ``POST /api/sources/{source}/connect``: "Test and save" (P11.17 review): test the typed credential first
  and persist it only once the source accepts it, as a new connection or over the named connection's key.
  A failed key leaves nothing behind (no connection, no vault record, the old key and status untouched), so
  the panel never holds a saved credential in a form (U-08); a replacement must name a connection of this
  source and, for a project-only source, of the project it is typed for (U-09). A key that works is saved
  with the ``active`` status this test earned in one transaction (review r2): never a status read before
  the test ran, and never a saved key behind a failed status write. ``ok: false`` and every 4xx mean
  nothing was saved; any other failure may follow a saved key, so the panel drops the typed key then too.
  Duplicate guard (P11.49): a new key that passed is compared, by a salted hash of its identity
  (service-account ``client_email`` plus the ids typed in visible fields, ``mia.state.identity``), with the
  source's connections in the same owner scope; a match answers 409 "Already connected as <name>" with that
  connection, and nothing is saved until the owner picks "Replace key" (``connection_id``) or "Add anyway"
  (``allow_duplicate``).
- **Not syncing (P14.08):** a connector marked ``schedulable = False`` (no scheduler entry point yet) keeps
  its card with ``syncs: false``; the panel says "Not syncing in this version", and both save routes refuse
  its key with 409 before the source is called, so no connection waits for pulls that would only stop.
- ``POST /api/connections/{id}/test``: the connector's ``test_connection``; a failure comes back as a
  readable reason with a link to the fix, and the connection's status follows (``auth_error`` turns the
  card red, J-09). A passed test plans the first sync of every stream that is on and has none planned
  (``next_due`` = now, P13.31), so the panel says when it starts.
- ``POST /api/connections/{id}/discover``: the accounts, apps and properties the credential sees, each
  with the project it is bound to; the owner marks the project's parts with ``POST
  /api/projects/{id}/bindings``.

Test and discovery call the source only through the connector (T-07, U-05) and never write the warehouse
(T-01). The credential's values are registered with the redactor before the call, so no reason, label or
log line can carry them (S-01).
"""

import asyncio
import json
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from mia.connectors.base.card import (
    NOT_SYNCING,
    CardConnector,
    ReadableError,
    readable_error,
    syncs_on_schedule,
)
from mia.connectors.base.errors import AuthError, ConnectorError, TransientError
from mia.connectors.base.spec import AuthType, Category, ConnectionLevel, ConnectorSpec
from mia.panel_api.auth import require_session
from mia.panel_api.connections import (
    ConnectionDetail,
    connection_detail,
    panel_now,
    plan_first_sync,
    source_connectors,
    state_engine,
    vault_of,
)
from mia.panel_api.forms import CredentialField, credential_fields, validate_credential
from mia.scheduler.manual import needs_sign_in
from mia.state.connections import credential_record_id, record_credential_fields
from mia.state.holds import StreamHoldStore
from mia.state.identity import identity_hash, same_identity, set_identity_hash
from mia.state.part_names import PartNameStore
from mia.state.projects import (
    SELECTOR_TYPES,
    Connection,
    ProjectModelError,
    ProjectNotFoundError,
    ProjectStore,
)
from mia.vault import REDACTOR, SealedRecord, Secret

__all__ = ["CARD_CATEGORIES", "router"]

CARD_CATEGORIES: tuple[Category, ...] = (
    Category.REVENUE,
    Category.STORE,
    Category.ADS,
    Category.ANALYTICS,
    Category.AD_REVENUE,
    Category.MMP,
)
"""The order of wizard step 6; ``reference`` sources (ECB FX) need no card."""

CALL_TIMEOUT_SECONDS = 60.0


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GuideStepInfo(_Body):
    text: str
    url: str | None
    """The official console page for this step, if it has one."""


class GuideLinkInfo(_Body):
    title: str
    """The link text: where the guide leads (P13.14), e.g. "Adapty docs: S3 export"."""
    url: str


class CardConnection(_Body):
    """An existing connection of the source the card can reuse; never a credential (U-08)."""

    connection_id: str
    display_name: str
    level: Literal["account", "project"]
    owner_project_id: str | None
    status: str
    credential_set: bool
    needs_sign_in: bool
    """An OAuth-user source whose saved client still waits for the browser sign-in (P13.25)."""
    expires_at: str | None
    """When the saved token expires, if the source reports it (the catalog tile says "expires in N days")."""


class SourceCard(_Body):
    source: str
    display_name: str
    category: Literal["revenue", "store", "ads", "analytics", "ad_revenue", "mmp"]
    connection_level: Literal["account", "project"]
    verification: Literal["account", "docs"]
    """``docs``: checked only against the official API documentation, not yet on a real account (ADR-0033)."""
    auth_type: Literal["oauth2_user", "service_account", "api_key", "jwt_es256"]
    notice: str | None
    """A constraint stated before anything is entered (e.g. TikTok accepts companies only, R-03)."""
    setup_minutes: int | None
    """About how long getting the required fields takes (``auth.setup_minutes``); the tile says "~N min"."""
    guide: list[GuideStepInfo]
    guides: list[GuideLinkInfo]
    """The official setup guides (https), each named by its destination."""
    credential_fields: list[CredentialField]
    connections: list[CardConnection]
    syncs: bool
    """``false``: MIA cannot pull this source on a schedule yet; the card says "Not syncing in this version"
    and saving a key is refused (P14.08)."""


class SourceConnect(_Body):
    display_name: str = Field(min_length=1, max_length=200)
    project_id: str | None = Field(default=None, max_length=64)
    """The owner project; required for a project-level source, refused for an account-level one."""
    values: dict[str, str] = Field(max_length=50)


class SourceTestAndSave(_Body):
    """The typed credential of "Test and save"; nothing is persisted unless the source accepts it."""

    connection_id: str | None = Field(default=None, min_length=1, max_length=64)
    """Replace this connection's key; ``None`` creates a new connection."""
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    """The new connection's name; required without ``connection_id``."""
    project_id: str | None = Field(default=None, max_length=64)
    """The owner project of a project-level source, new or replaced (U-09); refused for an account one."""
    values: dict[str, str] = Field(max_length=50)
    allow_duplicate: bool | None = None
    """``true`` is "Add anyway" (P11.49): save a new connection though one with its identity exists."""


class DuplicateConnection(_Body):
    """The 409 of "Test and save" (P11.49): the key belongs to a connection that already exists."""

    message: str
    """"Already connected as <name>"."""
    connection_id: str
    """The existing connection "Replace key" targets."""
    display_name: str


class DuplicateConnectionError(_Body):
    detail: DuplicateConnection


class CardError(_Body):
    kind: str
    reason: str
    fix_url: str | None
    """Where to fix it: the official setup guide, when the problem is the credential or the request."""


class ConnectionTestResult(_Body):
    ok: bool
    message: str | None
    error: CardError | None
    status: str
    """The connection's status after the test (``active``, ``auth_error``…)."""


class TestAndSaveResult(_Body):
    ok: bool
    message: str | None
    error: CardError | None
    connection_id: str | None
    """The saved connection, only when the key worked; a failed key saves nothing."""


class DiscoveredPartInfo(_Body):
    selector_type: str
    selector_value: str
    label: str
    name: str | None = None
    """The name the source gives the part without its ID (P13.26); ``None`` when it reports none."""
    detail: str | None = None
    """A short fact the source reports with it, e.g. the account currency (P13.26)."""
    project_id: str | None
    """The project this part is bound to, if any."""
    project_name: str | None


class DiscoveryResult(_Body):
    ok: bool
    parts: list[DiscoveredPartInfo]
    error: CardError | None


# --- helpers ---------------------------------------------------------------------------------------------


def _card_connector(request: Request, source: str) -> CardConnector:
    connector = source_connectors(request).get(source)
    if connector is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no connector for {source} in this build")
    return connector


def _is_card(spec: ConnectorSpec) -> bool:
    return spec.category in CARD_CATEGORIES and spec.auth.type is not AuthType.NONE


def _check_syncs(connector: CardConnector) -> None:
    """A source the scheduler cannot pull yet saves no key (P14.08): its connection would never sync."""
    if not syncs_on_schedule(connector):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{NOT_SYNCING}: MIA can't pull {connector.spec.display_name} data on a schedule yet, so it "
            "cannot be connected",
        )


def _connection(store: ProjectStore, connection_id: str) -> Connection:
    found = next((c for c in store.snapshot().connections if c.connection_id == connection_id), None)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"connection {connection_id} does not exist")
    return found


def _credential(request: Request, connection: Connection) -> dict[str, str]:
    vault = vault_of(request)
    record = credential_record_id(connection.connection_id)
    if not vault.exists(record):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "no credential is saved for this connection; save one first"
        )
    sealed = vault.get(record)
    values = json.loads(sealed.reveal())
    credential = {str(k): str(v) for k, v in values.items()} if isinstance(values, Mapping) else {}
    for value in credential.values():
        REDACTOR.register(value)  # each field, not only the whole record (S-01)
    return credential


def _sealed(request: Request, connection_id: str, values: dict[str, str]) -> SealedRecord:
    """The connection's credential sealed for its record; saved with the connection's row or status."""
    return vault_of(request).sealed(
        credential_record_id(connection_id), Secret(json.dumps(values, sort_keys=True))
    )


def _card_error(error: ConnectorError, spec: ConnectorSpec) -> CardError:
    readable: ReadableError = readable_error(error, spec)
    return CardError(kind=readable.kind, reason=REDACTOR.redact(readable.reason), fix_url=readable.fix_url)


def _status_after(
    store: ProjectStore, connection: Connection, error: ConnectorError | None, at: datetime
) -> str:
    """A passed test makes the connection active and records when (``credential_checked_at``, P15.05); a
    rejected credential marks it ``auth_error``."""
    if error is None:
        new = "active"
        store.mark_credential_checked(connection.connection_id, at)
    elif isinstance(error, AuthError):
        new = "auth_error"
    else:
        return connection.status
    if new != connection.status:
        store.set_connection_status(connection.connection_id, new)
    return new


def _check_owner(store: ProjectStore, spec: ConnectorSpec, project_id: str | None) -> None:
    """A project-level source names an existing owner project; an account-level one names none."""
    if spec.connection_level is ConnectionLevel.PROJECT:
        if project_id is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"{spec.display_name} is connected per project"
            )
        if store.snapshot().project(project_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"project {project_id} does not exist")
    elif project_id is not None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{spec.display_name} is connected once for every project; mark this project's part after"
            " discovery",
        )


def _replaced(
    store: ProjectStore, spec: ConnectorSpec, connection_id: str, project_id: str | None
) -> Connection:
    """The connection whose key "Test and save" replaces: this source's, of the typed-for project (U-09)."""
    connection = _connection(store, connection_id)
    if connection.source != spec.id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"connection {connection_id} is not a {spec.display_name} one",
        )
    if connection.owner_project_id != project_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"connection {connection_id} does not belong to the project this key is for",
        )
    return connection


def _identity_parts(spec: ConnectorSpec, values: Mapping[str, str]) -> list[str]:
    """Who a credential is, never a secret (P11.49): a service-account key's ``client_email`` (the JSON is
    parsed here, not stored) and the values of the required visible fields that are ids, not choices."""
    parts: list[str] = []
    for field in credential_fields(spec):
        value = values.get(field.name, "").strip()
        if not value:
            continue
        if field.secret:
            try:
                parsed = json.loads(value)
            except ValueError:
                continue
            email = parsed.get("client_email") if isinstance(parsed, Mapping) else None
            if isinstance(email, str) and email.strip():
                parts.append(f"client_email={email.strip().lower()}")
        elif field.required and field.options is None:
            parts.append(f"{field.name}={value}")
    return parts


def _identity(request: Request, spec: ConnectorSpec, values: Mapping[str, str]) -> str | None:
    return identity_hash(state_engine(request), spec.id, _identity_parts(spec, values))


def _timeout(spec: ConnectorSpec) -> TransientError:
    return TransientError(f"no answer from {spec.display_name} within {int(CALL_TIMEOUT_SECONDS)} seconds")


# --- routes ----------------------------------------------------------------------------------------------

router = APIRouter(tags=["sources"], dependencies=[Depends(require_session)])

ConnectionId = Annotated[str, Path(min_length=1, max_length=64)]


@router.get("/sources", operation_id="listSourceCards")
async def list_source_cards(
    request: Request, project_id: Annotated[str | None, Query(max_length=64)] = None
) -> list[SourceCard]:
    """One card per shipped connector in category order; ``project_id`` limits project-level connections."""
    store = ProjectStore(state_engine(request))
    snapshot = store.snapshot()
    if project_id is not None and snapshot.project(project_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"project {project_id} does not exist")
    vault = vault_of(request)
    shipped = [c for c in source_connectors(request).values() if _is_card(c.spec)]
    shipped.sort(
        key=lambda c: (CARD_CATEGORIES.index(c.spec.category), c.spec.display_name.lower(), c.spec.id)
    )
    cards = []
    for connector in shipped:
        spec = connector.spec
        connections = [
            CardConnection(
                connection_id=c.connection_id,
                display_name=c.display_name,
                level=c.level,  # type: ignore[arg-type]  # the store admits only LEVELS
                owner_project_id=c.owner_project_id,
                status=c.status,
                credential_set=vault.exists(credential_record_id(c.connection_id)),
                needs_sign_in=needs_sign_in(vault, spec, c.connection_id),
                expires_at=(
                    c.expires_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if c.expires_at else None
                ),
            )
            for c in snapshot.connections
            if c.source == spec.id
            and (c.level == "account" or project_id is None or c.owner_project_id == project_id)
        ]
        cards.append(
            SourceCard(
                source=spec.id,
                display_name=spec.display_name,
                category=spec.category.value,  # type: ignore[arg-type]  # filtered by _is_card
                connection_level=spec.connection_level.value,
                verification=spec.verification.value,
                auth_type=spec.auth.type.value,  # type: ignore[arg-type]  # NONE is filtered out
                notice=spec.auth.notice,
                setup_minutes=spec.auth.setup_minutes,
                guide=[GuideStepInfo(text=s.text, url=s.url) for s in spec.auth.steps],
                guides=[GuideLinkInfo(title=g.title, url=g.url) for g in spec.auth.guides],
                credential_fields=credential_fields(spec),
                connections=connections,
                syncs=syncs_on_schedule(connector),
            )
        )
    return cards


@router.post(
    "/sources/{source}/connections",
    operation_id="createSourceConnection",
    status_code=status.HTTP_201_CREATED,
)
async def create_source_connection(
    source: Annotated[str, Path(min_length=1, max_length=41)], body: SourceConnect, request: Request
) -> ConnectionDetail:
    """A new connection with its credential; test and discovery follow on the card."""
    connector = _card_connector(request, source)
    spec = connector.spec
    if not _is_card(spec):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{source} has no source card")
    _check_syncs(connector)
    store = ProjectStore(state_engine(request))
    _check_owner(store, spec, body.project_id)
    values = validate_credential(spec, body.values)
    connection_id = f"{spec.id.replace('_', '-')}-{secrets.token_hex(4)}"
    try:
        # the row and its key in one transaction: a refused key leaves no connection without one (review r2)
        store.add_connection(
            connection_id,
            source=spec.id,
            level=spec.connection_level.value,
            display_name=body.display_name,
            owner_project_id=body.project_id,
            status="untested",
            credential=_sealed(request, connection_id, values),
        )
    except ProjectModelError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    record_credential_fields(store.engine, connection_id, values)  # names only (P11.52, U-08)
    return connection_detail(request, connection_id)


@router.post(
    "/sources/{source}/connect",
    operation_id="testAndSaveSourceConnection",
    responses={status.HTTP_409_CONFLICT: {"model": DuplicateConnectionError}},
)
async def test_and_save(
    source: Annotated[str, Path(min_length=1, max_length=41)], body: SourceTestAndSave, request: Request
) -> TestAndSaveResult:
    """Test the typed credential, then save it only if the source accepts it (P11.17 review, U-08, U-09)."""
    connector = _card_connector(request, source)
    spec = connector.spec
    if not _is_card(spec):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{source} has no source card")
    _check_syncs(connector)
    store = ProjectStore(state_engine(request))
    _check_owner(store, spec, body.project_id)
    replaced = (
        None if body.connection_id is None else _replaced(store, spec, body.connection_id, body.project_id)
    )
    if replaced is None and body.display_name is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a new connection needs its name")
    values = validate_credential(spec, body.values)
    for value in values.values():
        REDACTOR.register(str(value))  # each field, before the source can echo it back (S-01)
    try:
        check = await asyncio.wait_for(connector.test_connection(values), CALL_TIMEOUT_SECONDS)
    except TimeoutError:
        failure: ConnectorError = _timeout(spec)
    except ConnectorError as exc:
        failure = exc
    else:
        identity = _identity(request, spec, values)
        if replaced is None and identity is not None and body.allow_duplicate is not True:
            # P11.49: the same account connected again; nothing is saved until the owner chooses
            match = same_identity(state_engine(request), spec.id, body.project_id, identity)
            if match is not None:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    DuplicateConnection(
                        message=f"Already connected as {match.display_name}",
                        connection_id=match.connection_id,
                        display_name=match.display_name,
                    ).model_dump(),
                )
        connection_id = (
            f"{spec.id.replace('_', '-')}-{secrets.token_hex(4)}"
            if replaced is None
            else replaced.connection_id
        )
        credential = _sealed(request, connection_id, values)
        # review r2: the key and the status this test earned commit together or not at all, so a failed
        # write keeps the old key and status; the status is this test's, never one read before it ran
        try:
            if replaced is None:
                store.add_connection(
                    connection_id,
                    source=spec.id,
                    level=spec.connection_level.value,
                    display_name=body.display_name or spec.display_name,
                    owner_project_id=body.project_id,
                    status="active",
                    credential=credential,
                    identity_hash=identity,
                )
            else:
                store.set_connection_status(connection_id, "active", credential=credential)
                set_identity_hash(state_engine(request), connection_id, identity)
            store.mark_credential_checked(connection_id, panel_now(request))  # this test passed (P15.05)
        except ProjectNotFoundError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
        except ProjectModelError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
        record_credential_fields(state_engine(request), connection_id, values)  # names only (P11.52, U-08)
        # like a passed connection test (P13.31): the first sync is planned where the scheduler pulls
        if getattr(request.app.state, "pulls_connectors", False) is True:
            plan_first_sync(state_engine(request), connection_id, spec, datetime.now(UTC), connector)
        return TestAndSaveResult(
            ok=True, message=REDACTOR.redact(check.message), error=None, connection_id=connection_id
        )
    # nothing is saved and an existing connection keeps its key and status
    return TestAndSaveResult(ok=False, message=None, error=_card_error(failure, spec), connection_id=None)


@router.post("/connections/{connection_id}/test", operation_id="testConnection")
async def test_connection(connection_id: ConnectionId, request: Request) -> ConnectionTestResult:
    """Prove the saved credential with the connector's smallest call; a failure says why and where to fix."""
    store = ProjectStore(state_engine(request))
    connection = _connection(store, connection_id)
    connector = _card_connector(request, connection.source)
    credential = _credential(request, connection)
    StreamHoldStore(store.engine).release(connection_id)  # P11.39: pressing Test ends the feeds' holds
    try:
        check = await asyncio.wait_for(connector.test_connection(credential), CALL_TIMEOUT_SECONDS)
    except TimeoutError:
        failure: ConnectorError = _timeout(connector.spec)
    except ConnectorError as exc:
        failure = exc
    else:
        new_status = _status_after(store, connection, None, panel_now(request))
        record_credential_fields(store.engine, connection_id, credential)  # names only (P11.52, U-08)
        # P11.49: a connection saved before the guard gets its identity on its next passed test
        set_identity_hash(store.engine, connection_id, _identity(request, connector.spec, credential))
        # P13.31 (R-06, V-01): a verified key gets its first sync planned right away, but only where this
        # process's scheduler pulls connectors: a plan nothing consumes would promise a sync that never
        # starts (P11.13, P13 review r1)
        if getattr(request.app.state, "pulls_connectors", False) is True:
            plan_first_sync(
                state_engine(request), connection_id, connector.spec, datetime.now(UTC), connector
            )
        return ConnectionTestResult(
            ok=True,
            message=REDACTOR.redact(check.message),
            error=None,
            status=new_status,
        )
    return ConnectionTestResult(
        ok=False,
        message=None,
        error=_card_error(failure, connector.spec),
        status=_status_after(store, connection, failure, panel_now(request)),
    )


@router.post("/connections/{connection_id}/discover", operation_id="discoverConnection")
async def discover_connection(connection_id: ConnectionId, request: Request) -> DiscoveryResult:
    """What the credential sees, each part with the project it is bound to (if any)."""
    store = ProjectStore(state_engine(request))
    connection = _connection(store, connection_id)
    connector = _card_connector(request, connection.source)
    credential = _credential(request, connection)
    try:
        found = await asyncio.wait_for(connector.discover(credential), CALL_TIMEOUT_SECONDS)
    except TimeoutError:
        failure: ConnectorError = _timeout(connector.spec)
    except ConnectorError as exc:
        failure = exc
    else:
        snapshot = store.snapshot()
        names = {p.project_id: p.name for p in snapshot.projects}
        owners = {
            (b.selector_type, b.selector_value): b.project_id
            for b in snapshot.bindings
            if b.connection_id == connection_id
        }
        parts: dict[tuple[str, str], DiscoveredPartInfo] = {}
        for part in found:
            key = (part.selector_type, part.selector_value)
            if part.selector_type not in SELECTOR_TYPES or key in parts:
                continue  # a binding type the project model does not know cannot be marked
            owner = owners.get(key)
            parts[key] = DiscoveredPartInfo(
                selector_type=part.selector_type,
                selector_value=part.selector_value,
                label=REDACTOR.redact(part.label),
                name=None if part.name is None else REDACTOR.redact(part.name),
                detail=None if part.detail is None else REDACTOR.redact(part.detail),
                project_id=owner,
                project_name=names.get(owner) if owner is not None else None,
            )
        PartNameStore(state_engine(request)).save(
            connection_id, ((p.selector_type, p.selector_value, p.name, p.detail) for p in parts.values())
        )
        _status_after(store, connection, None, panel_now(request))
        return DiscoveryResult(ok=True, parts=[parts[k] for k in sorted(parts)], error=None)
    _status_after(store, connection, failure, panel_now(request))
    return DiscoveryResult(ok=False, parts=[], error=_card_error(failure, connector.spec))
