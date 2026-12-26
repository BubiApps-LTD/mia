# SPDX-License-Identifier: AGPL-3.0-only

"""Deterministic demo identity seed (P0.14), the input of the demo generator (P1.13).

The seed fixes *who* exists in the synthetic world: 3 projects with an iOS and an Android app each,
4 ad networks with their connections, ad accounts and campaigns. It holds no facts (spend, installs,
revenue); the generator writes those, and the known truths, on top of this seed.

Rules the seed keeps so later phases can rely on them:

- Same seed in, byte-identical JSON out (``build_identity(seed).to_json()``).
- Campaigns point at apps only through the key the source itself reports (``promoted_key``): the
  Apple Ads ``promotedObjectId`` (Adam ID), the Google Ads ``app_id`` (store ID), the Meta store URL
  and the TikTok ``app_id`` (V-07). ``project_id`` never appears on a source-side object.
- At least one account-level connection spans several projects, ad accounts use mixed currencies
  and time zones, and some campaigns cannot be assigned to any app (the "Unassigned" list).
- Synthetic names only; no real account, app or customer identifier.
"""

import dataclasses
import json
import random
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal
from zoneinfo import ZoneInfo

DEFAULT_SEED = 20260101
AD_NETWORKS: tuple[str, ...] = ("apple_ads", "google_ads", "meta_ads", "tiktok_ads")
DEMO_ACCOUNT_OWNER = "Demo Studio"
SOURCE_LABELS: dict[str, str] = {
    "apple_ads": "Apple Ads",
    "google_ads": "Google Ads",
    "meta_ads": "Meta Ads",
    "tiktok_ads": "TikTok Ads",
    "app_store_connect": "App Store Connect",
    "google_play": "Google Play",
    "revenuecat": "RevenueCat",
    "ga4": "GA4",
}
"""The product name the panel shows for each demo source (P13.32): connection names never show raw keys."""


def demo_account_name(source: str) -> str:
    """The display name of the demo studio's account-level connection to ``source``."""
    return f"{DEMO_ACCOUNT_OWNER} · {SOURCE_LABELS[source]}"


def demo_project_connection_name(source: str, project_name: str) -> str:
    """The display name of a project-level demo connection, e.g. "RevenueCat · Cedar Ritual"."""
    return f"{SOURCE_LABELS[source]} · {project_name}"


Platform = Literal["ios", "android"]
Level = Literal["account", "project"]

_CURRENCY = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True, slots=True)
class DemoProject:
    project_id: str
    name: str
    aliases: tuple[str, ...]
    reporting_currency_hint: str


@dataclass(frozen=True, slots=True)
class DemoApp:
    app_id: str
    project_id: str
    name: str
    platform: Platform
    bundle_id: str | None
    play_package: str | None
    apple_adam_id: str | None
    tiktok_app_id: str
    reporting_tz: str


@dataclass(frozen=True, slots=True)
class DemoConnection:
    connection_id: str
    source: str
    level: Level
    display_name: str
    owner_project_id: str | None


@dataclass(frozen=True, slots=True)
class DemoAdAccount:
    source: str
    account_id: str
    connection_id: str
    name: str
    currency: str
    timezone: str


@dataclass(frozen=True, slots=True)
class DemoCampaign:
    source: str
    campaign_id: str
    account_id: str
    name: str
    promoted_key: str | None
    """The source-reported app key, or None when the source reports no app (web traffic etc.)."""


@dataclass(frozen=True, slots=True)
class DemoBinding:
    project_id: str
    connection_id: str
    source: str
    selector_type: str
    selector_value: str


def source_key(app: DemoApp, source: str) -> str | None:
    """The key ``source`` reports for ``app`` on a promoting campaign; None if it cannot promote it."""
    if source == "apple_ads":
        return app.apple_adam_id if app.platform == "ios" else None
    if source == "google_ads":
        return app.apple_adam_id if app.platform == "ios" else app.play_package
    if source == "meta_ads":
        if app.platform == "ios":
            return f"https://apps.apple.com/app/id{app.apple_adam_id}"
        return f"https://play.google.com/store/apps/details?id={app.play_package}"
    if source == "tiktok_ads":
        return app.tiktok_app_id
    raise ValueError(f"unknown ad network: {source}")


