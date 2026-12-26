# SPDX-License-Identifier: AGPL-3.0-only

"""The demo's ad platforms: in-process fake APIs behind the demo ad connections (P22.06, critical path).

On a demo install an agent may propose an ad change, the human approves it on MIA's page with
re-authentication, and the change is applied and read back, while no real API is ever called. For each demo
ad connection (``conn-<network>`` of ``mia.demo.identity``, only while it is in ``demo.connections``) this
module builds the connector's own fake transport (``mia.connectors.<network>.fake``) seeded from the demo
identity: its ad accounts and app campaigns with their IDs, names, status and a seeded daily budget. The read
credential is the fake's own placeholder token for the campaign's account; the connector itself is the
shipped one, so the write engine's guardrails, staleness check and read-back run unchanged.

- ``DemoSandbox.handles`` is the one selection rule: only a connection ``mia demo`` created (P21.04 marker)
  whose source is a demo ad network. Every other connection keeps the vault credential and the network path,
  and a demo connection never gets one (``mia.app`` wires it; nothing in ``mia.actions`` imports this).
- ``DemoSandbox.read_credential`` / ``transport`` give a connector for a demo connection and an entity: the
  credential of the account that holds the campaign (Google Ads and Meta each have two demo accounts).
- The state after each write (campaign status and budget fields) is kept in the setting
  ``demo.sandbox_state``, so a restart keeps a paused campaign paused.
- ``write_credentials`` is what the demo load seals as each demo ad connection's write record (D-13) when the
  process holds the master key; ``mia demo`` from a shell without the key leaves writes not enabled.
- ``DEMO_CREDENTIAL_REFUSAL`` (``mia.state.demo``) is the answer to any credential entry for a demo
  connection, panel and MCP alike.
"""

import copy
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Final

import anyio.to_thread
from sqlalchemy import Engine

from mia.connectors.apple_ads import fake as apple_fake
from mia.connectors.google_ads import fake as google_fake
from mia.connectors.google_ads.gaql import CAMPAIGNS as GOOGLE_CAMPAIGNS
from mia.connectors.meta_ads import fake as meta_fake
from mia.connectors.tiktok_ads import fake as tiktok_fake
from mia.demo.identity import (
    AD_NETWORKS,
    DEFAULT_SEED,
    DemoAdAccount,
    DemoCampaign,
    DemoIdentity,
    build_identity,
)
from mia.state.demo import DEMO_CREDENTIAL_REFUSAL, demo_connections
from mia.state.settings import get_setting, set_setting
from mia.state.setup import demo_seed

__all__ = [
    "DEMO_CREDENTIAL_REFUSAL",
    "SANDBOX_STATE_KEY",
    "DemoSandbox",
    "SandboxPlatform",
    "build_platform",
]

SANDBOX_STATE_KEY: Final = "demo.sandbox_state"
DAILY_BUDGET: Final = Decimal("50")
"""The seeded daily budget of every demo app campaign, in the account's currency."""
MUTABLE: Final[Mapping[str, tuple[str, ...]]] = {
    "apple_ads": ("status", "servingStatus", "displayStatus", "dailyBudget"),
    "google_ads": ("campaign.status", "campaign_budget.amount_micros"),
    "meta_ads": ("status", "effective_status", "configured_status", "daily_budget"),
    "tiktok_ads": ("operation_status", "secondary_status", "budget"),
}
"""The campaign fields a write may change on each fake: what ``demo.sandbox_state`` keeps."""


@dataclass
class SandboxPlatform:
    """One demo ad connection's fake platform: the fake API, a credential per account and the campaigns."""

    connection_id: str
    source: str
    api: Any
    credentials: dict[str, dict[str, str]]
    """Account ID → the read (and write) credential the fake accepts for it."""
    account_of: dict[str, str]
    """Campaign ID → its account ID."""
    campaigns: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Campaign ID → the fake's own campaign record (changed in place by a write)."""

    def credential(self, entity: str | None = None) -> dict[str, str]:
        """The credential of the account holding ``entity`` (``campaign/<id>``), else the first account's."""
        campaign = entity.split("/", 1)[1] if entity and entity.startswith("campaign/") else None
        account = self.account_of.get(campaign or "") or next(iter(self.credentials))
        return dict(self.credentials[account])

    def state(self) -> dict[str, dict[str, Any]]:
        """Campaign ID → the fields a write may change (what a restart restores)."""
        keys = MUTABLE[self.source]
        return {
            cid: {k: copy.deepcopy(c[k]) for k in keys if k in c} for cid, c in sorted(self.campaigns.items())
        }

    def restore(self, saved: Mapping[str, Any]) -> None:
        keys = set(MUTABLE[self.source])
        for cid, fields in saved.items():
            campaign = self.campaigns.get(cid)
            if campaign is None or not isinstance(fields, Mapping):
                continue
            campaign.update({k: copy.deepcopy(v) for k, v in fields.items() if k in keys})


