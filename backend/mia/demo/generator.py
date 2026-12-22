# SPDX-License-Identifier: AGPL-3.0-only

"""Demo generator v1 (P1.13): synthetic facts in the raw lake format plus the known-truths file.

On top of the identity seed (``mia.demo.identity``: 3 projects, 6 apps, 4 ad networks, 6 ad accounts,
campaigns, bindings) the generator writes 12 months of pulls through the real lake writer, so the demo
data takes exactly the path of connector data: lake → ``raw`` views → ``core`` models → catalog.

The window (P20.06, ``mia.demo.window``) ends on ``end``, by default yesterday (UTC), and covers the
``months`` calendar months before it (end 2026-12-20 -> 2025-12-21 to 2026-12-20; the first and last months
are partial). A pull time later than the day after the window (00:00 UTC) is moved to that ceiling, in pull
order, so no pull lies in the future.

Streams (one schema per stream, the same columns for every ad network in v1):

- ``<ad network>/campaigns``: campaign entity snapshots (no ``source_date``), the source-reported
  ``promoted_app_ref`` (Adam ID, store ID, store URL, TikTok app id; V-07).
- ``<ad network>/campaign_country_daily``: spend (``DECIMAL(38,9)`` in the account currency), impressions,
  clicks and the network's install claim per campaign, ``source_date`` (account time zone) and country;
  ``replace_scope`` by account and ``source_date``.
- ``google_ads|meta_ads/conversions_daily``: install claims per campaign day and measurement product.
- ``app_store_connect|google_play/installs_daily``: store install counts per app, day and country.
- ``revenuecat/events``: purchase, renewal and refund events per RevenueCat project (append).
- ``revenuecat/customers|subscriptions|purchases|customer_attributes|products|subscription_transactions|
  customer_events``: one nightly full scan per
  RevenueCat project at the end of the demo period in the REST connector's raw format (P4.03), derived from
  the demo's events (customers, one subscription per customer and product, the products) plus synthetic
  attribution attributes from its own random stream (marker rows for customers without an item, P4.21), so
  the RevenueCat ``core`` tables exist in demo mode.
- ``ecb_fx/daily_rates``: synthetic euro reference rates for the demo's other currencies on weekdays, one
  pull per month in the ECB connector's raw format (P4.02), so ``core.fx_rates`` is built in demo mode too.
- ``revenuecat/offerings`` (P22.02): one offerings snapshot per RevenueCat project at the window start in the
  connector's raw format, a new one the day the habit app's current offering changes, and an unchanged
  re-pull at the end that writes no file (V-08), so ``hist.offerings`` is built in demo mode.

The demo story (P22.02, ``mia.demo.story``): when the window holds the story, the recipe app's revenue follows
the seeded trial model (an annual plan with a 7-day trial, a monthly plan, Android trial starts falling with
release 4.12.0) drawn from its own random stream ``mia-demo-story-rc``, and the habit app's iOS purchases
take the annual plan at a seeded share that rises when its offering changes, with quick refunds (story S4,
stream ``mia-demo-story-refunds``). The main stream still makes every draw it made before, so the other
apps' figures do not move.

Deliberate traps (docs/connectors/testing.md): late refunds (30-120 days after the purchase, negative
amounts), missing IDs (events without ``app_user_id``), privacy suppression (Apple Ads claims below 3 are
NULL; App Store rows below 5 installs are reported under country ``ZZ``), reinstalls (store redownloads and
install events next to first-time installs), mixed time zones and currencies (USD, EUR, TRY accounts in
four time zones, revenue in five currencies), rows that disappear in a restatement (a later revision of
one month drops rows and corrects spend), measurement products that overlap (two products claim the same
installs; networks claim organic installs and each other's), a truncated pull that must never be published
and an unchanged re-pull that writes no file (V-08). Campaigns without an app stay unassigned.

The **known truths** (spend with the networks' final install claims, first-time installs, cohort revenue,
paying users with and without attribution attributes) are the values the generator seeds the
world with, written next to the data; MIA never computes them (U-01, ADR-0002). Everything is a pure
function of ``(seed, end, months)``: pull ids, pull times and content are deterministic, so a second run
into the same data folder writes nothing new.
"""

import random
import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import pyarrow as pa

from mia.connectors.ecb_fx import connector as ecb
from mia.connectors.revenuecat import connector as rc
from mia.connectors.revenuecat.offerings import OFFERINGS_SCHEMA, offering_key
from mia.connectors.revenuecat.offerings import STREAM as OFFERINGS_STREAM
from mia.demo import story
from mia.demo.identity import (
    AD_NETWORKS,
    DEFAULT_PROJECTS,
    DEFAULT_SEED,
    REFUND_PROJECT_ID,
    STORY_PROJECT_ID,
    DemoApp,
    DemoCampaign,
    DemoIdentity,
    build_identity,
    demo_account_name,
    demo_project_connection_name,
    product_prefix,
)
from mia.demo.memory import seed_memory
from mia.demo.truths import (
    CohortRevenueTruth,
    InstallsTruth,
    KnownTruths,
    PayingUsersTruth,
    SpendTruth,
    dumps_known_truths,
)
from mia.demo.window import default_end, pull_ceiling, window_start
from mia.lake import LakeWriter, PullMeta, PullRecord
from mia.lake.compaction import VersionRule
from mia.state.connections import record_lake_account
from mia.state.demo import mark_demo_connections, mark_demo_projects
from mia.state.projects import ProjectStore

DEFAULT_MONTHS: Final = 12
TRUTHS_FILE: Final = "exports/demo-known-truths.json"
API_VERSION: Final = "demo-v1"

COUNTRIES: Final = ("US", "DE", "TR", "BR", "JP")
_COUNTRY_WEIGHT: Final = {"US": 1.0, "DE": 0.6, "TR": 0.5, "BR": 0.4, "JP": 0.2}
_PRICE: Final = {
    "US": (Decimal("9.99"), "USD"),
    "DE": (Decimal("8.99"), "EUR"),
    "TR": (Decimal("149.99"), "TRY"),
    "BR": (Decimal("39.90"), "BRL"),
    "JP": (Decimal("1200"), "JPY"),
}
_SPEND_SCALE: Final = {"USD": Decimal(1), "EUR": Decimal("0.9"), "TRY": Decimal(35)}
STORES: Final = ("app_store_connect", "google_play")
REVENUE_SOURCE: Final = "revenuecat"
SUPPRESSED_COUNTRY: Final = "ZZ"
PHANTOM_COUNTRY: Final = "CA"
_CENT: Final = Decimal("0.01")
# Synthetic EUR reference rates around which the demo's ECB pulls drift (not real ECB data).
_FX_START: Final = {
    "BRL": Decimal("6.2"),
    "JPY": Decimal("162"),
    "TRY": Decimal("38"),
    "USD": Decimal("1.09"),
}
_NAMESPACE: Final = uuid.UUID("5d0c1a52-55f4-4c55-9a5e-3a8e0d7d1e13")


_DAY_SCOPE: Final = VersionRule("replace_scope", scope=("account_id", "source_date"))
VERSION_RULES: Final[dict[tuple[str, str], VersionRule]] = {
    **{(n, "campaign_country_daily"): _DAY_SCOPE for n in AD_NETWORKS},
    **{
        (n, "campaigns"): VersionRule("keyed_upsert", key=("campaign_id",), revision=False)
        for n in AD_NETWORKS
    },
    **{(n, "conversions_daily"): _DAY_SCOPE for n in ("google_ads", "meta_ads")},
    **{(s, "installs_daily"): _DAY_SCOPE for s in ("app_store_connect", "google_play")},
    ("revenuecat", "events"): VersionRule("append"),
    # the RevenueCat REST connector's declared rules (connector.yaml: replace_scope by account for the list
    # and the catalog, by account x customer for the per-customer streams, P4.21)
    **{
        (rc.SOURCE, s): VersionRule(
            "replace_scope",
            scope=("account_id", "customer_id") if s in rc.PER_CUSTOMER_STREAMS else ("account_id",),
            revision=False,
        )
        for s in rc.STREAMS
    },
    # the ECB connector's declared rule (connector.yaml: replace_scope by account day, no source revision)
    (ecb.SOURCE, ecb.STREAM): VersionRule(
        "replace_scope", scope=("account_id", "source_date"), revision=False
    ),
    # the offerings stream's declared rule (connector.yaml: append; hist.offerings dates each version)
    (rc.SOURCE, OFFERINGS_STREAM): VersionRule("append"),
}
"""The replacement rule of every demo stream as its ``core`` model applies it (``mia compact --versions``)."""

