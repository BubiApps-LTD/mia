# SPDX-License-Identifier: AGPL-3.0-only

"""The pending user-OAuth sign-in, shared by the panel and the agent's credential page (P17.08, R-MCP).

An ``oauth2_user`` source (Google Ads, AdMob, TikTok Ads) gets its refresh token from a browser sign-in with
the user's own OAuth client. Both ways to start one go through ``start``: the panel's "Sign in with ..."
(``POST /api/connections/{id}/oauth/start``) and the single-use page an agent's
``connection_credential_link`` opens (``POST /api/connect/{link}/oauth/start``). The provider's redirect
comes back to the panel's ``/oauth/callback``, whose ``POST /api/oauth/complete`` calls ``take``.

The pending sign-in survives a restart: it is an ``oauth`` row of ``human_links`` (``state.sqlite``) whose
random 256-bit clear ID is the one-time ``state`` (only its hash is stored, U-08), and the PKCE verifier, the
redirect URI and the purpose are sealed in the vault under the row's own record (``human_link.<hash>``,
S-01). ``take`` uses the row once and deletes the sealed record; ``start`` sweeps expired sign-ins (and their
sealed records) first. A sign-in started from an agent's link keeps that link's hash as its principal
(``sign_in:<hash>``), never the clear ID, so the agent link's outcome can be recorded when the sign-in ends;
the agent never sees the state, the code or the token.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import Engine

from mia.connectors.base.card import UserOAuthConnector
from mia.connectors.base.pkce import pkce_pair
from mia.state.human_links import HumanLink, HumanLinkStore, sealed_record_id
from mia.vault import REDACTOR, Secret, Vault

__all__ = ["OAUTH_PURPOSE", "SIGN_IN_PREFIX", "PendingSignIn", "start", "take"]

OAUTH_PURPOSE: Final = "oauth"
SIGN_IN_PREFIX: Final = "sign_in:"
_PANEL: Final = f"{SIGN_IN_PREFIX}panel"

Purpose = Literal["read", "write"]


@dataclass(frozen=True)
class PendingSignIn:
    connection_id: str
    verifier: str
    redirect_uri: str
    purpose: Purpose
    agent_link: str | None
    """The hash of the agent's ``oauth`` link the sign-in was started from; ``None`` for the panel."""


def start(
    engine: Engine,
    vault: Vault,
    connector: UserOAuthConnector,
    connection_id: str,
    credential: dict[str, str],
    redirect_uri: str,
    *,
    now: datetime,
    purpose: Purpose = "read",
    agent_link: HumanLink | None = None,
) -> str:
    """Record a pending sign-in for ``connection_id`` and answer the provider's consent URL.

    Raises the connector's ``ConnectorError`` when the credential cannot start one (no client ID)."""
    links = HumanLinkStore(engine)
    links.sweep(now=now, principal_prefix=SIGN_IN_PREFIX)
    verifier, challenge = pkce_pair()
    principal = _PANEL if agent_link is None else f"{SIGN_IN_PREFIX}{agent_link.link_hash}"
    created = links.create(
        OAUTH_PURPOSE,
        principal=principal,
        subject=connection_id,
        project_id=None if agent_link is None else agent_link.project_id,
        now=now,
    )
    REDACTOR.register(created.link_id)
    REDACTOR.register(verifier)
    url = connector.authorization_url(credential, redirect_uri, created.link_id, challenge)
    sealed = {"verifier": verifier, "redirect_uri": redirect_uri, "purpose": purpose}
    vault.put(sealed_record_id(created.link_hash), Secret(json.dumps(sealed, sort_keys=True)))
    return url


def take(engine: Engine, vault: Vault, state: str, *, now: datetime) -> PendingSignIn | None:
    """Use the pending sign-in of ``state`` once and delete its sealed record; ``None`` when it is unknown,
    used, expired or not a sign-in (an agent's own link ID is never a state)."""
    links = HumanLinkStore(engine)
    live = links.live(state, purpose=OAUTH_PURPOSE, now=now)
    if live is None or not live.principal.startswith(SIGN_IN_PREFIX) or live.subject is None:
        return None
    link = links.consume(state, purpose=OAUTH_PURPOSE, now=now)
    if link is None:
        return None
    record = sealed_record_id(link.link_hash)
    if not vault.exists(record):
        return None
    sealed = json.loads(vault.get(record).reveal())
    vault.delete(record)
    verifier = str(sealed["verifier"])
    REDACTOR.register(verifier)
    owner = link.principal.removeprefix(SIGN_IN_PREFIX)
    return PendingSignIn(
        connection_id=str(link.subject),
        verifier=verifier,
        redirect_uri=str(sealed["redirect_uri"]),
        purpose="write" if sealed.get("purpose") == "write" else "read",
        agent_link=None if link.principal == _PANEL else owner,
    )