def _accounts(identity: DemoIdentity, source: str) -> list[tuple[DemoAdAccount, list[DemoCampaign]]]:
    out = []
    for account in identity.ad_accounts:
        if account.source != source:
            continue
        campaigns = [
            c
            for c in identity.campaigns
            if (c.source, c.account_id) == (source, account.account_id) and c.promoted_key is not None
        ]
        out.append((account, campaigns))
    return out


def _tiktok(identity: DemoIdentity, connection_id: str) -> SandboxPlatform:
    template = tiktok_fake.docs_sample().campaigns[1]  # an app-install campaign with a daily CBO budget
    advertisers, credentials, account_of, campaigns = [], {}, {}, {}
    for account, items in _accounts(identity, "tiktok_ads"):
        rows = []
        for c in items:
            row = {
                **copy.deepcopy(template),
                "campaign_id": c.campaign_id,
                "campaign_name": c.name,
                "advertiser_id": account.account_id,
                "app_id": c.promoted_key,
                "budget": float(DAILY_BUDGET),
            }
            rows.append(row)
            campaigns[c.campaign_id] = row
            account_of[c.campaign_id] = account.account_id
        advertisers.append(
            tiktok_fake.FakeAdvertiser(
                advertiser_id=account.account_id,
                name=account.name,
                currency=account.currency,
                timezone=account.timezone,
                display_timezone=account.timezone,
                campaigns=rows,
            )
        )
        credentials[account.account_id] = tiktok_fake.docs_credential(advertiser_id=account.account_id)
    api = tiktok_fake.FakeTikTokApi(advertisers=advertisers)
    return SandboxPlatform(connection_id, "tiktok_ads", api, credentials, account_of, campaigns)


def _meta(identity: DemoIdentity, connection_id: str) -> SandboxPlatform:
    template = meta_fake.docs_sample().campaigns[1]  # an app campaign without Advantage+ (API-writable)
    accounts, credentials, account_of, campaigns = [], {}, {}, {}
    for account, items in _accounts(identity, "meta_ads"):
        digits = account.account_id.removeprefix("act_")
        rows = []
        for c in items:
            row = {
                **copy.deepcopy(template),
                "id": c.campaign_id,
                "name": c.name,
                "account_id": digits,
                "daily_budget": str(int(DAILY_BUDGET * 100)),
                "promoted_object": {"object_store_url": c.promoted_key},
            }
            rows.append(row)
            campaigns[c.campaign_id] = row
            account_of[c.campaign_id] = digits
        accounts.append(
            meta_fake.FakeAccount(
                account_id=digits,
                name=account.name,
                currency=account.currency,
                time_zone=account.timezone,
                campaigns=rows,
            )
        )
        credentials[digits] = {**meta_fake.docs_credential(), "ad_account_id": f"act_{digits}"}
    api = meta_fake.FakeMetaApi(accounts=accounts, permissions=("ads_read", "ads_management"))
    return SandboxPlatform(connection_id, "meta_ads", api, credentials, account_of, campaigns)


def _apple(identity: DemoIdentity, connection_id: str) -> SandboxPlatform:
    template = apple_fake.docs_sample().campaigns[0]
    accounts, credentials, account_of, campaigns = [], {}, {}, {}
    for account, items in _accounts(identity, "apple_ads"):
        rows = []
        for c in items:
            row = {
                **copy.deepcopy(template),
                "id": int(c.campaign_id),
                "adAccountId": int(account.account_id),
                "name": c.name,
                "promotedObjectId": int(str(c.promoted_key)),
                "dailyBudget": {"value": {"amount": str(DAILY_BUDGET), "currency": account.currency}},
            }
            rows.append(row)
            campaigns[c.campaign_id] = row
            account_of[c.campaign_id] = account.account_id
        accounts.append(
            apple_fake.FakeAccount(
                account_id=account.account_id,
                name=account.name,
                currency=account.currency,
                time_zone=account.timezone,
                roles=["API Campaign Manager"],
                campaigns=rows,
            )
        )
        credentials[account.account_id] = apple_fake.docs_credential(ad_account_id=account.account_id)
    api = apple_fake.FakeAppleAdsApi(accounts=accounts)
    return SandboxPlatform(connection_id, "apple_ads", api, credentials, account_of, campaigns)


def _google(identity: DemoIdentity, connection_id: str) -> SandboxPlatform:
    template = google_fake.docs_sample().rows[GOOGLE_CAMPAIGNS.name][0]
    accounts, credentials, account_of, campaigns = [], {}, {}, {}
    for account, items in _accounts(identity, "google_ads"):
        rows = []
        for n, c in enumerate(items):
            ios = str(c.promoted_key).isdigit()
            row = {
                **copy.deepcopy(template),
                "campaign.id": c.campaign_id,
                "campaign.name": c.name,
                "campaign.app_campaign_setting.app_id": c.promoted_key,
                "campaign.app_campaign_setting.app_store": "APPLE_APP_STORE" if ios else "GOOGLE_APP_STORE",
                "campaign.selective_optimization.conversion_actions": [],
                "campaign_budget.amount_micros": str(int(DAILY_BUDGET * 1_000_000)),
                "campaign.campaign_budget": f"customers/{account.account_id}/campaignBudgets/{9001 + n}",
            }
            rows.append(row)
            campaigns[c.campaign_id] = row
            account_of[c.campaign_id] = account.account_id
        accounts.append(
            google_fake.FakeAccount(
                customer_id=account.account_id,
                name=account.name,
                currency=account.currency,
                time_zone=account.timezone,
                rows={GOOGLE_CAMPAIGNS.name: rows, google_fake.CAMPAIGN_CRITERIA: []},
            )
        )
        credentials[account.account_id] = google_fake.docs_credential(customer=account.account_id)
    api = google_fake.FakeGoogleAdsApi(accounts=accounts)
    return SandboxPlatform(connection_id, "google_ads", api, credentials, account_of, campaigns)