_DECIMAL = pa.decimal128(38, 9)


def _schema(columns: list[tuple[str, pa.DataType]]) -> pa.Schema:
    return pa.schema([pa.field(name, kind) for name, kind in columns])


_TS = pa.timestamp("us", tz="UTC")

CAMPAIGNS_SCHEMA: Final = _schema(
    [
        ("campaign_id", pa.string()),
        ("campaign_name", pa.string()),
        ("status", pa.string()),
        ("promoted_app_ref", pa.string()),
    ]
)
PERF_SCHEMA: Final = _schema(
    [
        ("source_date", pa.date32()),
        ("source_tz", pa.string()),
        ("campaign_id", pa.string()),
        ("country", pa.string()),
        ("spend", _DECIMAL),
        ("currency", pa.string()),
        ("impressions", pa.int64()),
        ("clicks", pa.int64()),
        ("installs_reported", pa.int64()),
    ]
)
CONVERSIONS_SCHEMA: Final = _schema(
    [
        ("source_date", pa.date32()),
        ("source_tz", pa.string()),
        ("campaign_id", pa.string()),
        ("measurement_product", pa.string()),
        ("action_type", pa.string()),
        ("value_count", pa.int64()),
    ]
)
ASC_SCHEMA: Final = _schema(
    [
        ("source_date", pa.date32()),
        ("app_ref", pa.string()),
        ("country", pa.string()),
        ("first_time_downloads", pa.int64()),
        ("redownloads", pa.int64()),
    ]
)
PLAY_SCHEMA: Final = _schema(
    [
        ("source_date", pa.date32()),
        ("app_ref", pa.string()),
        ("country", pa.string()),
        ("daily_user_installs", pa.int64()),
        ("install_events", pa.int64()),
    ]
)
EVENTS_SCHEMA: Final = _schema(
    [
        ("source_date", pa.date32()),
        ("event_id", pa.string()),
        ("event_type", pa.string()),
        ("occurred_at", _TS),
        ("app_user_id", pa.string()),
        ("app_ref", pa.string()),
        ("store", pa.string()),
        ("product_id", pa.string()),
        ("price", _DECIMAL),
        ("currency", pa.string()),
        ("country", pa.string()),
        ("first_seen_at", _TS),
    ]
)


@dataclass(frozen=True)
class DemoPull:
    """One pull of the demo world, ready for ``LakeWriter.write_pull``."""

    pull_id: str
    pulled_at: datetime
    meta: PullMeta
    schema: pa.Schema
    rows: tuple[dict[str, Any], ...]

    def batch(self) -> pa.RecordBatch:
        columns = {name: [r[name] for r in self.rows] for name in self.schema.names}
        return pa.RecordBatch.from_pydict(columns, schema=self.schema)


@dataclass(frozen=True)
class StoreAccount:
    source: str
    account_id: str
    connection_id: str


@dataclass(frozen=True)
class DemoWorld:
    identity: DemoIdentity
    start: date
    end: date
    """Last day with data (inclusive)."""
    pulls: tuple[DemoPull, ...]
    truths: KnownTruths
    store_accounts: tuple[StoreAccount, ...]
    rc_projects: dict[str, str] = field(default_factory=dict)
    """project_id -> RevenueCat project id (the lake account of its events)."""


@dataclass(frozen=True)
class DemoResult:
    seed: int
    written: tuple[PullRecord, ...]
    skipped: int
    """Pulls already in the lake (a repeated ``mia demo``)."""
    truths_path: Path
    projects_created: int
    window_start: date
    window_end: date


def _months(start: date, end: date) -> list[tuple[date, date]]:
    """The calendar months from ``start`` to ``end``, cut to the window (first and last may be partial)."""
    out = []
    first = start
    while first <= end:
        nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
        out.append((first, min(nxt - timedelta(days=1), end)))
        first = nxt
    return out


def _days(first: date, last: date) -> Iterable[date]:
    d = first
    while d <= last:
        yield d
        d += timedelta(days=1)


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=UTC)


def _product_base(app: DemoApp) -> str:
    """The product-identifier stem of an app's flat-model plan: the project's prefix (P22.01), or for a
    scaled ``perf:bench`` project the name's own spelling."""
    try:
        return product_prefix(app.project_id)
    except ValueError:
        return app.name.lower().replace(" ", "_")


def _rc_product_id(store: str, product: str) -> str:
    """RevenueCat's own product id of a store product in the demo (stable per store and identifier)."""
    return f"prod_{uuid.uuid5(_NAMESPACE, f'{store}:{product}').hex[:12]}"


def _rc_store(app: DemoApp) -> str:
    return "app_store" if app.platform == "ios" else "play_store"


def _days_of(duration: str) -> int:
    return {"P1M": 30, "P1Y": 365, "P7D": 7}[duration]


@dataclass(frozen=True)
class _Product:
    """A store product of the demo catalog: what the RevenueCat scan lists and the offerings attach."""

    project_id: str
    store: str
    store_identifier: str
    duration: str
    trial: str | None


