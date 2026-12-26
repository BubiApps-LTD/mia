# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P22.04 (G-03, G-04, G-07): spend model v2, portfolio calibration and weekly pulls.

The test plays the external evaluator (docs/product/public-readiness-demo-brand-tasks.md#p2204): the targets
are the seeded values of docs/research/public-readiness-2026-12/demo-story.md §2 (written here from the spec
and checked against the truths' ``stories.ads``), and every observed value is computed by this test from the
known truths (spend, installs, cohort revenue, the paid installs the generator drew), the raw rows of the
pulls and, for ``as_of``, the published warehouse; nothing here asks MIA to compute a rate (U-01). USD
amounts use the seeded ECB rates, the evaluator's own copy.
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia import cli
from mia.demo.generator import TRUTHS_FILE, DemoWorld, build_world
from mia.demo.identity import ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID, build_identity
from mia.demo.story import REFERENCE_END
from mia.demo.truths import KnownTruths, dumps_known_truths, loads_known_truths
from tests.eval.evaluator import FxTable

END = REFERENCE_END
TOLERANCE = Decimal("0.15")

# demo-story §2 S1: the seeded 90-day target return per puzzle-game cell (US Android: no spend)
S1_TARGETS = {
    ("ios", "US"): Decimal("1.0"),
    ("ios", "DE"): Decimal("0.9"),
    ("ios", "JP"): Decimal("0.35"),
    ("ios", "TR"): Decimal("1.2"),
    ("ios", "BR"): Decimal("1.1"),
    ("android", "BR"): Decimal("1.6"),
    ("android", "TR"): Decimal("1.2"),
    ("android", "DE"): Decimal("0.8"),
    ("android", "JP"): Decimal("0.5"),
}


@pytest.fixture(scope="module")
def world() -> DemoWorld:
    return build_world(end=END)


@pytest.fixture(scope="module")
def truths(world: DemoWorld) -> KnownTruths:
    # through the file format, as the evaluator reads it
    return loads_known_truths(dumps_known_truths(world.truths, world.identity), world.identity)


@pytest.fixture(scope="module")
def ads(truths: KnownTruths) -> dict[str, Any]:
    return dict(truths.stories["ads"])


@pytest.fixture(scope="module")
def fx(world: DemoWorld) -> FxTable:
    rates: dict[tuple[date, str], Decimal] = {}
    for pull in world.pulls:
        if pull.meta.source == "ecb_fx":
            for row in pull.rows:
                rates[(row["source_date"], row["quote"])] = row["rate"]
    return FxTable(rates)


def _d(text: str) -> date:
    return date.fromisoformat(text)


def _period(ads: dict[str, Any], name: str) -> tuple[date, date]:
    p = ads["periods"][name]
    return _d(p["from_date"]), _d(p["to_date"])


class Book:
    """The evaluator's sums over the truths: cohort revenue and spend in USD, installs, paid installs."""

    def __init__(self, world: DemoWorld, truths: KnownTruths, ads: dict[str, Any], fx: FxTable) -> None:
        self.truths, self.ads, self.fx = truths, ads, fx
        self.apps: dict[tuple[str, str], str] = {
            (a.project_id, a.platform): a.app_id for a in world.identity.apps
        }
        self.campaigns = {(c["source"], c["campaign_id"]): c for c in ads["campaigns"]}
        self.paid: dict[tuple[str, str, str, str], int] = {
            (p["period"], p["source"], p["campaign_id"], p["country"]): int(p["installs"])
            for p in ads["paid_installs"]
        }

    def revenue(self, app_id: str, country: str | None, first: date, last: date, horizon: int) -> Decimal:
        total = Decimal(0)
        for c in self.truths.cohort_revenue:
            inside = first <= c.cohort_date <= last and c.day_offset < horizon
            if c.app_id == app_id and inside and country in (None, c.country):
                total += self.fx.usd(c.amount, c.currency, c.cohort_date + timedelta(days=c.day_offset))
        return total

    def installs(self, app_id: str, country: str | None, first: date, last: date) -> int:
        return sum(
            i.count
            for i in self.truths.installs
            if i.app_id == app_id and first <= i.install_date <= last and country in (None, i.country)
        )

    def spend(self, keys: Iterable[tuple[str, str]], country: str | None, first: date, last: date) -> Decimal:
        wanted = set(keys)
        return sum(
            (
                self.fx.usd(s.amount, s.currency, s.source_date)
                for s in self.truths.spend
                if (s.source, s.campaign_id) in wanted
                and first <= s.source_date <= last
                and country in (None, s.country)
            ),
            Decimal(0),
        )

    def app_campaigns(self, app_id: str) -> list[tuple[str, str]]:
        return [k for k, c in self.campaigns.items() if c["app_id"] == app_id]

    def campaign_return(self, key: tuple[str, str], period: str) -> Decimal:
        """A campaign's cohort return: its paid installs x its cells' revenue per install / its spend."""
        c = self.campaigns[key]
        first, last = _period(self.ads, period)
        earned = Decimal(0)
        for country in c["countries"]:
            installs = self.installs(c["app_id"], country, first, last)
            rpi = self.revenue(c["app_id"], country, first, last, 90) / installs
            earned += rpi * self.paid.get((period, key[0], key[1], country), 0)
        return earned / self.spend([key], None, first, last)


@pytest.fixture(scope="module")
def book(world: DemoWorld, truths: KnownTruths, ads: dict[str, Any], fx: FxTable) -> Book:
    return Book(world, truths, ads, fx)


def _close(value: Decimal, target: Decimal, tolerance: Decimal = TOLERANCE) -> bool:
    return abs(value - target) <= target * tolerance


# --- S1: return by country and platform ---------------------------------------------------------------------


def test_s1_cohort_return_per_cell_meets_its_target(book: Book, ads: dict[str, Any]) -> None:
    seeded = {(t["platform"], t["country"]): Decimal(t["target_return"]) for t in ads["s1"]["targets"]}
    assert seeded == S1_TARGETS
    assert ads["s1"]["project_id"] == ADS_PROJECT_ID
    first, last = _period(ads, "s1")
    assert (first, last) == (date(2026, 7, 2), date(2026, 9, 30))
    got = {}
    for platform, country in S1_TARGETS:
        app = book.apps[(ADS_PROJECT_ID, platform)]
        spend = book.spend(book.app_campaigns(app), country, first, last)
        got[(platform, country)] = book.revenue(app, country, first, last, 90) / spend
    misses = {k: (round(v, 3), S1_TARGETS[k]) for k, v in got.items() if not _close(v, S1_TARGETS[k])}
    assert not misses, misses
    android = book.apps[(ADS_PROJECT_ID, "android")]
    assert book.spend(book.app_campaigns(android), "US", first, last) == 0
    assert book.installs(android, "US", first, last) > 0  # organic installs only


# --- S2: the campaign to pause ------------------------------------------------------------------------------


def test_s2_tiktok_android_campaign_returns_little_and_over_claims(
    world: DemoWorld, truths: KnownTruths, book: Book, ads: dict[str, Any]
) -> None:
    s2 = ads["s2"]
    key = (s2["source"], s2["campaign_id"])
    c = book.campaigns[key]
    assert (s2["source"], c["platform"], sorted(c["countries"])) == (
        "tiktok_ads",
        "android",
        ["DE", "JP", "TR"],
    )
    assert _d(s2["from_date"]) == date(2026, 8, 1)
    assert Decimal(s2["target_return"]) == Decimal("0.15")
    value = book.campaign_return(key, "s2")
    assert _close(value, Decimal("0.15")), value
    # claims = 3 x the installs it bought (the Play first-time-install rise), from 08-01
    first, last = _period(ads, "s2")
    claims = sum(
        s.installs_claimed or 0
        for s in truths.spend
        if (s.source, s.campaign_id) == key and first <= s.source_date <= last
    )
    paid = sum(n for (p, src, cid, _), n in book.paid.items() if (p, src, cid) == ("s2", *key))
    assert paid > 0
    assert abs(Decimal(claims) / paid - 3) <= Decimal("0.3"), (claims, paid)
    # every other puzzle-game Android campaign returns at least 0.8 over the same period
    android = book.apps[(ADS_PROJECT_ID, "android")]
    others = {k: book.campaign_return(k, "s2") for k in book.app_campaigns(android) if k != key}
    assert others
    assert all(v >= Decimal("0.8") for v in others.values()), others
    # under 2 % of the puzzle game's paying users carry $mediaSource = TikTok Ads
    customers, media = _rc_attribution(world, ADS_PROJECT_ID)
    tiktok = sum(1 for u in customers if media.get(u) == "TikTok Ads")
    assert customers
    assert Decimal(tiktok) / len(customers) < Decimal("0.02"), (tiktok, len(customers))


def _rc_attribution(world: DemoWorld, project_id: str) -> tuple[set[str], dict[str, str]]:
    rc = world.rc_projects[project_id]
    customers: set[str] = set()
    media: dict[str, str] = {}
    for p in world.pulls:
        if (p.meta.source, p.meta.account_id) != ("revenuecat", rc):
            continue
        if p.meta.stream == "customers":
            customers |= {r["customer_id"] for r in p.rows if r.get("customer_id")}
        elif p.meta.stream == "customer_attributes":
            media |= {r["customer_id"]: r["value"] for r in p.rows if r.get("name") == "$mediaSource"}
    return customers, media


# --- S3: country opportunity --------------------------------------------------------------------------------


def test_s3_us_android_earns_the_most_per_install(book: Book, ads: dict[str, Any]) -> None:
    first, last = _period(ads, "s1")
    android = book.apps[(ADS_PROJECT_ID, "android")]
    rpi = {
        country: book.revenue(android, country, first, last, 90)
        / book.installs(android, country, first, last)
        for country in ("US", "DE", "TR", "BR", "JP")
    }
    assert max(rpi, key=lambda k: rpi[k]) == "US", rpi
    rates = {(r["platform"], r["country"]): Decimal(r["purchase_rate"]) for r in ads["s3"]["purchase_rates"]}
    assert rates[("android", "US")] == rates[("ios", "US")] * Decimal("1.4")
    # no puzzle-game Android campaign targets the US
    assert all("US" not in book.campaigns[k]["countries"] for k in book.app_campaigns(android))


# --- S5: the attribution gap on Meta tr ---------------------------------------------------------------------


def test_s5_meta_tr_over_claims_and_few_payers_carry_facebook(
    world: DemoWorld, truths: KnownTruths, book: Book, ads: dict[str, Any]
) -> None:
    s5 = ads["s5"]
    key = (s5["source"], s5["campaign_id"])
    first, last = _d(s5["from_date"]), _d(s5["to_date"])
    assert (first, last) == (date(2026, 9, 1), date(2026, 9, 30))
    assert book.campaigns[key]["platform"] == "ios"
    assert sorted(book.campaigns[key]["countries"]) == ["DE", "JP", "US"]
    claims = sum(
        s.installs_claimed or 0
        for s in truths.spend
        if (s.source, s.campaign_id) == key and first <= s.source_date <= last
    )
    paid = sum(n for (p, src, cid, _), n in book.paid.items() if (p, src, cid) == ("s5", *key))
    assert abs(Decimal(claims) / paid - Decimal("2.4")) <= Decimal("0.2"), (claims, paid)
    # aem runs 15 % over skan (the final pull's rows of the campaign's September days)
    latest: dict[tuple[date, str], tuple[datetime, int]] = {}
    for p in world.pulls:
        if (p.meta.stream, p.meta.account_id) != (
            "conversions_daily",
            s5["account_id"],
        ) or not p.meta.complete:
            continue
        for r in p.rows:
            if r["campaign_id"] == key[1] and first <= r["source_date"] <= last:
                k = (r["source_date"], r["measurement_product"])
                if k not in latest or latest[k][0] <= p.pulled_at:
                    latest[k] = (p.pulled_at, r["value_count"])
    by_product: dict[str, int] = defaultdict(int)
    for (_, product), (_, n) in latest.items():
        by_product[product] += n
    assert abs(Decimal(by_product["aem"]) / by_product["skan"] - Decimal("1.15")) <= Decimal("0.03"), (
        by_product
    )
    # 8 % of the habit app's new iOS payers in DE, JP and US in September carry Facebook Ads
    rc = world.rc_projects[REFUND_PROJECT_ID]
    events = sorted(
        (
            r
            for p in world.pulls
            if (p.meta.source, p.meta.stream, p.meta.account_id) == ("revenuecat", "events", rc)
            for r in p.rows
            if r["app_user_id"]
        ),
        key=lambda r: (r["occurred_at"], r["event_id"]),
    )
    firsts: dict[str, dict[str, Any]] = {}
    for e in events:
        firsts.setdefault(e["app_user_id"], e)
    new = {
        u
        for u, e in firsts.items()
        if e["store"] == "app_store"
        and e["country"] in {"DE", "JP", "US"}
        and first <= e["source_date"] <= last
    }
    _, media = _rc_attribution(world, REFUND_PROJECT_ID)
    share = Decimal(sum(1 for u in new if media.get(u) == "Facebook Ads")) / len(new)
    assert len(new) > 50
    assert abs(share - Decimal("0.08")) <= Decimal("0.02"), (share, len(new))


# --- G-04: portfolio calibration ----------------------------------------------------------------------------


def test_g04_three_apps_earn_alike_until_the_release_then_the_recipe_app_falls_behind(
    book: Book, ads: dict[str, Any]
) -> None:
    cal = ads["calibration"]
    horizon = int(cal["horizon_days"])
    assert horizon == 30

    def per_install(project: str, first: date, last: date) -> Decimal:
        apps = [book.apps[(project, p)] for p in ("ios", "android")]
        revenue = sum((book.revenue(a, None, first, last, horizon) for a in apps), Decimal(0))
        return revenue / sum(book.installs(a, None, first, last) for a in apps)

    before = (_d(cal["before_from_date"]), _d(cal["before_to_date"]))
    after = (_d(cal["after_from_date"]), _d(cal["after_to_date"]))
    assert before[1] < date(2026, 8, 18) <= date(2026, 8, 21) <= after[0]
    assert after[1] + timedelta(days=horizon - 1) <= END  # every cohort has its 30 days inside the window
    projects = (ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID)
    early = {p: per_install(p, *before) for p in projects}
    assert max(early.values()) <= min(early.values()) * Decimal("1.10"), early
    late = {p: per_install(p, *after) for p in projects}
    others = (late[ADS_PROJECT_ID] + late[REFUND_PROJECT_ID]) / 2
    assert late[STORY_PROJECT_ID] <= others * Decimal("0.80"), late


# --- G-07: weekly pulls, the restatement and the spend step -------------------------------------------------


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory: pytest.TempPathFactory) -> Iterator[duckdb.DuckDBPyConnection]:
    folder: Path = tmp_path_factory.mktemp("demo-spend")
    assert cli.main(["demo", "--data-dir", str(folder), "--end", END.isoformat()]) == 0
    assert cli.main(["rebuild-warehouse", "--data-dir", str(folder)]) == 0
    assert (folder / TRUTHS_FILE).is_file()
    db = duckdb.connect(str(folder / "mia.duckdb"), read_only=True)
    try:
        yield db
    finally:
        db.close()


def test_g07_weekly_pulls_land_in_the_final_month(world: DemoWorld, ads: dict[str, Any]) -> None:
    weekly = [_d(d) for d in ads["weekly"]["pull_date"]]
    assert weekly == [date(2026, 9, 8), date(2026, 9, 15), date(2026, 9, 22), date(2026, 9, 29)]
    pulled = defaultdict(set)
    for p in world.pulls:
        pulled[(p.meta.source, p.meta.stream, p.meta.account_id)].add(p.pulled_at.date())
    ids = build_identity()
    for account in ids.ad_accounts:
        assert set(weekly) <= pulled[(account.source, "campaign_country_daily", account.account_id)]
    for source in ("app_store_connect", "google_play"):
        days = {
            d
            for (src, stream, _), v in pulled.items()
            if (src, stream) == (source, "installs_daily")
            for d in v
        }
        assert set(weekly) <= days
    for project, rc in world.rc_projects.items():
        assert set(weekly) <= pulled[("revenuecat", "events", rc)], project
    # every pull time stays inside the run's clock: the day after the window, 00:00 UTC at the latest
    assert max(p.pulled_at for p in world.pulls) <= datetime(2026, 10, 1, tzinfo=UTC)


def test_g07_as_of_shows_the_meta_tr_restatement_and_nothing_before_september_changes(
    warehouse: duckdb.DuckDBPyConnection, ads: dict[str, Any]
) -> None:
    r = ads["restatement"]
    first, last, by = _d(r["from_date"]), _d(r["to_date"]), _d(r["restated_by_date"])
    assert (first, last, by) == (date(2026, 9, 14), date(2026, 9, 20), date(2026, 9, 29))
    # an instant after the last weekly pull before the restating one: what the agent saw last week
    before = max(d for d in (_d(x) for x in ads["weekly"]["pull_date"]) if d < by)
    instant = f"{before + timedelta(days=1)}T00:00:00"
    table = "ad_perf_campaign_country_daily"

    def sums(relation: str) -> tuple[Decimal, int]:
        row = warehouse.execute(
            f"SELECT sum(spend), sum(installs_reported) FROM {relation}"  # noqa: S608 - fixed names
            " WHERE platform = $1 AND account_id = $2 AND source_date BETWEEN $3 AND $4",
            [r["source"], r["account_id"], first, last],
        ).fetchone()
        assert row is not None
        return Decimal(row[0]), int(row[1])

    now_spend, now_claims = sums(f"core.{table}")
    then_spend, then_claims = sums(f"core_as_of.{table}(TIMESTAMPTZ '{instant}+00')")
    assert abs(now_spend / then_spend - Decimal("1.05")) <= Decimal("0.0005"), (now_spend, then_spend)
    assert abs(Decimal(now_claims) / then_claims - Decimal("0.88")) <= Decimal("0.01"), (
        now_claims,
        then_claims,
    )
    # for every day before September the two answers are equal, row by row, on every account
    month = date(2026, 9, 1)
    now = f"FROM core.{table} WHERE source_date < $1"
    then = f"FROM core_as_of.{table}(TIMESTAMPTZ '{instant}+00') WHERE source_date < $1"
    diff = warehouse.execute(
        f"SELECT (SELECT count(*) FROM ({now} EXCEPT ALL {then}))"  # noqa: S608 - fixed names
        f" + (SELECT count(*) FROM ({then} EXCEPT ALL {now}))",
        [month],
    ).fetchone()
    assert diff == (0,)


def test_g07_habit_tiktok_android_spend_doubles(truths: KnownTruths, ads: dict[str, Any]) -> None:
    step = ads["spend_step"]
    assert step["project_id"] == REFUND_PROJECT_ID
    since = _d(step["from_date"])
    assert since == date(2026, 9, 22)
    daily: dict[date, Decimal] = defaultdict(Decimal)
    for s in truths.spend:
        if (s.source, s.campaign_id) == (step["source"], step["campaign_id"]):
            daily[s.source_date] += s.amount  # one account, one currency (USD)
    after = [daily[d] for d in daily if d >= since]
    week = [daily[d] for d in daily if since - timedelta(days=7) <= d < since]
    ratio = (sum(after, Decimal(0)) / len(after)) / (sum(week, Decimal(0)) / len(week))
    assert abs(ratio - 2) <= Decimal("0.2"), ratio


def test_g07_habit_tiktok_android_installs_rise_about_10_percent(
    truths: KnownTruths, ads: dict[str, Any]
) -> None:
    # demo-story §2 S6: "spend doubled from Sep 22 while installs rose about 10 %"; the campaign's own install
    # claims are what an agent reads, so in the week before the step and from it they are its bought installs
    step = ads["spend_step"]
    since = _d(step["from_date"])
    daily: dict[date, int] = defaultdict(int)
    for s in truths.spend:
        if (s.source, s.campaign_id) == (step["source"], step["campaign_id"]):
            daily[s.source_date] += s.installs_claimed or 0
    after = [daily[d] for d in daily if since <= d <= since + timedelta(days=6)]
    week = [daily[d] for d in daily if since - timedelta(days=7) <= d < since]
    ratio = Decimal(sum(after) * len(week)) / (sum(week) * len(after))
    # 21 draws a side (3 countries x 7 days) of 4…6 and 5…6 installs: the realised rise is 10 % ± about 4.5
    # points (one standard deviation); the band keeps flat installs (1.0) and a doubling out
    assert abs(ratio - Decimal("1.1")) <= Decimal("0.08"), ratio


# --- J-37 and the malformed / boundary cases ----------------------------------------------------------------


def test_last_seven_days_hold_spend_purchases_and_refunds_for_every_app(world: DemoWorld, book: Book) -> None:
    last_week = (END - timedelta(days=6), END)
    for project in (ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID):
        apps = {book.apps[(project, p)] for p in ("ios", "android")}
        keys = [k for a in apps for k in book.app_campaigns(a)]
        assert book.spend(keys, None, *last_week) > 0, project
        moved = [
            c.amount
            for c in book.truths.cohort_revenue
            if c.app_id in apps
            and last_week[0] <= c.cohort_date + timedelta(days=c.day_offset) <= last_week[1]
        ]
        assert any(a > 0 for a in moved), project
        assert any(a < 0 for a in moved), project  # refunds


def test_spend_rows_are_well_formed(world: DemoWorld, truths: KnownTruths, ads: dict[str, Any]) -> None:
    currency = {(a.source, a.account_id): a.currency for a in world.identity.ad_accounts}
    for s in truths.spend:
        assert s.amount is not None, s
        assert s.amount >= 0, s
        assert s.currency == currency[(s.source, s.account_id)], s
    assert any(s.amount == 0 for s in truths.spend)
    # zero paid installs, zero spend (not noise): the S2 campaign claims exactly 3 x its paid installs
    s2 = ads["s2"]
    rows = [
        s
        for s in truths.spend
        if (s.source, s.campaign_id) == (s2["source"], s2["campaign_id"])
        and s.source_date >= _d(s2["from_date"])
    ]
    zero = [s for s in rows if s.installs_claimed == 0]
    assert zero
    assert all(s.amount == 0 for s in zero)
    assert all(s.amount > 0 for s in rows if s.installs_claimed)
    # the raw rows carry the same spend: no NULL, never negative
    for p in world.pulls:
        if p.meta.stream == "campaign_country_daily" and p.meta.complete:
            assert all(r["spend"] is not None and r["spend"] >= 0 for r in p.rows)


def test_stories_ads_is_deterministic(world: DemoWorld) -> None:
    again = build_world(end=END)
    assert again.truths.stories["ads"] == world.truths.stories["ads"]
    assert again.truths.spend == world.truths.spend