@dataclass(frozen=True, slots=True)
class DemoIdentity:
    seed: int
    projects: tuple[DemoProject, ...]
    apps: tuple[DemoApp, ...]
    connections: tuple[DemoConnection, ...]
    ad_accounts: tuple[DemoAdAccount, ...]
    campaigns: tuple[DemoCampaign, ...]
    bindings: tuple[DemoBinding, ...]

    def apps_by_source_key(self) -> dict[tuple[str, str], DemoApp]:
        out: dict[tuple[str, str], DemoApp] = {}
        for app in self.apps:
            for source in AD_NETWORKS:
                key = source_key(app, source)
                if key is not None:
                    out[(source, key)] = app
        return out

    def to_json(self) -> str:
        return json.dumps(dataclasses.asdict(self), indent=2, sort_keys=True, ensure_ascii=True) + "\n"

    def validate(self) -> None:
        """Raise ValueError when references dangle, IDs repeat or a source rule is broken."""
        _unique("project_id", (p.project_id for p in self.projects))
        _unique("app_id", (a.app_id for a in self.apps))
        _unique("connection_id", (c.connection_id for c in self.connections))
        _unique("ad account", ((a.source, a.account_id) for a in self.ad_accounts))
        _unique("campaign", ((c.source, c.campaign_id) for c in self.campaigns))
        project_ids = {p.project_id for p in self.projects}
        connections = {c.connection_id: c for c in self.connections}
        accounts = {(a.source, a.account_id): a for a in self.ad_accounts}
        apps_by_key = self.apps_by_source_key()
        for project in self.projects:
            _check_currency(project.reporting_currency_hint)
        for app in self.apps:
            if app.project_id not in project_ids:
                raise ValueError(f"app {app.app_id}: unknown project {app.project_id}")
            ZoneInfo(app.reporting_tz)
        for connection in self.connections:
            if connection.source not in AD_NETWORKS:
                raise ValueError(f"connection {connection.connection_id}: unknown source")
            if (connection.level == "project") != (connection.owner_project_id is not None):
                raise ValueError(f"connection {connection.connection_id}: owner does not match level")
        for account in self.ad_accounts:
            conn = connections.get(account.connection_id)
            if conn is None or conn.source != account.source:
                raise ValueError(f"ad account {account.account_id}: unknown connection")
            _check_currency(account.currency)
            ZoneInfo(account.timezone)
        for campaign in self.campaigns:
            if (campaign.source, campaign.account_id) not in accounts:
                raise ValueError(f"campaign {campaign.campaign_id}: unknown ad account {campaign.account_id}")
            if (
                campaign.promoted_key is not None
                and (campaign.source, campaign.promoted_key) not in apps_by_key
            ):
                raise ValueError(f"campaign {campaign.campaign_id}: promoted key matches no app")
        for binding in self.bindings:
            if binding.project_id not in project_ids or binding.connection_id not in connections:
                raise ValueError(f"binding {binding}: unknown project or connection")


def _unique(label: str, values: Iterable[object]) -> None:
    seen: set[object] = set()
    for value in values:
        if value in seen:
            raise ValueError(f"duplicate {label}: {value}")
        seen.add(value)


def _check_currency(code: str) -> None:
    if not _CURRENCY.match(code):
        raise ValueError(f"bad currency code: {code}")


# (slug, display name, product-identifier prefix, reporting currency hint, reporting tz). The names are
# coined and cleared against the stores and the web (P22.01,
# docs/research/public-readiness-2026-12/demo-names.md); every other spelling derives from this table.
_PROJECTS = (
    ("mossy-riddle", "Mossy Riddle", "mossy_premium", "USD", "America/Los_Angeles"),
    ("cedar-ritual", "Cedar Ritual", "cedar_premium", "EUR", "Europe/Berlin"),
    ("saffron-ladder", "Saffron Ladder", "saffron_premium", "TRY", "Europe/Istanbul"),
)

_NAME_WORD = re.compile(r"^[A-Za-z]{1,12}$")
_PRODUCT_PREFIX = re.compile(r"^[a-z0-9_]+$")
_FORBIDDEN_NAME_WORDS = frozenset({"agency", "bureau", "department", "official", "seal"})
"""Words ADR-0057 forbids anywhere in the brand, panel, site and media."""