class _World:
    def __init__(self, identity: DemoIdentity, end: date, months: int) -> None:
        self.identity = identity
        self.rng = random.Random(f"mia-demo:{identity.seed}")  # noqa: S311 - synthetic data, not security
        self.months = _months(window_start(end, months), end)
        self.start, self.end = self.months[0][0], self.months[-1][1]
        self.pulls: list[DemoPull] = []
        self.apps = {a.app_id: a for a in identity.apps}
        self.accounts = {(a.source, a.account_id): a for a in identity.ad_accounts}
        by_key = identity.apps_by_source_key()
        self.campaign_app: dict[tuple[str, str], DemoApp | None] = {
            (c.source, c.campaign_id): (by_key[(c.source, c.promoted_key)] if c.promoted_key else None)
            for c in identity.campaigns
        }
        self.campaign_countries = {
            (c.source, c.campaign_id): (
                ("US",) if c.promoted_key is None else tuple(sorted(self.rng.sample(COUNTRIES, 3)))
            )
            for c in identity.campaigns
        }
        self.store_accounts = (
            StoreAccount(
                "app_store_connect",
                f"vendor-{self.rng.randint(80000000, 89999999)}",
                "conn-app_store_connect",
            ),
            StoreAccount("google_play", f"dev-{self.rng.randint(10**18, 10**19 - 1)}", "conn-google_play"),
        )
        self.rc_projects = {p.project_id: f"proj{self.rng.getrandbits(32):08x}" for p in identity.projects}
        # (source, campaign_id, day, country) -> perf row (the truth, i.e. the final revision)
        self.perf: dict[tuple[str, str, date], list[dict[str, Any]]] = defaultdict(list)
        # (app_id, day, country) -> true first-time installs
        self.installs: dict[tuple[str, date, str], int] = {}
        self.reinstalls: dict[tuple[str, date, str], int] = {}
        self.events: list[dict[str, Any]] = []
        # (cohort day, app_id, day offset, country, currency) -> revenue
        self.cohort: dict[tuple[date, str, int, str, str], Decimal] = defaultdict(Decimal)
        # project_id -> users the RevenueCat scan gave attribution attributes
        self.attributed: dict[str, int] = {}
        self._n = 0
        # P22.02: the story calendar of this window, or None when the window is shorter than the story
        projects = {p.project_id for p in identity.projects}
        has_story = {STORY_PROJECT_ID, REFUND_PROJECT_ID} <= projects
        self.calendar = story.story_calendar(self.start, self.end) if has_story else None
        # (store, store identifier) -> product: the catalog the RevenueCat scan lists (flat plans are added
        # as their events name them)
        self.catalog: dict[tuple[str, str], _Product] = {}
        # (install day, platform, version) -> realised recipe counts; purchase day -> habit iOS counts
        self.recipe_daily: dict[tuple[date, str, str], Counter[str]] = defaultdict(Counter)
        self.refund_daily: dict[date, Counter[str]] = defaultdict(Counter)
        if self.calendar is not None:
            for project_id, plans in (
                (STORY_PROJECT_ID, ("annual", "monthly")),
                (REFUND_PROJECT_ID, ("annual",)),
            ):
                prefix = product_prefix(project_id)
                for plan in plans:
                    for store in story.STORES:
                        sid = story.store_identifier(prefix, plan, store)
                        trial = "P7D" if project_id == STORY_PROJECT_ID and plan == "annual" else None
                        self.catalog[(store, sid)] = _Product(
                            project_id, store, sid, story.DURATIONS[plan], trial
                        )

    # --- ids and pulls ---------------------------------------------------------------------------------

    def _pull_id(self) -> str:
        self._n += 1
        return str(uuid.uuid5(_NAMESPACE, f"{self.identity.seed}:{self.start}:{self._n}"))

    def _hex(self, n: int = 16) -> str:
        return f"{self.rng.getrandbits(n * 4):0{n}x}"

    def _add(
        self,
        pulled_at: datetime,
        source: str,
        stream: str,
        account_id: str,
        schema: pa.Schema,
        rows: Iterable[dict[str, Any]],
        *,
        window: tuple[date, date] | None = None,
        revision: str | None = None,
        complete: bool = True,
    ) -> None:
        meta = PullMeta(
            source=source,
            stream=stream,
            account_id=account_id,
            window_start=window[0] if window else None,
            window_end=window[1] if window else None,
            source_revision=revision,
            complete=complete,
            api_version=API_VERSION,
        )
        self.pulls.append(DemoPull(self._pull_id(), pulled_at, meta, schema, tuple(rows)))

    # --- the world -------------------------------------------------------------------------------------

    def build(self) -> DemoWorld:
        self._seed_days()
        self._seed_revenue()
        if self.calendar is not None:
            self._seed_recipe_story()
            self._offering_pulls()
        self._campaign_pulls()
        self._perf_pulls()
        self._conversion_pulls()
        self._store_pulls()
        self._event_pulls()
        self._fx_pulls()
        self._rc_scan_pulls()
        self.pulls.sort(key=lambda p: (p.pulled_at, p.pull_id))
        self._cap_pull_times()
        return DemoWorld(
            identity=self.identity,
            start=self.start,
            end=self.end,
            pulls=tuple(self.pulls),
            truths=self._truths(),
            store_accounts=self.store_accounts,
            rc_projects=dict(self.rc_projects),
        )

    def _cap_pull_times(self) -> None:
        """Move every pull after the ceiling (the day after the window, 00:00 UTC) to the ceiling.

        The moved pulls keep their order: the last sits on the ceiling, each earlier one a microsecond before
        the next, so the lake's (pulled_at, pull_id) order is the generator's order and no pull is future.
        """
        ceiling = pull_ceiling(self.end)
        late = [i for i, p in enumerate(self.pulls) if p.pulled_at >= ceiling]
        for k, i in enumerate(late):
            at = ceiling - timedelta(microseconds=len(late) - 1 - k)
            self.pulls[i] = replace(self.pulls[i], pulled_at=at)

    def _promoting(self, app: DemoApp) -> list[DemoCampaign]:
        return [c for c in self.identity.campaigns if self.campaign_app[(c.source, c.campaign_id)] == app]

    def _seed_days(self) -> None:
        rng = self.rng
        promoting = {a.app_id: self._promoting(a) for a in self.identity.apps}
        websites = [c for c in self.identity.campaigns if c.promoted_key is None]
        for day in _days(self.start, self.end):
            for app in self.identity.apps:
                for country in COUNTRIES:
                    organic = int(rng.randint(0, 24) * _COUNTRY_WEIGHT[country])
                    paid_rows = []
                    for campaign in promoting[app.app_id]:
                        if country not in self.campaign_countries[(campaign.source, campaign.campaign_id)]:
                            continue
                        paid_rows.append((campaign, rng.randint(0, 12)))
                    total = organic + sum(p for _, p in paid_rows)
                    self.installs[(app.app_id, day, country)] = total
                    self.reinstalls[(app.app_id, day, country)] = rng.randint(0, total // 4 + 1)
                    for campaign, paid in paid_rows:
                        # a network claims its own installs plus some organic ones: claims overlap
                        claim = paid + rng.randint(0, organic)
                        self.perf[(campaign.source, campaign.campaign_id, day)].append(
                            self._perf_row(campaign, day, country, claim)
                        )
            for campaign in websites:
                self.perf[(campaign.source, campaign.campaign_id, day)].append(
                    self._perf_row(campaign, day, "US", 0)
                )

    def _perf_row(self, campaign: DemoCampaign, day: date, country: str, claim: int) -> dict[str, Any]:
        rng = self.rng
        account = self.accounts[(campaign.source, campaign.account_id)]
        spend = (Decimal(rng.randint(800, 24000)) / 100 * _SPEND_SCALE[account.currency]).quantize(_CENT)
        impressions = rng.randint(2000, 60000)
        installs: int | None = claim
        if campaign.source == "apple_ads" and claim < 3:
            installs = None  # privacy threshold: the network does not report small counts
        return {
            "source_date": day,
            "source_tz": account.timezone,
            "campaign_id": campaign.campaign_id,
            "country": country,
            "spend": spend,
            "currency": account.currency,
            "impressions": impressions,
            "clicks": rng.randint(impressions // 100, impressions // 20),
            "installs_reported": installs,
        }

    def _seed_revenue(self) -> None:
        """The flat model: 4 % of installs buy the monthly plan. With the story, the recipe app's draws are
        still made on the main stream but recorded nowhere (its revenue is the trial model of
        ``_seed_recipe_story``), and a habit-app iOS purchase may take the annual plan instead (story S4)."""
        rng = self.rng
        end_at = _at(self.end + timedelta(days=1), 0)
        cal = self.calendar
        refunds = random.Random(f"mia-demo-story-refunds:{self.identity.seed}")  # noqa: S311 - synthetic
        share = {when: story.Sampler(refunds) for when in ("before", "after")}
        refund = {group: story.Sampler(refunds) for group in ("before", "after_us_de", "after_other")}
        for (app_id, day, country), total in sorted(self.installs.items()):
            app = self.apps[app_id]
            shadow = cal is not None and app.project_id == STORY_PROJECT_ID
            habit_ios = cal is not None and app.project_id == REFUND_PROJECT_ID and app.platform == "ios"
            for _ in range(rng.binomialvariate(total, 0.04) if total else 0):
                first_seen = _at(day, 0) + timedelta(seconds=rng.randint(0, 86399))
                user = f"$RCAnonymousID:{self._hex()}" if rng.random() > 0.03 else None
                price, currency = _PRICE[country]
                product = f"{_product_base(app)}_monthly"
                at = first_seen + timedelta(days=rng.randint(0, 6), seconds=rng.randint(60, 7200))
                record = not shadow
                if habit_ios and cal is not None and at < end_at:
                    after = at.date() >= cal.offering_change
                    rate = story.REFUND_RATES["annual_share_after" if after else "annual_share_before"]
                    if share["after" if after else "before"].draw(rate):
                        record = False  # the main stream's monthly draws still happen, unrecorded
                        self._habit_annual(refunds, refund, app, user, at, country, first_seen, after)
                    else:
                        self.refund_daily[at.date()]["purchases"] += 1
                kind = "initial_purchase"
                while at < end_at:
                    self._event(
                        app, user, kind, at, price, currency, country, product, first_seen, record=record
                    )
                    if rng.random() < 0.06:
                        refund_at = at + timedelta(days=rng.randint(30, 120), seconds=rng.randint(0, 3600))
                        if refund_at < end_at:
                            self._event(
                                app,
                                user,
                                "refund",
                                refund_at,
                                -price,
                                currency,
                                country,
                                product,
                                first_seen,
                                record=record,
                            )
                        break
                    if rng.random() < 0.35:
                        break
                    at += timedelta(days=30)
                    kind = "renewal"

    def _habit_annual(
        self,
        ids: random.Random,
        refund: dict[str, story.Sampler],
        app: DemoApp,
        user: str | None,
        at: datetime,
        country: str,
        first_seen: datetime,
        after: bool,
    ) -> None:
        """Story S4: a habit-app iOS purchase of the annual plan, refunded within 1…10 days at the seeded
        rate (higher after the offering change, mostly US and DE)."""
        end_at = _at(self.end + timedelta(days=1), 0)
        price, currency = story.HABIT_ANNUAL_PRICES[country]
        product = story.store_identifier(product_prefix(app.project_id), "annual", "app_store")
        self._event(app, user, "initial_purchase", at, price, currency, country, product, first_seen, ids=ids)
        counts = self.refund_daily[at.date()]
        counts["purchases"] += 1
        counts["annual_purchases"] += 1
        if not after:
            group = "before"
        else:
            group = "after_us_de" if country in story.REFUND_HEAVY_COUNTRIES else "after_other"
        if refund[group].draw(story.REFUND_RATES[f"refund_rate_{group}"]):
            low, high = story.REFUND_DAYS
            refund_at = at + timedelta(days=ids.randint(low, high - 1), seconds=ids.randint(0, 86399))
            if refund_at < end_at:
                self._event(
                    app, user, "refund", refund_at, -price, currency, country, product, first_seen, ids=ids
                )
                counts["annual_refunds"] += 1

    def _seed_recipe_story(self) -> None:
        """G-01: the recipe app's trial model per install (demo-story §1.2), on its own random stream."""
        cal = self.calendar
        if cal is None:
            return
        rng = random.Random(f"mia-demo-story-rc:{self.identity.seed}")  # noqa: S311 - synthetic data
        end_at = _at(self.end + timedelta(days=1), 0)
        prefix = product_prefix(STORY_PROJECT_ID)
        rollout = story.Sampler(rng)
        missing = story.Sampler(rng)
        groups = ("ios", "android", "android_4_12")
        trial = {g: story.Sampler(rng) for g in groups}
        monthly = {g: story.Sampler(rng) for g in groups}
        convert = {g: story.Sampler(rng) for g in groups}
        churn = story.RECIPE_COMMON["monthly_churn_rate"]
        refund_rate = {
            "annual": story.RECIPE_COMMON["annual_refund_rate"],
            "monthly": story.RECIPE_COMMON["monthly_refund_rate"],
        }
        refund = {plan: story.Sampler(rng) for plan in refund_rate}
        low, high = story.FIRST_MOMENT_SECONDS
        for (app_id, day, country), total in sorted(self.installs.items()):
            app = self.apps[app_id]
            if app.project_id != STORY_PROJECT_ID:
                continue
            store = _rc_store(app)
            annual = story.store_identifier(prefix, "annual", store)
            month_id = story.store_identifier(prefix, "monthly", store)
            annual_price, currency = story.RECIPE_PRICES["annual"][country]
            month_price, _ = story.RECIPE_PRICES["monthly"][country]
            for _ in range(total):
                version = cal.version(app.platform, day, rollout)
                counts = self.recipe_daily[(day, app.platform, version)]
                counts["installs"] += 1
                rates = story.recipe_rates(app.platform, version)
                group = (
                    "ios"
                    if app.platform == "ios"
                    else ("android_4_12" if version.startswith("4.12.") else "android")
                )
                installed = _at(day, 0) + timedelta(seconds=rng.randint(0, 86399))
                first = installed + timedelta(seconds=rng.randint(low, high))
                starts_trial = trial[group].draw(rates["trial_start_rate"])
                p_monthly = rates["monthly_purchase_rate"] / (1 - rates["trial_start_rate"])
                if not starts_trial and not monthly[group].draw(p_monthly):
                    continue
                user = (
                    None
                    if missing.draw(story.RECIPE_COMMON["missing_user_rate"])
                    else f"$RCAnonymousID:{rng.getrandbits(64):016x}"
                )
                if first >= end_at:
                    continue
                if starts_trial:
                    self._event(
                        app,
                        user,
                        "trial_start",
                        first,
                        Decimal(0),
                        currency,
                        country,
                        annual,
                        installed,
                        ids=rng,
                    )
                    counts["trial_starts"] += 1
                    counts["trial_starts_without_user"] += user is None
                    if convert[group].draw(rates["trial_convert_rate"]):
                        at = first + timedelta(days=story.TRIAL_DAYS)
                        if at < end_at:
                            self._event(
                                app,
                                user,
                                "trial_convert",
                                at,
                                annual_price,
                                currency,
                                country,
                                annual,
                                installed,
                                ids=rng,
                            )
                            counts["trial_converts"] += 1
                            if refund["annual"].draw(refund_rate["annual"]):
                                a, b = story.ANNUAL_REFUND_DAYS
                                back = at + timedelta(days=rng.randint(a, b), seconds=rng.randint(0, 3600))
                                if back < end_at:
                                    self._event(
                                        app,
                                        user,
                                        "refund",
                                        back,
                                        -annual_price,
                                        currency,
                                        country,
                                        annual,
                                        installed,
                                        ids=rng,
                                    )
                    else:
                        a, b = story.CANCEL_DAYS
                        cancel = first + timedelta(days=rng.randint(a, b), seconds=rng.randint(0, 3600))
                        for kind, at in (
                            (("cancellation", cancel)),
                            ("expiration", first + timedelta(days=story.TRIAL_DAYS)),
                        ):
                            if at < end_at:
                                self._event(
                                    app,
                                    user,
                                    kind,
                                    at,
                                    Decimal(0),
                                    currency,
                                    country,
                                    annual,
                                    installed,
                                    ids=rng,
                                )
                    continue
                counts["monthly_purchases"] += 1
                at, kind = first, "initial_purchase"
                while at < end_at:
                    self._event(
                        app, user, kind, at, month_price, currency, country, month_id, installed, ids=rng
                    )
                    if refund["monthly"].draw(refund_rate["monthly"]):
                        a, b = story.MONTHLY_REFUND_DAYS
                        back = at + timedelta(days=rng.randint(a, b), seconds=rng.randint(0, 3600))
                        if back < end_at:
                            self._event(
                                app,
                                user,
                                "refund",
                                back,
                                -month_price,
                                currency,
                                country,
                                month_id,
                                installed,
                                ids=rng,
                            )
                        break
                    if rng.random() < churn:
                        break
                    at += timedelta(days=story.MONTHLY_DAYS)
                    kind = "renewal"

    def _event(
        self,
        app: DemoApp,
        user: str | None,
        kind: str,
        at: datetime,
        price: Decimal,
        currency: str,
        country: str,
        product: str,
        first_seen: datetime,
        *,
        record: bool = True,
        ids: random.Random | None = None,
    ) -> None:
        """One RevenueCat lifecycle event and its cohort revenue. ``record=False`` makes only the main
        stream's id draw (the story replaces the event); ``ids`` draws the id from a story stream instead."""
        event_id = f"evt_{ids.getrandbits(64):016x}" if ids is not None else f"evt_{self._hex()}"
        if not record:
            return
        self.events.append(
            {
                "source_date": at.date(),
                "event_id": event_id,
                "event_type": kind,
                "occurred_at": at,
                "app_user_id": user,
                "app_ref": app.bundle_id or app.play_package,
                "store": _rc_store(app),
                "product_id": product,
                "price": price,
                "currency": currency,
                "country": country,
                "first_seen_at": first_seen,
                "_project_id": app.project_id,
            }
        )
        cohort_day = first_seen.date()
        self.cohort[(cohort_day, app.app_id, (at.date() - cohort_day).days, country, currency)] += price

    # --- pulls -----------------------------------------------------------------------------------------

    def _campaign_pulls(self) -> None:
        last = self.end + timedelta(days=1)
        for n, account in enumerate(self.identity.ad_accounts):
            campaigns = [
                c
                for c in self.identity.campaigns
                if (c.source, c.account_id) == (account.source, account.account_id)
            ]
            for pulled_at, final in ((_at(self.start, 5, n), False), (_at(last, 5, n), True)):
                rows = [
                    {
                        "campaign_id": c.campaign_id,
                        "campaign_name": c.name,
                        "status": "paused" if final and c.promoted_key is None else "active",
                        "promoted_app_ref": c.promoted_key,
                    }
                    for c in campaigns
                ]
                self._add(pulled_at, account.source, "campaigns", account.account_id, CAMPAIGNS_SCHEMA, rows)

    def _account_rows(self, source: str, account_id: str, first: date, last: date) -> list[dict[str, Any]]:
        ids = [
            c.campaign_id for c in self.identity.campaigns if (c.source, c.account_id) == (source, account_id)
        ]
        return [r for d in _days(first, last) for cid in ids for r in self.perf.get((source, cid, d), [])]

    def _perf_pulls(self) -> None:
        restated = max(0, len(self.months) - 3)
        for m, (first, last) in enumerate(self.months):
            pulled = last + timedelta(days=1)
            for n, account in enumerate(self.identity.ad_accounts):
                truth = self._account_rows(account.source, account.account_id, first, last)
                args = (account.source, "campaign_country_daily", account.account_id, PERF_SCHEMA)
                if m != restated:
                    self._add(_at(pulled, 6, n), *args, truth, window=(first, last), revision="1")
                    continue
                # first revision: spend later corrected, plus rows that the restatement drops
                early = [dict(r, spend=(r["spend"] * Decimal("0.97")).quantize(_CENT)) for r in truth]
                for r in truth[:: max(1, len(truth) // 25)]:
                    early.append(dict(r, country=PHANTOM_COUNTRY, installs_reported=None))
                self._add(_at(pulled, 6, n), *args, early, window=(first, last), revision="1")
                self._add(
                    _at(pulled + timedelta(days=7), 6, n), *args, truth, window=(first, last), revision="2"
                )
        first, last = self.months[-1]
        pulled = last + timedelta(days=1)
        meta_main = self.identity.ad_accounts[3]
        google_us = self.identity.ad_accounts[1]
        # truncated pagination: kept in the lake, never published
        partial = [
            dict(r, spend=r["spend"] * 100)
            for r in self._account_rows(meta_main.source, meta_main.account_id, first, last)[:40]
        ]
        self._add(
            _at(pulled, 18),
            meta_main.source,
            "campaign_country_daily",
            meta_main.account_id,
            PERF_SCHEMA,
            partial,
            window=(first, last),
            revision="3",
            complete=False,
        )
        # an identical re-pull: recorded as unchanged, no file (V-08)
        self._add(
            _at(pulled, 19),
            google_us.source,
            "campaign_country_daily",
            google_us.account_id,
            PERF_SCHEMA,
            self._account_rows(google_us.source, google_us.account_id, first, last),
            window=(first, last),
            revision="1",
        )

    def _conversion_pulls(self) -> None:
        products = {"google_ads": ("observed", "modeled"), "meta_ads": ("skan", "aem")}
        for first, last in self.months:
            pulled = last + timedelta(days=1)
            for n, account in enumerate(self.identity.ad_accounts):
                if account.source not in products:
                    continue
                rows = []
                for c in self.identity.campaigns:
                    if (c.source, c.account_id) != (
                        account.source,
                        account.account_id,
                    ) or c.promoted_key is None:
                        continue
                    for d in _days(first, last):
                        claimed = sum(
                            r["installs_reported"] or 0
                            for r in self.perf.get((c.source, c.campaign_id, d), [])
                        )
                        base, wider = products[account.source]
                        for product, count in ((base, claimed), (wider, claimed + self.rng.randint(0, 5))):
                            rows.append(
                                {
                                    "source_date": d,
                                    "source_tz": account.timezone,
                                    "campaign_id": c.campaign_id,
                                    "measurement_product": product,
                                    "action_type": "install",
                                    "value_count": count,
                                }
                            )
                self._add(
                    _at(pulled, 7, n),
                    account.source,
                    "conversions_daily",
                    account.account_id,
                    CONVERSIONS_SCHEMA,
                    rows,
                    window=(first, last),
                    revision="1",
                )

    def _store_pulls(self) -> None:
        asc, play = self.store_accounts
        for first, last in self.months:
            pulled = last + timedelta(days=2)
            asc_rows: list[dict[str, Any]] = []
            play_rows: list[dict[str, Any]] = []
            for d in _days(first, last):
                for app in self.identity.apps:
                    if app.platform == "ios":
                        hidden = [0, 0]
                        for country in COUNTRIES:
                            first_time = self.installs[(app.app_id, d, country)]
                            again = self.reinstalls[(app.app_id, d, country)]
                            if first_time < 5:  # privacy threshold: folded into an "unknown" country row
                                hidden[0] += first_time
                                hidden[1] += again
                                continue
                            asc_rows.append(self._asc_row(d, app, country, first_time, again))
                        if hidden[0] or hidden[1]:
                            asc_rows.append(self._asc_row(d, app, SUPPRESSED_COUNTRY, *hidden))
                    else:
                        for country in COUNTRIES:
                            first_time = self.installs[(app.app_id, d, country)]
                            play_rows.append(
                                {
                                    "source_date": d,
                                    "app_ref": app.play_package,
                                    "country": country,
                                    "daily_user_installs": first_time,
                                    "install_events": first_time + self.reinstalls[(app.app_id, d, country)],
                                }
                            )
            self._add(
                _at(pulled, 9),
                asc.source,
                "installs_daily",
                asc.account_id,
                ASC_SCHEMA,
                asc_rows,
                window=(first, last),
            )
            self._add(
                _at(pulled, 9, 30),
                play.source,
                "installs_daily",
                play.account_id,
                PLAY_SCHEMA,
                play_rows,
                window=(first, last),
            )

    @staticmethod
    def _asc_row(d: date, app: DemoApp, country: str, first_time: int, again: int) -> dict[str, Any]:
        return {
            "source_date": d,
            "app_ref": app.apple_adam_id,
            "country": country,
            "first_time_downloads": first_time,
            "redownloads": again,
        }

    def _event_pulls(self) -> None:
        for first, last in self.months:
            pulled = last + timedelta(days=1)
            for n, project in enumerate(self.identity.projects):
                rows = [
                    {k: v for k, v in e.items() if not k.startswith("_")}
                    for e in self.events
                    if e["_project_id"] == project.project_id and first <= e["source_date"] <= last
                ]
                rows.sort(key=lambda r: (r["occurred_at"], r["event_id"]))
                self._add(
                    _at(pulled, 12, n),
                    REVENUE_SOURCE,
                    "events",
                    self.rc_projects[project.project_id],
                    EVENTS_SCHEMA,
                    rows,
                    window=(first, last),
                )

    def _fx_pulls(self) -> None:
        # its own random stream, so adding the rates changed none of the other demo data
        rng = random.Random(f"mia-demo-fx:{self.identity.seed}")  # noqa: S311 - synthetic data
        rates = dict(_FX_START)
        for first, last in self.months:
            rows = []
            for d in _days(first, last):
                if d.weekday() >= 5:  # no fixing at weekends
                    continue
                for quote in sorted(rates):
                    step = Decimal(rng.randint(-40, 40)) / 10000
                    rates[quote] = (rates[quote] * (1 + step)).quantize(Decimal("0.0001"))
                    rows.append(
                        {
                            "source_date": d,
                            "source_tz": ecb.SOURCE_TZ,
                            "base": "EUR",
                            "quote": quote,
                            "rate": rates[quote],
                        }
                    )
            self._add(
                _at(last + timedelta(days=1), 15),
                ecb.SOURCE,
                ecb.STREAM,
                ecb.ACCOUNT,
                ecb.SCHEMA,
                rows,
                window=(first, last),
            )

    def _rc_scan_pulls(self) -> None:
        # its own random stream for the attributes, so adding the scan changed none of the other demo data
        rng = random.Random(f"mia-demo-rc:{self.identity.seed}")  # noqa: S311 - synthetic data
        sources = ("Apple Search Ads", "Facebook Ads", "Google Ads", "TikTok Ads")
        scanned = self.end + timedelta(days=1)
        for n, project in enumerate(self.identity.projects):
            events = sorted(
                (e for e in self.events if e["_project_id"] == project.project_id and e["app_user_id"]),
                key=lambda e: (e["occurred_at"], e["event_id"]),
            )
            customers: dict[str, dict[str, Any]] = {}
            subscriptions: dict[tuple[str, str, str], dict[str, Any]] = {}
            products: dict[tuple[str, str], dict[str, Any]] = {}
            for item in self.catalog.values():
                if item.project_id == project.project_id:
                    products[(item.store, item.store_identifier)] = self._product_row(item)
            for e in events:
                user, store, product = str(e["app_user_id"]), str(e["store"]), str(e["product_id"])
                rc_product = _rc_product_id(store, product)
                item = self.catalog.get((store, product)) or _Product(
                    project.project_id, store, product, "P1M", None
                )
                products.setdefault((store, product), self._product_row(item))
                c = customers.setdefault(user, {"customer_id": user, "first_seen_at": e["first_seen_at"]})
                c.update(
                    last_seen_at=e["occurred_at"],
                    last_seen_app_version=None,
                    last_seen_country=e["country"],
                    last_seen_platform="iOS" if store == "app_store" else "Android",
                    last_seen_platform_version=None,
                )
                sub = subscriptions.setdefault(
                    (user, store, product),
                    {
                        "subscription_id": "sub_"
                        + uuid.uuid5(_NAMESPACE, f"{user}:{store}:{product}").hex[:12],
                        "customer_id": user,
                        "original_customer_id": user,
                        "product_id": rc_product,
                        "store": store,
                        "store_subscription_identifier": None,
                        "environment": "production",
                        "starts_at": e["occurred_at"],
                        "country": e["country"],
                        "ownership": "purchased",
                        "presented_offering_id": None,
                        **{
                            f"total_revenue_usd_{p}": None for p in ("gross", "commission", "tax", "proceeds")
                        },
                        "total_revenue_currency": None,
                        "_refunded": False,
                    },
                )
                kind = e["event_type"]
                if kind == "refund":
                    sub["_refunded"] = True
                elif kind == "expiration":
                    sub["current_period_ends_at"] = e["occurred_at"]
                elif kind != "cancellation":
                    period = item.trial if kind == "trial_start" and item.trial else item.duration
                    sub["current_period_starts_at"] = e["occurred_at"]
                    sub["current_period_ends_at"] = e["occurred_at"] + timedelta(days=_days_of(period))
            subs = []
            for sub in subscriptions.values():
                ends = sub.get("current_period_ends_at") or sub["starts_at"]
                active = not sub["_refunded"] and ends > _at(scanned, 0)
                row = {k: v for k, v in sub.items() if not k.startswith("_")}
                row.setdefault("current_period_starts_at", sub["starts_at"])
                row.setdefault("current_period_ends_at", ends)
                row.update(
                    status="active" if active else "expired",
                    auto_renewal_status="will_renew" if active else "will_not_renew",
                    gives_access=active,
                    pending_payment=False,
                    ends_at=None if active else ends,
                )
                subs.append(row)
            attributes = []
            self.attributed[project.project_id] = 0
            for user in sorted(customers):
                pick = rng.random()
                if pick < 0.4:
                    continue  # organic: no attribution attribute
                self.attributed[project.project_id] += 1
                media = sources[int(pick * 10) % len(sources)]
                at = customers[user]["first_seen_at"]
                attributes += [
                    {"customer_id": user, "name": "$mediaSource", "value": media, "updated_at": at},
                    {
                        "customer_id": user,
                        "name": "$campaign",
                        "value": f"demo_{rng.randint(1, 9)}",
                        "updated_at": at,
                    },
                ]
            scan = {
                "customers": [{**customers[k], "details_read": True} for k in sorted(customers)],
                "subscriptions": sorted(subs, key=lambda r: r["subscription_id"]),
                "purchases": [],
                "customer_attributes": sorted(attributes, key=lambda r: (r["customer_id"], r["name"])),
                "products": sorted(products.values(), key=lambda r: r["product_id"]),
                # the demo's renewals and lifecycle events are its own events feed (revenuecat/events), so
                # the REST transactions and event history read every customer without an item (P14.11)
                "subscription_transactions": [],
                "customer_events": [],
            }
            for stream in rc.STREAMS:
                self._add(
                    _at(scanned, 13, n),
                    rc.SOURCE,
                    stream,
                    self.rc_projects[project.project_id],
                    rc.SCHEMAS[stream],
                    rc.with_read_markers(stream, scan[stream], customers),
                )

    def _product_row(self, item: _Product) -> dict[str, Any]:
        return {
            "product_id": _rc_product_id(item.store, item.store_identifier),
            "store_identifier": item.store_identifier,
            "type": "subscription",
            "app_id": f"app_{item.store}",
            "app_type": item.store,
            "display_name": item.store_identifier,
            "subscription_duration": item.duration,
            "trial_duration": item.trial,
            "grace_period_duration": None,
            "created_at": _at(self.start, 0),
        }

    def _offerings(self, project_id: str, changed: bool) -> list[dict[str, Any]]:
        """One project's offerings snapshot in the connector's raw schema (G-06); ``changed`` is the habit
        app's state after its current offering became ``annual_first``."""
        apps = [a for a in self.identity.apps if a.project_id == project_id]

        def products(plan: str) -> list[str]:
            out = []
            for app in apps:
                store = _rc_store(app)
                if plan == "monthly" and project_id != STORY_PROJECT_ID:
                    sid = f"{_product_base(app)}_monthly"  # the flat model's plan
                else:
                    sid = story.store_identifier(product_prefix(project_id), plan, store)
                out.append(_rc_product_id(store, sid))
            return sorted(out)

        offerings: list[tuple[str, bool, tuple[tuple[str, str], ...]]]
        if project_id == STORY_PROJECT_ID:
            offerings = [("default", True, (("$rc_annual", "annual"), ("$rc_monthly", "monthly")))]
        elif project_id == REFUND_PROJECT_ID:
            default: tuple[tuple[str, str], ...] = (("$rc_monthly", "monthly"), ("$rc_annual", "annual"))
            offerings = [("default", not changed, default)]
            if changed:
                offerings.append(("annual_first", True, (("$rc_annual", "annual"),)))
        else:
            offerings = [("default", True, (("$rc_monthly", "monthly"),))]
        rows = []
        for lookup, current, packages in offerings:
            offering_id = "ofrng" + uuid.uuid5(_NAMESPACE, f"{project_id}:{lookup}").hex[:10]
            for position, (package, plan) in enumerate(packages):
                package_id = "pkge" + uuid.uuid5(_NAMESPACE, f"{project_id}:{lookup}:{package}").hex[:10]
                for product_id in products(plan):
                    rows.append(
                        {
                            "offering_id": offering_id,
                            "offering_lookup_key": lookup,
                            "offering_display_name": lookup.replace("_", " ").title(),
                            "is_current": current,
                            "package_id": package_id,
                            "package_lookup_key": package,
                            "package_position": position,
                            "product_id": product_id,
                            "metadata_json": None,
                            "targeting_json": None,
                        }
                    )
        return sorted(rows, key=offering_key)

    def _offering_pulls(self) -> None:
        """G-06: a snapshot per project at the window start, the habit app's change, and an unchanged
        re-pull after the window that writes no file (V-08)."""
        cal = self.calendar
        if cal is None:
            return
        for n, project in enumerate(self.identity.projects):
            account = self.rc_projects[project.project_id]
            moments = [(_at(self.start, 6, n), False)]
            if project.project_id == REFUND_PROJECT_ID:
                moments.append((_at(cal.offering_change, 6, n), True))
            moments.append((_at(self.end + timedelta(days=1), 14, n), moments[-1][1]))
            for pulled_at, changed in moments:
                self._add(
                    pulled_at,
                    rc.SOURCE,
                    OFFERINGS_STREAM,
                    account,
                    OFFERINGS_SCHEMA,
                    self._offerings(project.project_id, changed),
                )

    def _stories(self) -> dict[str, Any]:
        """The ``stories`` section of the known truths: the seeded parameters and the realised counts."""
        cal = self.calendar
        if cal is None:
            return {}

        def rate(value: Decimal) -> str:
            return str(value)

        def prices(table: dict[str, tuple[Decimal, str]]) -> list[dict[str, str]]:
            return [{"country": c, "price": str(p), "currency": cur} for c, (p, cur) in sorted(table.items())]

        prefix = product_prefix(STORY_PROJECT_ID)
        versions = [
            {"platform": platform, "version": version, "from_date": day.isoformat()}
            for platform, steps in sorted(cal.versions.items())
            for version, day in steps
        ]
        complete = dict(cal.versions["android"])[story.ROLLOUT_VERSION]
        recipe = {
            "project_id": STORY_PROJECT_ID,
            "trial_start_source": "revenuecat/events",
            "install_denominator": (
                "first-time installs the stores report: App Store Connect first_time_downloads and "
                "Google Play daily_user_installs"
            ),
            "versions": versions,
            "older_version": story.OLDER_VERSION,
            "rollout": {
                "platform": "android",
                "version": story.ROLLOUT_VERSION,
                "start_date": cal.rollout_from.isoformat(),
                "complete_date": complete.isoformat(),
                "rollout_share": rate(story.ROLLOUT_SHARE),
            },
            "products": [
                {
                    "plan": plan,
                    "store": store,
                    "store_identifier": story.store_identifier(prefix, plan, store),
                    "duration": story.DURATIONS[plan],
                    "trial_duration": "P7D" if plan == "annual" else None,
                    "prices": prices(story.RECIPE_PRICES[plan]),
                }
                for plan in ("annual", "monthly")
                for store in story.STORES
            ],
            "rates": {
                **{g: {k: rate(v) for k, v in r.items()} for g, r in story.RECIPE_RATES.items()},
                **{k: rate(v) for k, v in story.RECIPE_COMMON.items()},
            },
            "lags_days": {
                "trial": story.TRIAL_DAYS,
                "cancellation": list(story.CANCEL_DAYS),
                "monthly_period": story.MONTHLY_DAYS,
                "annual_refund": list(story.ANNUAL_REFUND_DAYS),
                "monthly_refund": list(story.MONTHLY_REFUND_DAYS),
            },
            "first_moment_seconds": list(story.FIRST_MOMENT_SECONDS),
            "offering": {
                "offering_lookup_key": "default",
                "packages": [
                    {"package_lookup_key": "$rc_annual", "position": 0, "plan": "annual"},
                    {"package_lookup_key": "$rc_monthly", "position": 1, "plan": "monthly"},
                ],
            },
            "daily": [
                {
                    "install_date": day.isoformat(),
                    "platform": platform,
                    "app_version": version,
                    **{
                        k: counts[k]
                        for k in (
                            "installs",
                            "trial_starts",
                            "trial_starts_without_user",
                            "trial_converts",
                            "monthly_purchases",
                        )
                    },
                }
                for (day, platform, version), counts in sorted(self.recipe_daily.items())
            ],
        }
        refunds = {
            "project_id": REFUND_PROJECT_ID,
            "platform": "ios",
            "offering_change_date": cal.offering_change.isoformat(),
            "offering_before": "default",
            "offering_after": "annual_first",
            **{k: rate(v) for k, v in story.REFUND_RATES.items()},
            "refund_heavy_countries": sorted(story.REFUND_HEAVY_COUNTRIES),
            "refund_days": list(story.REFUND_DAYS),
            "annual_products": [
                {
                    "store": store,
                    "store_identifier": story.store_identifier(
                        product_prefix(REFUND_PROJECT_ID), "annual", store
                    ),
                    "duration": "P1Y",
                    "prices": prices(story.HABIT_ANNUAL_PRICES),
                }
                for store in story.STORES
            ],
            "daily": [
                {
                    "purchase_date": day.isoformat(),
                    **{k: counts[k] for k in ("purchases", "annual_purchases", "annual_refunds")},
                }
                for day, counts in sorted(self.refund_daily.items())
            ],
        }
        return {"recipe": recipe, "refunds": refunds}

    # --- known truths ----------------------------------------------------------------------------------

    def _truths(self) -> KnownTruths:
        spend: list[SpendTruth] = []
        for (source, campaign_id, day), rows in sorted(self.perf.items()):
            campaign = next(
                c for c in self.identity.campaigns if (c.source, c.campaign_id) == (source, campaign_id)
            )
            account = self.accounts[(source, campaign.account_id)]
            by_country: dict[str, Decimal] = defaultdict(Decimal)
            claimed: dict[str, int | None] = {}
            for r in rows:
                by_country[r["country"]] += r["spend"]
                claim, before = r["installs_reported"], claimed.get(r["country"])
                claimed[r["country"]] = before if claim is None else (before or 0) + claim
            spend.extend(
                SpendTruth(
                    day,
                    account.timezone,
                    source,
                    account.account_id,
                    campaign_id,
                    country,
                    account.currency,
                    amount,
                    claimed[country],
                )
                for country, amount in sorted(by_country.items())
            )
        installs = [
            InstallsTruth(day, app_id, country, count)
            for (app_id, day, country), count in sorted(
                self.installs.items(), key=lambda kv: (kv[0][1], kv[0][0], kv[0][2])
            )
        ]
        cohort = [
            CohortRevenueTruth(day, app_id, offset, country, currency, amount)
            for (day, app_id, offset, country, currency), amount in sorted(self.cohort.items())
        ]
        users: dict[str, set[str]] = {p.project_id: set() for p in self.identity.projects}
        for e in self.events:
            if e["app_user_id"]:
                users[e["_project_id"]].add(e["app_user_id"])
        paying = [
            PayingUsersTruth(project, len(keys), self.attributed[project])
            for project, keys in sorted(users.items())
        ]
        return KnownTruths(
            self.identity.seed,
            tuple(spend),
            tuple(installs),
            tuple(cohort),
            tuple(paying),
            (self.start, self.end),
            self._stories(),
        )


def _utcnow() -> datetime:
    return datetime.now(UTC)


def build_world(
    seed: int = DEFAULT_SEED,
    *,
    end: date | None = None,
    months: int = DEFAULT_MONTHS,
    projects_count: int = DEFAULT_PROJECTS,
    clock: Callable[[], datetime] = _utcnow,
) -> DemoWorld:
    """The whole demo world in memory: pulls in pull order and the known truths. Pure and deterministic.

    The window ends on ``end`` (inclusive), by default yesterday in UTC from ``clock``, and covers ``months``
    calendar months (``mia.demo.window``). ``projects_count`` scales the world (two apps per project) for
    ``perf:bench``; the default is the demo set.
    """
    last = default_end(clock()) if end is None else end
    return _World(build_identity(seed, projects_count=projects_count), last, months).build()


def _writer_for(lake: Path, pull: DemoPull) -> LakeWriter:
    """A lake writer whose clock and pull id are the pull's own, so the lake is deterministic."""

    def clock() -> datetime:
        return pull.pulled_at

    def new_id() -> str:
        return pull.pull_id

    return LakeWriter(lake, clock=clock, new_id=new_id)


def write_pulls(lake: Path, pulls: Iterable[DemoPull]) -> tuple[list[PullRecord], int]:
    """Write the pulls through the lake writer; a pull already in the lake is skipped (idempotent)."""
    present = {r.pull_id for r in LakeWriter(lake).pulls()}
    written: list[PullRecord] = []
    skipped = 0
    for pull in pulls:
        if pull.pull_id in present:
            skipped += 1
            continue
        written.append(_writer_for(lake, pull).write_pull(pull.meta, pull.schema, [pull.batch()]))
    return written, skipped


def register_projects(store: ProjectStore, world: DemoWorld) -> int:
    """Projects, connections, bindings and apps of the demo world in ``state.sqlite``; existing rows are kept.

    Campaign bindings are ``auto``: they follow the source-reported promoted app (V-07); campaigns that
    promote no app stay unassigned.
    """
    identity = world.identity
    snapshot = store.snapshot()
    have_projects = {p.project_id for p in snapshot.projects}
    have_connections = {c.connection_id for c in snapshot.connections}
    have_bindings = {
        (b.project_id, b.connection_id, b.selector_type, b.selector_value) for b in snapshot.bindings
    }
    # a campaign the user has re-bound since keeps the user's choice
    have_bindings |= {
        ("*", b.connection_id, b.selector_type, b.selector_value)
        for b in snapshot.bindings
        if b.selector_type == "campaign"
    }
    created_projects: list[str] = []
    for p in identity.projects:
        if p.project_id not in have_projects:
            store.create_project(
                p.name,
                project_id=p.project_id,
                aliases=p.aliases,
                reporting_currency_hint=p.reporting_currency_hint,
            )
            created_projects.append(p.project_id)
    created = len(created_projects)
    # P21 review r1: the demo reads of the setup principal reach only these (an existing project never)
    mark_demo_projects(store.engine, created_projects)
    connections: list[tuple[str, str, str, str, str | None]] = [
        (c.connection_id, c.source, "account", c.display_name, None) for c in identity.connections
    ]
    connections += [
        (s.connection_id, s.source, "account", demo_account_name(s.source), None)
        for s in world.store_accounts
    ]
    project_names = {p.project_id: p.name for p in identity.projects}
    connections += [
        (
            f"conn-revenuecat-{pid.removeprefix('prj-')}",
            REVENUE_SOURCE,
            "project",
            demo_project_connection_name(REVENUE_SOURCE, project_names[pid]),
            pid,
        )
        for pid in sorted(world.rc_projects)
    ]
    made: list[str] = []
    for cid, source, level, name, owner in connections:
        if cid not in have_connections:
            store.add_connection(cid, source=source, level=level, display_name=name, owner_project_id=owner)
            made.append(cid)
    # P21.04: the demo marker; only connections this call created (an existing one is never marked)
    mark_demo_connections(store.engine, made)
    # the lake accounts each demo connection's pulls write, as the pull handler records them for real pulls
    # (``connection_lake_accounts``): a project's sync_status counts only its own accounts (P11.47, U-09)
    owners = {(a.source, a.account_id): a.connection_id for a in identity.ad_accounts}
    owners |= {(s.source, s.account_id): s.connection_id for s in world.store_accounts}
    owners |= {
        (REVENUE_SOURCE, rc_id): f"conn-revenuecat-{pid.removeprefix('prj-')}"
        for pid, rc_id in world.rc_projects.items()
    }
    by_source: dict[str, list[str]] = defaultdict(list)
    for cid, source, *_ in connections:
        by_source[source].append(cid)
    for source, account_id in sorted({(p.meta.source, p.meta.account_id) for p in world.pulls}):
        owner = owners.get((source, account_id))
        if owner is None and len(by_source.get(source, ())) == 1:
            owner = by_source[source][0]
        if owner is not None:
            record_lake_account(store.engine, owner, source, account_id)

    by_key = identity.apps_by_source_key()
    bindings = [(b.project_id, b.connection_id, b.selector_type, b.selector_value) for b in identity.bindings]
    bindings += [
        (by_key[(c.source, c.promoted_key)].project_id, f"conn-{c.source}", "campaign", c.campaign_id)
        for c in identity.campaigns
        if c.promoted_key is not None
    ]
    asc, play = world.store_accounts
    for app in identity.apps:
        account = asc if app.platform == "ios" else play
        ref = app.apple_adam_id if app.platform == "ios" else app.play_package
        bindings.append((app.project_id, account.connection_id, "store_app", str(ref)))
    bindings += [
        (pid, f"conn-revenuecat-{pid.removeprefix('prj-')}", "rc_project", rc)
        for pid, rc in sorted(world.rc_projects.items())
    ]
    for project_id, connection_id, selector_type, value in bindings:
        if (
            not {
                (project_id, connection_id, selector_type, value),
                ("*", connection_id, selector_type, value),
            }
            & have_bindings
        ):
            store.bind(project_id, connection_id, selector_type, value, method="auto")
    # the app registry (P2.04): each demo app, picked through its store connection
    have_apps = {a.app_id for a in snapshot.apps}
    for app in identity.apps:
        if app.app_id in have_apps:
            continue
        account = asc if app.platform == "ios" else play
        store.add_app(
            app.project_id,
            app_id=app.app_id,
            platform=app.platform,
            name=app.name,
            bundle_id=app.bundle_id,
            package_name=app.play_package,
            apple_adam_id=app.apple_adam_id,
            connection_id=account.connection_id,
        )
    return created


def write_demo(
    data_dir: Path,
    store: ProjectStore,
    *,
    seed: int = DEFAULT_SEED,
    end: date | None = None,
    months: int = DEFAULT_MONTHS,
    projects_count: int = DEFAULT_PROJECTS,
    clock: Callable[[], datetime] = _utcnow,
) -> DemoResult:
    """``mia demo``: the demo pulls into ``<data>/lake``, the project model into ``state.sqlite`` and the
    known truths into ``<data>/exports/demo-known-truths.json``; the puzzle game gets its demo notes (P18.11).

    The window ends on ``end`` (default: yesterday in UTC from ``clock``); the caller that keeps the window
    fixed across loads (``mia.manage.setup.fix_demo_window``) passes the stored end."""
    world = build_world(seed, end=end, months=months, projects_count=projects_count, clock=clock)
    created = register_projects(store, world)
    seed_memory(store.engine, now=clock())  # P18.11: the puzzle game's notes
    written, skipped = write_pulls(data_dir / "lake", world.pulls)
    truths_path = data_dir / TRUTHS_FILE
    truths_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = truths_path.with_name(f".{truths_path.name}.tmp")
    tmp.write_text(dumps_known_truths(world.truths, world.identity), encoding="utf-8")
    tmp.replace(truths_path)
    return DemoResult(seed, tuple(written), skipped, truths_path, created, world.start, world.end)
