# SPDX-License-Identifier: AGPL-3.0-only

"""The source cards, shared by the panel's ``GET /api/sources`` and MCP's ``sources_catalog`` (P17.02).

``cards`` builds one card per shipped connector in the wizard's category order (revenue, store, ads,
analytics, ad revenue, MMP): its connection level, auth type, constraint notice, the step-by-step guide to the
official console with its links, the credential form's field names and flags (never a value, U-08), whether
MIA pulls it on a schedule, and the source's existing connections the caller may see. ``reference`` sources
(ECB FX) and sources without a credential get no card.

Which connections a card lists is the caller's rule (``visible``): the panel shows every account-level
connection and the project-level ones of the asked project; ``mia.mcp.source_tools`` narrows that to the
token's projects (U-09). A connection carries only whether a credential is saved, never the credential.

``create_connection`` is the logic of ``POST /api/sources/{source}/connections`` (P17.04): the panel passes
the sealed key, MCP's ``connection_create`` none (the human seals it on MIA's single-use page, ADR-0043).
``create_github_connection`` makes a GitHub connection without its token for the same page.
"""

import secrets
from collections.abc import Callable, Mapping
from datetime import UTC
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine

from mia.connectors.base.card import NOT_SYNCING, CardConnector, syncs_on_schedule
from mia.connectors.base.spec import AuthType, Category, ConnectionLevel, ConnectorSpec
from mia.manage.credentials import CredentialField, credential_fields
from mia.scheduler.manual import needs_sign_in
from mia.state.connections import credential_record_id
from mia.state.projects import Connection, ProjectModelError, ProjectStore
from mia.vault import SealedRecord, Vault

__all__ = [
    "CARD_CATEGORIES",
    "GITHUB_SOURCE",
    "CardConnection",
    "GuideLinkInfo",
    "GuideStepInfo",
    "SourceCard",
    "SourceRefusedError",
    "card_source",
    "cards",
    "check_owner",
    "create_connection",
    "create_github_connection",
    "is_card",
    "new_connection_id",
    "panel_visible",
]

CARD_CATEGORIES: tuple[Category, ...] = (
    Category.REVENUE,
    Category.STORE,
    Category.ADS,
    Category.ANALYTICS,
    Category.AD_REVENUE,
    Category.MMP,
)
"""The order of wizard step 6; ``reference`` sources (ECB FX) need no card."""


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


def is_card(spec: ConnectorSpec) -> bool:
    """A source with a card: a card category and a credential to enter."""
    return spec.category in CARD_CATEGORIES and spec.auth.type is not AuthType.NONE


def panel_visible(project_id: str | None) -> Callable[[Connection], bool]:
    """The panel's rule: every account-level connection, and project-level ones of ``project_id`` (or all)."""
    return lambda c: c.level == "account" or project_id is None or c.owner_project_id == project_id


def cards(
    engine: Engine,
    vault: Vault,
    connectors: Mapping[str, CardConnector],
    visible: Callable[[Connection], bool],
) -> list[SourceCard]:
    """One card per shipped card source in category order, listing the ``visible`` connections."""
    snapshot = ProjectStore(engine).snapshot()
    shipped = [c for c in connectors.values() if is_card(c.spec)]
    shipped.sort(
        key=lambda c: (CARD_CATEGORIES.index(c.spec.category), c.spec.display_name.lower(), c.spec.id)
    )
    found = []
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
            if c.source == spec.id and visible(c)
        ]
        found.append(
            SourceCard(
                source=spec.id,
                display_name=spec.display_name,
                category=spec.category.value,  # type: ignore[arg-type]  # filtered by is_card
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
    return found


# --- creating a connection (P17.04) ----------------------------------------------------------------------

GITHUB_SOURCE: Final = "github"
"""GitHub (P8.01) has no source card: an account-level fine-grained PAT connection with its own form."""


class SourceRefusedError(Exception):
    """A connection the panel refuses to create; ``kind`` maps to its HTTP status (MCP: a tool error)."""

    def __init__(self, kind: Literal["not_found", "conflict", "invalid"], message: str) -> None:
        super().__init__(message)
        self.kind = kind


def card_source(connectors: Mapping[str, CardConnector], source: str) -> CardConnector:
    """The card connector of ``source`` that may be connected now (P14.08), or ``SourceRefusedError``."""
    connector = connectors.get(source)
    if connector is None:
        raise SourceRefusedError("not_found", f"no connector for {source} in this build")
    if not is_card(connector.spec):
        raise SourceRefusedError("not_found", f"{source} has no source card")
    if not syncs_on_schedule(connector):
        raise SourceRefusedError(
            "conflict",
            f"{NOT_SYNCING}: MIA can't pull {connector.spec.display_name} data on a schedule yet, so it "
            "cannot be connected",
        )
    return connector


def check_owner(store: ProjectStore, spec: ConnectorSpec, project_id: str | None) -> None:
    """A project-level source names an existing owner project; an account-level one names none."""
    if spec.connection_level is ConnectionLevel.PROJECT:
        if project_id is None:
            raise SourceRefusedError("invalid", f"{spec.display_name} is connected per project")
        if store.snapshot().project(project_id) is None:
            raise SourceRefusedError("not_found", f"project {project_id} does not exist")
    elif project_id is not None:
        raise SourceRefusedError(
            "invalid",
            f"{spec.display_name} is connected once for every project; mark this project's part after"
            " discovery",
        )


def new_connection_id(source: str) -> str:
    return f"{source.replace('_', '-')}-{secrets.token_hex(4)}"


def create_connection(
    store: ProjectStore,
    connector: CardConnector,
    *,
    display_name: str,
    project_id: str | None,
    credential: Callable[[str], SealedRecord] | None = None,
) -> str:
    """A new ``untested`` connection of a card source (``POST /api/sources/{source}/connections``).

    ``credential(connection_id)`` seals the panel's typed key so the row and its key commit together (review
    r2); MCP's ``connection_create`` passes none: the human seals it on MIA's single-use page (ADR-0043)."""
    spec = connector.spec
    check_owner(store, spec, project_id)
    connection_id = new_connection_id(spec.id)
    try:
        store.add_connection(
            connection_id,
            source=spec.id,
            level=spec.connection_level.value,
            display_name=display_name,
            owner_project_id=project_id,
            status="untested",
            credential=credential(connection_id) if credential is not None else None,
        )
    except ProjectModelError as exc:
        raise SourceRefusedError("invalid", str(exc)) from None
    return connection_id


def create_github_connection(store: ProjectStore, *, display_name: str) -> str:
    """A new account-level GitHub connection without its token (``untested``): the human pastes the PAT on
    MIA's single-use page, which tests it the way ``POST /api/github/connections`` does (P17.04)."""
    connection_id = new_connection_id(GITHUB_SOURCE)
    try:
        store.add_connection(
            connection_id,
            source=GITHUB_SOURCE,
            level="account",
            display_name=display_name,
            status="untested",
        )
    except ProjectModelError as exc:
        raise SourceRefusedError("invalid", str(exc)) from None
    return connection_id