_BUILDERS: Final[Mapping[str, Callable[[DemoIdentity, str], SandboxPlatform]]] = {
    "apple_ads": _apple,
    "google_ads": _google,
    "meta_ads": _meta,
    "tiktok_ads": _tiktok,
}


def build_platform(identity: DemoIdentity, connection_id: str) -> SandboxPlatform | None:
    """The fake platform of one demo ad connection of ``identity``, or ``None`` for any other connection."""
    for c in identity.connections:
        if c.connection_id == connection_id and c.source in _BUILDERS:
            return _BUILDERS[c.source](identity, connection_id)
    return None


class _SavingTransport:
    """The fake API as a transport; after every request that is not a read, the campaigns' status and
    budget fields are saved in ``demo.sandbox_state`` (also when the fake then loses the response)."""

    def __init__(self, sandbox: "DemoSandbox", platform: SandboxPlatform) -> None:
        self._sandbox = sandbox
        self._platform = platform

    async def __call__(self, request: Any) -> Any:
        response = await self._platform.api(request)
        if str(getattr(request, "method", "GET")).upper() != "GET" and not _is_token_call(request):
            await anyio.to_thread.run_sync(self._sandbox.save, self._platform)
        return response


def _is_token_call(request: Any) -> bool:
    url = str(getattr(request, "url", ""))
    return "oauth" in url or "/token" in url


class DemoSandbox:
    """The demo ad connections' fake platforms of one app (built on first use, restored from settings)."""

    def __init__(self, engine: Callable[[], Engine | None], *, seed: int = DEFAULT_SEED) -> None:
        self._engine = engine
        self._seed = seed
        self._identities: dict[int, DemoIdentity] = {}
        self._platforms: dict[str, SandboxPlatform] = {}
        self._lock = threading.Lock()

    def identity(self) -> DemoIdentity:
        """The identity of the stored demo seed (``mia demo --seed``, P22 review r1); ``seed`` before any."""
        engine = self._engine()
        stored = demo_seed(engine) if engine is not None else None
        seed = self._seed if stored is None else stored
        found = self._identities.get(seed)
        if found is None:
            found = self._identities[seed] = build_identity(seed)
        return found

    def ad_connections(self) -> dict[str, str]:
        """Connection ID → source of the demo identity's ad connections."""
        return {c.connection_id: c.source for c in self.identity().connections if c.source in AD_NETWORKS}

    def handles(self, connection_id: str) -> bool:
        """``connection_id`` is a demo ad connection ``mia demo`` created itself on this install."""
        engine = self._engine()
        if engine is None or connection_id not in self.ad_connections():
            return False
        return connection_id in demo_connections(engine)

    def platform(self, connection_id: str) -> SandboxPlatform:
        """The connection's fake platform; ``LookupError`` for a connection the sandbox does not serve."""
        if not self.handles(connection_id):
            raise LookupError(connection_id)
        with self._lock:
            found = self._platforms.get(connection_id)
            if found is None:
                built = build_platform(self.identity(), connection_id)
                if built is None:  # pragma: no cover - handles() admits only the identity's ad connections
                    raise LookupError(connection_id)
                engine = self._engine()
                saved = get_setting(engine, SANDBOX_STATE_KEY) if engine is not None else None
                if isinstance(saved, Mapping) and isinstance(saved.get(connection_id), Mapping):
                    built.restore(saved[connection_id])
                self._platforms[connection_id] = found = built
            return found

    def read_credential(self, connection_id: str, entity: str | None = None) -> dict[str, str]:
        return self.platform(connection_id).credential(entity)

    def transport(self, connection_id: str) -> _SavingTransport:
        return _SavingTransport(self, self.platform(connection_id))

    def save(self, platform: SandboxPlatform) -> None:
        engine = self._engine()
        if engine is None:
            return
        with self._lock:
            saved = get_setting(engine, SANDBOX_STATE_KEY)
            state = dict(saved) if isinstance(saved, Mapping) else {}
            state[platform.connection_id] = platform.state()
            set_setting(engine, SANDBOX_STATE_KEY, state)

    def write_credentials(self) -> dict[str, dict[str, str]]:
        """Connection ID → the sandbox write credential of each demo ad connection on this install (D-13: the
        demo load seals each as the connection's write record)."""
        return {cid: self.read_credential(cid) for cid in sorted(self.ad_connections()) if self.handles(cid)}