def project_slug(name: str) -> str:
    """The slug a demo project name derives: lower case, words joined by ``-``."""
    return "-".join(name.lower().split())


def check_project_rows(rows: Iterable[tuple[str, str, str, str, str]]) -> None:
    """Refuse a demo project row whose name breaks the P22.01 naming rules; the error names the rule.

    A name is two English words of ASCII letters, each at most 12 letters, holding neither ``MIA`` nor
    a word ADR-0057 forbids; the slug is the name's own slug, unique across the rows; the product
    prefix is lower-case ASCII.
    """
    seen: set[str] = set()
    for slug, name, prefix, _currency, _tz in rows:
        words = name.split(" ")
        if not name:
            raise ValueError("demo project name: empty")
        if len(words) != 2:
            raise ValueError(f"demo project name {name!r}: two words required")
        for word in words:
            if not word.isascii() or not word.isalpha():
                raise ValueError(f"demo project name {name!r}: ASCII letters only")
            if not _NAME_WORD.match(word):
                raise ValueError(f"demo project name {name!r}: a word is longer than 12 letters")
            if word.lower() in _FORBIDDEN_NAME_WORDS:
                raise ValueError(f"demo project name {name!r}: forbidden word (ADR-0057)")
        if "mia" in name.lower():
            raise ValueError(f"demo project name {name!r}: must not hold MIA")
        if slug != project_slug(name):
            raise ValueError(f"demo project {name!r}: slug must be {project_slug(name)!r}")
        if slug in seen:
            raise ValueError(f"demo project {name!r}: duplicate slug {slug!r}")
        seen.add(slug)
        if not _PRODUCT_PREFIX.match(prefix):
            raise ValueError(f"demo project {name!r}: product prefix must match [a-z0-9_]+")


check_project_rows(_PROJECTS)

PROJECT_NAMES: tuple[str, ...] = tuple(row[1] for row in _PROJECTS)
"""The display names of the fixed demo projects, in seed order."""
ADS_PROJECT_ID = f"prj-{_PROJECTS[0][0]}"
"""The casual puzzle game: the demo's ad-campaign project and the one with seeded memory."""
REFUND_PROJECT_ID = f"prj-{_PROJECTS[1][0]}"
"""The habit tracker: the refund story."""
STORY_PROJECT_ID = f"prj-{_PROJECTS[2][0]}"
"""The recipe app with a subscription paywall: the main demo story."""


def reverse_domain(slug: str) -> str:
    """The bundle ID and Play package of a demo project: ``com.demostudio.<slug without dashes>``."""
    return "com.demostudio." + slug.replace("-", "")


def repository_name(slug: str) -> str:
    """The demo repository of a project: ``demo-studio/<slug>``."""
    return f"demo-studio/{slug}"


def product_prefix(project_id: str) -> str:
    """The product-identifier prefix of a fixed demo project, e.g. ``saffron_premium``."""
    for slug, _name, prefix, _currency, _tz in _PROJECTS:
        if f"prj-{slug}" == project_id:
            return prefix
    raise ValueError(f"not a fixed demo project: {project_id}")


# (source, account key, currency, timezone, project indexes it promotes)
_ACCOUNTS = (
    ("apple_ads", "org", "USD", "America/Los_Angeles", (0, 1, 2)),
    ("google_ads", "us", "USD", "America/New_York", (0, 1)),
    ("google_ads", "eu", "EUR", "Europe/Berlin", (2,)),
    ("meta_ads", "main", "USD", "America/Los_Angeles", (0, 2)),
    ("meta_ads", "tr", "TRY", "Europe/Istanbul", (1,)),
    ("tiktok_ads", "sea", "USD", "Asia/Singapore", (0, 1)),
)

_ID_DIGITS = {"apple_ads": 8, "google_ads": 10, "meta_ads": 15, "tiktok_ads": 19}
_CAMPAIGN_DIGITS = {"apple_ads": 10, "google_ads": 11, "meta_ads": 17, "tiktok_ads": 19}


class _Ids:
    def __init__(self, seed: int) -> None:
        self._rng = random.Random(seed)  # noqa: S311 - synthetic IDs, not security
        self._seen: set[str] = set()

    def digits(self, n: int) -> str:
        while True:
            value = str(self._rng.randint(10 ** (n - 1), 10**n - 1))
            if value not in self._seen:
                self._seen.add(value)
                return value


DEFAULT_PROJECTS = len(_PROJECTS)


def _project_rows(count: int) -> list[tuple[str, str, str, str]]:
    """The fixed demo projects, then (for a scaled world such as ``perf:bench``) synthetic ``Bench App NN``
    projects that cycle through the fixed currencies and time zones."""
    if count < 1:
        raise ValueError("projects must be at least 1")
    rows = [(slug, name, currency, tz) for slug, name, _prefix, currency, tz in _PROJECTS[:count]]
    for n in range(len(rows), count):
        _, _, _, currency, tz = _PROJECTS[n % len(_PROJECTS)]
        rows.append((f"bench-app-{n + 1:02d}", f"Bench App {n + 1:02d}", currency, tz))
    return rows


def build_identity(seed: int = DEFAULT_SEED, *, projects_count: int = DEFAULT_PROJECTS) -> DemoIdentity:
    """The demo identity; ``projects_count`` (two apps each) scales the world, the default is the demo set.

    A scaled project ``n`` is promoted by the same ad accounts as fixed project ``n % 3``.
    """
    ids = _Ids(seed)
    projects: list[DemoProject] = []
    apps: list[DemoApp] = []
    for slug, name, currency, tz in _project_rows(projects_count):
        project_id = f"prj-{slug}"
        projects.append(DemoProject(project_id, name, (slug.replace("-", " "),), currency))
        reverse = reverse_domain(slug)
        apps.append(
            DemoApp(
                app_id=f"app-{slug}-ios",
                project_id=project_id,
                name=name,
                platform="ios",
                bundle_id=reverse,
                play_package=None,
                apple_adam_id=ids.digits(10),
                tiktok_app_id=ids.digits(19),
                reporting_tz=tz,
            )
        )
        apps.append(
            DemoApp(
                app_id=f"app-{slug}-android",
                project_id=project_id,
                name=name,
                platform="android",
                bundle_id=None,
                play_package=reverse,
                apple_adam_id=None,
                tiktok_app_id=ids.digits(19),
                reporting_tz=tz,
            )
        )

    connections = tuple(
        DemoConnection(f"conn-{source}", source, "account", demo_account_name(source), None)
        for source in AD_NETWORKS
    )
    accounts: list[DemoAdAccount] = []
    campaigns: list[DemoCampaign] = []
    bindings: list[DemoBinding] = []
    for source, key, currency, tz, promoted in _ACCOUNTS:
        account_id = ids.digits(_ID_DIGITS[source])
        if source == "meta_ads":
            account_id = f"act_{account_id}"
        accounts.append(DemoAdAccount(source, account_id, f"conn-{source}", f"Demo {key}", currency, tz))
        for index in (i for i in range(len(projects)) if i % len(_PROJECTS) in promoted):
            project_id = projects[index].project_id
            bindings.append(DemoBinding(project_id, f"conn-{source}", source, "ad_account", account_id))
            for app in (a for a in apps if a.project_id == project_id):
                promoted_key = source_key(app, source)
                if promoted_key is None:
                    continue
                campaigns.append(
                    DemoCampaign(
                        source=source,
                        campaign_id=ids.digits(_CAMPAIGN_DIGITS[source]),
                        account_id=account_id,
                        name=f"{app.name} {app.platform} {key}",
                        promoted_key=promoted_key,
                    )
                )
        if source in ("google_ads", "meta_ads") and key in ("us", "main"):
            campaigns.append(
                DemoCampaign(
                    source, ids.digits(_CAMPAIGN_DIGITS[source]), account_id, "Website traffic", None
                )
            )

    identity = DemoIdentity(
        seed=seed,
        projects=tuple(projects),
        apps=tuple(apps),
        connections=connections,
        ad_accounts=tuple(accounts),
        campaigns=tuple(campaigns),
        bindings=tuple(bindings),
    )
    identity.validate()
    return identity
