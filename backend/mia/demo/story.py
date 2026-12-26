# SPDX-License-Identifier: AGPL-3.0-only

"""The demo story's seeded parameters (P22.02, ADR-0059): the calendar, the version schedule and the rates.

Every value here is a **seeded input** the generator draws from, never an output MIA computes (U-01,
ADR-0002). The source of each table is ``docs/research/public-readiness-2026-12/demo-story.md`` §1.2 (the
recipe app) and §2 S4 (the habit app's refund spike); the task spec is
``docs/product/public-readiness-demo-brand-tasks.md#p2202``.

**Dates.** Every date below is written for the reference window that ends on 2026-09-30. For another end
date every story date moves by ``shift = 7 x floor((end - 2026-09-30).days / 7)`` days, so weekdays hold
(``calendar``). A window that starts after the first story date writes no story (``story_calendar`` returns
``None``) and the known truths record ``stories: {}``.

**Sampling.** The generator draws each per-install decision with a ``Sampler``: systematic sampling with a
seeded random start, so every install has exactly the seeded probability and a period's realised share stays
within one unit of the seeded rate (a day's 20 % rollout share is near 20 %, not 20 % ± a binomial spread).
"""

import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Final

REFERENCE_END: Final = date(2026, 9, 30)
"""The window end the research tables are written for (``--end 2026-09-30``)."""

OLDER_VERSION: Final = "older"
"""The label of every recipe-app version before 4.10.0 (demo-story §1.2, "… to 2026-05-10: older")."""

# demo-story §1.2 "Which version each install gets": (version, first install day) per platform.
_VERSIONS: Final = {
    "ios": (
        ("4.10.0", date(2026, 5, 11)),
        ("4.11.2", date(2026, 7, 6)),
        ("4.12.0", date(2026, 8, 17)),
        ("4.12.1", date(2026, 9, 11)),
    ),
    "android": (
        ("4.10.0", date(2026, 5, 12)),
        ("4.11.2", date(2026, 7, 7)),
        ("4.12.0", date(2026, 8, 21)),
        ("4.12.1", date(2026, 9, 10)),
    ),
}
# demo-story §1.2: Android 2026-08-18…20 gets 4.12.0 with p = 0.20, else 4.11.2 (the staged Play rollout).
_ROLLOUT_FROM: Final = date(2026, 8, 18)
ROLLOUT_VERSION: Final = "4.12.0"
ROLLOUT_SHARE: Final = Decimal("0.20")
# demo-story §2 S4: the habit app's current offering changes from `default` to `annual_first` on 2026-09-01.
_OFFERING_CHANGE: Final = date(2026, 9, 1)

# demo-story §1.2 "RevenueCat lifecycle events" (recipe app only). Rates are decimal strings in the truths.
RECIPE_RATES: Final[dict[str, dict[str, Decimal]]] = {
    "ios": {
        "trial_start_rate": Decimal("0.100"),
        "monthly_purchase_rate": Decimal("0.012"),
        "trial_convert_rate": Decimal("0.38"),
    },
    "android": {  # Android up to 4.11.2
        "trial_start_rate": Decimal("0.070"),
        "monthly_purchase_rate": Decimal("0.009"),
        "trial_convert_rate": Decimal("0.36"),
    },
    "android_4_12": {  # Android 4.12.0 / 4.12.1: only users who tap the annual card first start a trial
        "trial_start_rate": Decimal("0.020"),
        "monthly_purchase_rate": Decimal("0.009"),
        "trial_convert_rate": Decimal("0.36"),
    },
}
RECIPE_COMMON: Final[dict[str, Decimal]] = {
    "monthly_churn_rate": Decimal("0.30"),
    "annual_refund_rate": Decimal("0.04"),
    "monthly_refund_rate": Decimal("0.03"),
    "missing_user_rate": Decimal("0.03"),
}
TRIAL_DAYS: Final = 7
"""``trial_convert`` (or ``expiration``) lies exactly this many days after its ``trial_start``."""
CANCEL_DAYS: Final = (1, 6)
"""A trial that does not convert is cancelled 1…6 days after its start (whole days)."""
FIRST_MOMENT_SECONDS: Final = (120, 3 * 3600)
"""The first purchase moment is the install time plus 2 minutes to 3 hours."""
MONTHLY_DAYS: Final = 30
ANNUAL_REFUND_DAYS: Final = (3, 60)
MONTHLY_REFUND_DAYS: Final = (30, 120)

# demo-story §1.2 "Products": prices per country, money as Decimal (V-04).
RECIPE_PRICES: Final[dict[str, dict[str, tuple[Decimal, str]]]] = {
    "annual": {
        "US": (Decimal("29.99"), "USD"),
        "DE": (Decimal("29.99"), "EUR"),
        "TR": (Decimal("799.99"), "TRY"),
        "BR": (Decimal("119.90"), "BRL"),
        "JP": (Decimal("4500"), "JPY"),
    },
    "monthly": {
        "US": (Decimal("4.99"), "USD"),
        "DE": (Decimal("4.99"), "EUR"),
        "TR": (Decimal("129.99"), "TRY"),
        "BR": (Decimal("19.90"), "BRL"),
        "JP": (Decimal("700"), "JPY"),
    },
}
# demo-story §2 S4: the habit app's annual product.
HABIT_ANNUAL_PRICES: Final[dict[str, tuple[Decimal, str]]] = {
    "US": (Decimal("39.99"), "USD"),
    "DE": (Decimal("39.99"), "EUR"),
    "TR": (Decimal("1199.99"), "TRY"),
    "BR": (Decimal("179.90"), "BRL"),
    "JP": (Decimal("5800"), "JPY"),
}
REFUND_RATES: Final[dict[str, Decimal]] = {
    "annual_share_before": Decimal("0.10"),
    "annual_share_after": Decimal("0.45"),
    "refund_rate_before": Decimal("0.03"),
    # "18 %, mostly US and DE": US and DE refund at 25 %, the other countries at 8 % (about 18 % overall
    # at the demo's country mix of US 1.0, DE 0.6, TR 0.5, BR 0.4, JP 0.2)
    "refund_rate_after_us_de": Decimal("0.25"),
    "refund_rate_after_other": Decimal("0.08"),
}
REFUND_DAYS: Final = (1, 10)
"""An annual habit-app purchase is refunded 1…10 days after it (both before and after the change)."""
REFUND_HEAVY_COUNTRIES: Final = frozenset({"US", "DE"})

BASE_PLANS: Final = {"annual": "annual-p1y", "monthly": "monthly-p1m"}
DURATIONS: Final = {"annual": "P1Y", "monthly": "P1M"}
STORES: Final = ("app_store", "play_store")


def store_identifier(prefix: str, plan: str, store: str) -> str:
    """The store's product identifier as RevenueCat reports it: the App Store's ``<prefix>_<plan>``, and
    Google Play's ``<subscription id>:<base plan id>`` (RevenueCat's own format, demo-story §1.1)."""
    base = f"{prefix}_{plan}"
    return f"{base}:{BASE_PLANS[plan]}" if store == "play_store" else base


@dataclass(frozen=True)
class StoryCalendar:
    """The story dates of one window: the reference dates moved by ``shift`` days."""

    shift: int
    versions: dict[str, tuple[tuple[str, date], ...]]
    rollout_from: date
    """Android installs from this day until 4.12.0 is complete get 4.12.0 with ``ROLLOUT_SHARE``."""
    offering_change: date

    def at(self, reference: date) -> date:
        """A reference-window story date (written for ``REFERENCE_END``) moved onto this window."""
        return reference + timedelta(days=self.shift)

    @property
    def first(self) -> date:
        """The earliest story date: a window starting later writes no story."""
        return min(day for steps in self.versions.values() for _, day in steps)

    def version(self, platform: str, day: date, rollout: "Sampler") -> str:
        """The version a new install on ``day`` gets; on a rollout day ``rollout`` draws the 20 %."""
        current = OLDER_VERSION
        for version, since in self.versions[platform]:
            if day >= since:
                current = version
        if platform == "android" and current == "4.11.2" and day >= self.rollout_from:
            return ROLLOUT_VERSION if rollout.draw(ROLLOUT_SHARE) else current
        return current


def shift_days(end: date) -> int:
    """``7 x floor((end - 2026-09-30).days / 7)``: whole weeks, so the weekdays of the story hold."""
    return 7 * ((end - REFERENCE_END).days // 7)


def calendar(end: date) -> StoryCalendar:
    """The story dates for a window that ends on ``end``."""
    shift = timedelta(days=shift_days(end))
    return StoryCalendar(
        shift=shift.days,
        versions={p: tuple((v, d + shift) for v, d in steps) for p, steps in _VERSIONS.items()},
        rollout_from=_ROLLOUT_FROM + shift,
        offering_change=_OFFERING_CHANGE + shift,
    )


def story_calendar(start: date, end: date) -> StoryCalendar | None:
    """The calendar of a window, or ``None`` when the window starts after the first story date."""
    cal = calendar(end)
    return cal if cal.first >= start else None


def recipe_rates(platform: str, version: str) -> dict[str, Decimal]:
    """The seeded lifecycle rates of an install on ``platform`` with ``version``."""
    if platform == "ios":
        return RECIPE_RATES["ios"]
    return RECIPE_RATES["android_4_12" if version.startswith("4.12.") else "android"]


class Sampler:
    """Systematic sampling with a seeded random start: ``draw(p)`` is true with probability ``p`` per call,
    and over ``n`` calls with the same ``p`` it is true ``n x p`` times give or take one."""

    def __init__(self, rng: random.Random) -> None:
        self._acc = Decimal(str(round(rng.random(), 9)))

    def draw(self, p: Decimal) -> bool:
        self._acc += p
        if self._acc >= 1:
            self._acc -= 1
            return True
        return False


# --- P22.03: store releases (G-05) and GA4 events_daily (G-02) ---------------------------------------------


@dataclass(frozen=True)
class Release:
    """One version of a demo app as the stores show it (reference dates, demo-story §1.2 and §2 S6).

    ``commit_day`` is the day of the repository's "release:" commit: the App Store build is uploaded that
    day and Google Play lists the version on its ``internal`` track. ``ios_live``/``android_live`` are the
    days the App Store first shows the build ``READY_FOR_SALE`` and Google Play's ``production`` track
    first lists the release as ``completed`` (``None``: that platform never gets the version).
    """

    version: str
    build: str
    """The App Store build number."""
    version_code: str
    """The Google Play version code."""
    commit_day: date
    ios_live: date | None
    android_live: date | None


RECIPE: Final = "recipe"
HABIT: Final = "habit"
PUZZLE: Final = "puzzle"

# demo-story §1.2 "Store builds and releases" (the recipe app); the live days equal the version schedule's
# first install days (``_VERSIONS``). §2 S6: the habit app's iOS 3.8.0 is first seen READY_FOR_SALE on
# 2026-09-24; its Android app stays on 3.7.1, so "last week" holds one store change. The other apps get four
# versions a year (task spec P22.03); their dates are seeded inputs, not research figures.
RELEASES: Final[dict[str, tuple[Release, ...]]] = {
    RECIPE: (
        Release("4.10.0", "52", "41000", date(2026, 5, 8), date(2026, 5, 11), date(2026, 5, 12)),
        Release("4.11.2", "55", "41102", date(2026, 7, 2), date(2026, 7, 6), date(2026, 7, 7)),
        Release("4.12.0", "58", "41200", date(2026, 8, 13), date(2026, 8, 17), date(2026, 8, 21)),
        Release("4.12.1", "59", "41201", date(2026, 9, 9), date(2026, 9, 11), date(2026, 9, 10)),
    ),
    HABIT: (
        Release("3.5.0", "118", "30500", date(2025, 12, 2), date(2025, 12, 4), date(2025, 12, 5)),
        Release("3.6.0", "124", "30600", date(2026, 3, 10), date(2026, 3, 12), date(2026, 3, 13)),
        Release("3.7.0", "131", "30700", date(2026, 6, 16), date(2026, 6, 18), date(2026, 6, 19)),
        Release("3.7.1", "133", "30701", date(2026, 8, 25), None, date(2026, 8, 27)),
        Release("3.8.0", "137", "30800", date(2026, 9, 21), date(2026, 9, 24), None),
    ),
    PUZZLE: (
        Release("2.3.0", "211", "20300", date(2025, 11, 18), date(2025, 11, 20), date(2025, 11, 21)),
        Release("2.4.0", "219", "20400", date(2026, 2, 10), date(2026, 2, 12), date(2026, 2, 13)),
        Release("2.5.0", "226", "20500", date(2026, 5, 5), date(2026, 5, 7), date(2026, 5, 8)),
        Release("2.6.0", "232", "20600", date(2026, 8, 4), date(2026, 8, 6), date(2026, 8, 7)),
    ),
}
"""Every demo app's versions in the window, by story role (the generator maps a role to its project)."""
RELEASE_HOUR: Final = 6
"""Store snapshots are pulled at 06:00 UTC on each day something changed: the "first seen" time."""
UPLOAD_HOUR: Final = 3
"""An App Store build is uploaded at 03:00 UTC on its commit day, before that day's snapshot."""

# demo-story §1.2 "GA4 events_daily": seeded per-user ratios (inputs, never outputs, U-01).
GA4_TZ: Final = "Europe/Istanbul"
GA4_FIRST_OPEN_RATE: Final = Decimal("0.93")
"""``first_open`` users per store first-time install (GA4 misses some: consent, opt-out)."""
GA4_PAYWALL_VIEW_RATE: Final = Decimal("0.82")
"""``paywall_view`` users per ``first_open`` user."""
GA4_RETURNING_SHARE: Final = Decimal("0.12")
"""Extra ``paywall_view`` users from returning users, per new viewer of the platform's day."""
GA4_MIGRATION: Final = ((3, Decimal("0.40")), (7, Decimal("0.70")), (14, Decimal("0.90")))
"""Returning users move to a new version over days: before day 3 40 %, before day 7 70 %, before day 14 90 %
of them are on it, from day 14 all."""
GA4_CTA_TAP_RATE: Final = {"ios": Decimal("0.20"), "android": Decimal("0.15")}
"""``paywall_cta_tap`` users per ``paywall_view`` user, every version."""
GA4_PURCHASE_START_RATE: Final = {
    "ios": Decimal("0.85"),
    "android": Decimal("0.82"),
    "android_4_12": Decimal("0.30"),
}
"""``purchase_start`` users per ``paywall_cta_tap`` user (Android 4.12.x: the paywall's broken selection)."""
GA4_EVENTS_PER_USER: Final = Decimal("1.15")
GA4_TAPS_PER_USER_4_12: Final = Decimal("2.6")
"""``eventCount / totalUsers`` of ``paywall_cta_tap`` on Android 4.12.x (users tap again and again)."""
GA4_EVENTS: Final = ("first_open", "paywall_view", "paywall_cta_tap", "purchase_start")


def ga4_group(platform: str, version: str) -> str:
    """The rate group of a platform and app version: ``ios``, ``android`` or ``android_4_12``."""
    if platform == "ios":
        return "ios"
    return "android_4_12" if version.startswith("4.12.") else "android"


def migrated_share(days_since: int) -> Decimal:
    """The share of returning users on a version released ``days_since`` days ago (``GA4_MIGRATION``)."""
    for before, share in GA4_MIGRATION:
        if days_since < before:
            return share
    return Decimal(1)


# --- P22.04: spend model v2 (G-03), portfolio calibration (G-04) and weekly pulls (G-07) --------------------
#
# Spend per campaign x country x day = paid installs x the seeded cost per install of the campaign's app,
# network, platform and country x a noise factor U(0.85, 1.15) from the stream ``mia-demo-spend``. A campaign
# with no paid installs on a day spends nothing. The cost is a seeded input derived by hand (demo-story §2,
# docs/connectors/testing.md "Spend model v2"):
#
#     cost per install (USD) = expected revenue per install of the cell / the campaign's target return
#
# where the expected revenue per install (``REVENUE_PER_INSTALL``) is what the seeded purchase rates, prices,
# renewal, refund and trial lags of the cell's app give a cohort installed in the S1 window by the window end
# (the cohort's 90-day revenue in USD at the seeded FX start rates), and the campaign targets
# (``CAMPAIGN_TARGET``) are chosen so that every S1 cell lands on its seeded target return (``S1_TARGETS``)
# given the cell's organic installs. MIA computes none of this (U-01): the generator multiplies seeded inputs,
# the agent divides the rows it reads.

S1_FROM: Final = date(2026, 7, 2)
"""Story S1 (the puzzle game's return by country and platform) covers 2026-07-02 to the window end."""
S2_FROM: Final = date(2026, 8, 1)
"""Story S2: the puzzle game's TikTok Android campaign targets ``S2_TARGET`` from this day."""
S5_MONTH: Final = (date(2026, 9, 1), date(2026, 9, 30))
"""Story S5: the month in which the habit app's Meta ``tr`` iOS campaign over-claims."""
CALIBRATION_BEFORE: Final = (date(2026, 7, 2), date(2026, 8, 17))
"""G-04: install days whose 30-day revenue per install the three apps share (within ``CALIBRATION_BAND``)."""
CALIBRATION_AFTER: Final = (date(2026, 8, 21), date(2026, 8, 31))
"""G-04: install days (with 30 days inside the window) in which the recipe app falls behind."""
CALIBRATION_DAYS: Final = 30
CALIBRATION_BAND: Final = Decimal("0.10")
CALIBRATION_GAP: Final = Decimal("0.20")

COUNTRIES: Final = ("US", "DE", "TR", "BR", "JP")

# The countries each app campaign targets: (story role, network, platform) -> countries. A seeded table, so
# the stories hold for any seed (demo-story §2: no puzzle-game Android campaign targets the US, its TikTok
# Android campaign targets DE, JP and TR, Google Ads "android us" BR, DE and TR, and the habit app's Meta
# ``tr`` iOS campaign DE, JP and US). A scaled ``perf:bench`` project uses its role's row.
CAMPAIGN_COUNTRIES: Final[dict[tuple[str, str, str], tuple[str, ...]]] = {
    (PUZZLE, "apple_ads", "ios"): ("DE", "JP", "US"),
    (PUZZLE, "google_ads", "ios"): ("BR", "JP", "US"),
    (PUZZLE, "meta_ads", "ios"): ("BR", "JP", "TR"),
    (PUZZLE, "tiktok_ads", "ios"): ("BR", "DE", "TR"),
    (PUZZLE, "google_ads", "android"): ("BR", "DE", "TR"),
    (PUZZLE, "meta_ads", "android"): ("BR", "JP", "TR"),
    (PUZZLE, "tiktok_ads", "android"): ("DE", "JP", "TR"),
    (HABIT, "apple_ads", "ios"): ("BR", "DE", "US"),
    (HABIT, "google_ads", "ios"): ("JP", "TR", "US"),
    (HABIT, "google_ads", "android"): ("BR", "DE", "US"),
    (HABIT, "meta_ads", "ios"): ("DE", "JP", "US"),
    (HABIT, "meta_ads", "android"): ("DE", "TR", "US"),
    (HABIT, "tiktok_ads", "ios"): ("BR", "JP", "TR"),
    (HABIT, "tiktok_ads", "android"): ("BR", "JP", "TR"),
    (RECIPE, "apple_ads", "ios"): ("DE", "TR", "US"),
    (RECIPE, "google_ads", "ios"): ("BR", "DE", "TR"),
    (RECIPE, "google_ads", "android"): ("BR", "DE", "TR"),
    (RECIPE, "meta_ads", "ios"): ("JP", "TR", "US"),
    (RECIPE, "meta_ads", "android"): ("BR", "TR", "US"),
}
PAID_INSTALLS: Final = (0, 12)
"""Paid installs per campaign, country and day: a uniform whole number in this range (main stream)."""
PAID_INSTALLS_BY_CELL: Final[dict[tuple[str, str, str, str], tuple[int, int]]] = {
    # the puzzle game's TikTok Android campaign buys few installs, so its cells keep their S1 targets
    (PUZZLE, "tiktok_ads", "android", "DE"): (0, 10),
    (PUZZLE, "tiktok_ads", "android", "JP"): (0, 14),
    (PUZZLE, "tiktok_ads", "android", "TR"): (0, 4),
    # S6: a steady campaign whose spend doubles from ``SPEND_STEP_FROM`` while its installs rise about 10 %
    (HABIT, "tiktok_ads", "android", "BR"): (4, 6),
    (HABIT, "tiktok_ads", "android", "JP"): (4, 6),
    (HABIT, "tiktok_ads", "android", "TR"): (4, 6),
}
SPEND_STEP_FROM: Final = date(2026, 9, 22)
SPEND_STEP: Final = (HABIT, "tiktok_ads", "android")
SPEND_STEP_PAID: Final = (5, 6)
"""From ``SPEND_STEP_FROM`` the stepped campaign buys 5…6 installs a day per country (mean 5.5, +10 %) ..."""
SPEND_STEP_COST_FACTOR: Final = Decimal("1.82")
"""... at 1.82 x its cost per install, so its daily spend doubles (1.1 x 1.82 = 2.0)."""
SPEND_STEP_OWN_DAYS: Final = 7
"""From this many days before ``SPEND_STEP_FROM`` the stepped campaign claims exactly its bought installs (no
organic overlap), so its claims rise about 10 % at the step while its spend doubles (S6)."""
SPEND_NOISE: Final = (Decimal("0.85"), Decimal("1.15"))
WEBSITE_DAILY_USD: Final = Decimal(40)
"""A website-traffic campaign (no app, no installs) spends a seeded daily budget x the noise factor."""

# Story S1 (demo-story §2): the seeded 90-day target return per puzzle-game cell; US Android has no spend.
S1_TARGETS: Final[dict[tuple[str, str], Decimal]] = {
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
S2_TARGET: Final = Decimal("0.15")
S2_CAMPAIGN: Final = (PUZZLE, "tiktok_ads", "android")
S2_CLAIMS_FACTOR: Final = Decimal(3)
"""From ``S2_FROM`` the S2 campaign claims 3 x its paid installs (the Play first-time-install rise)."""
S2_OTHER_ANDROID_MIN: Final = Decimal("0.8")
"""Every other puzzle-game Android campaign returns at least this since ``S2_FROM``."""
S3_ANDROID_US_FACTOR: Final = Decimal("1.4")
"""S3: the puzzle game's US Android purchase rate is 1.4 x its US iOS rate (no campaign targets it)."""
S5_CAMPAIGN: Final = (HABIT, "meta_ads", "ios")
S5_CLAIMS_FACTOR: Final = Decimal("2.4")
"""In ``S5_MONTH`` the S5 campaign claims 2.4 x its paid installs (view-through and modelled)."""
S5_WIDER_FACTOR: Final = Decimal("1.15")
"""In ``S5_MONTH`` the Meta ``tr`` account's ``aem`` product counts 1.15 x its ``skan`` product."""
S5_ATTRIBUTED_SHARE: Final = Decimal("0.08")
"""Share of the habit app's new iOS payers in ``S5_COUNTRIES`` in ``S5_MONTH`` carrying Facebook Ads."""
S5_COUNTRIES: Final = ("DE", "JP", "US")
S2_PAYING_SHARE: Final = Decimal("0.01")
"""Share of the puzzle game's paying users that carry ``$mediaSource = TikTok Ads`` (S2: under 2 %)."""
MEDIA_SOURCES: Final = ("Apple Search Ads", "Facebook Ads", "Google Ads", "TikTok Ads")
ATTRIBUTED_SHARE: Final = Decimal("0.60")
"""Share of paying users that carry an attribution attribute at all (the rest are organic)."""

# S6 (G-07): weekly month-to-date pulls on these days, and the Meta ``tr`` account's restatement.
WEEKLY_FROM: Final = date(2026, 9, 1)
"""The first day of the weekly pulls' month-to-date windows."""
WEEKLY_PULLS: Final = (date(2026, 9, 8), date(2026, 9, 15), date(2026, 9, 22), date(2026, 9, 29))
RESTATED: Final = (date(2026, 9, 14), date(2026, 9, 20))
RESTATED_BY: Final = date(2026, 9, 29)
"""The Meta ``tr`` account's pull of this day restates ``RESTATED``: before it the days showed the final
spend / ``RESTATED_SPEND`` and the final claims / ``RESTATED_CLAIMS``."""
RESTATED_SPEND: Final = Decimal("1.05")
RESTATED_CLAIMS: Final = Decimal("0.88")
RESTATED_ACCOUNT: Final = ("meta_ads", HABIT)
"""The restated account: the Meta account that promotes the habit app (``tr``)."""

# G-04 calibration: the flat model's monthly purchase rate per role, platform and country (the recipe app has
# the trial model). The puzzle game's rates differ by country (JP converts poorly, S1) and its US Android rate
# is ``S3_ANDROID_US_FACTOR`` x its US iOS rate (S3); the habit app's differ by platform. They are set so the
# three apps' 30-day USD revenue per install lies within ``CALIBRATION_BAND`` before the release.
_PUZZLE_IOS: Final = {"US": "0.090", "DE": "0.080", "TR": "0.110", "BR": "0.090", "JP": "0.040"}
_PUZZLE_ANDROID: Final = {"DE": "0.073", "TR": "0.093", "BR": "0.093", "JP": "0.047"}
FLAT_PURCHASE_RATES: Final[dict[tuple[str, str, str], Decimal]] = {
    **{(PUZZLE, "ios", c): Decimal(r) for c, r in _PUZZLE_IOS.items()},
    **{(PUZZLE, "android", c): Decimal(r) for c, r in _PUZZLE_ANDROID.items()},
    (PUZZLE, "android", "US"): Decimal(_PUZZLE_IOS["US"]) * S3_ANDROID_US_FACTOR,
    **{(HABIT, "ios", c): Decimal("0.070") for c in COUNTRIES},
    **{(HABIT, "android", c): Decimal("0.070") for c in COUNTRIES},
}
FLAT_PRICES: Final[dict[str, dict[str, tuple[Decimal, str]]]] = {
    role: {
        "US": (Decimal("14.99"), "USD"),
        "DE": (Decimal("12.99"), "EUR"),
        "TR": (Decimal("219.99"), "TRY"),
        "BR": (Decimal("59.90"), "BRL"),
        "JP": (Decimal("1800"), "JPY"),
    }
    for role in (PUZZLE, HABIT)
}
"""The puzzle and habit apps' monthly plan price per country (G-04: set with the rates above)."""
FLAT_PURCHASE_RATE: Final = Decimal("0.04")
"""The flat model's rate for any other app (a scaled ``perf:bench`` project of the recipe role)."""
FLAT_REFUND_RATE: Final = Decimal("0.06")
FLAT_CHURN_RATE: Final = Decimal("0.35")

# Expected 90-day revenue per install in USD of a cohort installed in the S1 window, per role, platform and
# country, from the seeded rates and prices above (and §1.2 for the recipe app); ``_LATE`` is the same for
# cohorts installed from ``S2_FROM`` (younger, so less renewal revenue by the window end).
_RPI: Final[dict[tuple[str, str], dict[str, str]]] = {
    (PUZZLE, "ios"): {"US": "2.16", "DE": "1.91", "TR": "1.17", "BR": "1.62", "JP": "0.79"},
    (PUZZLE, "android"): {"US": "3.08", "DE": "1.70", "TR": "0.90", "BR": "1.70", "JP": "0.91"},
    (HABIT, "ios"): {"US": "1.85", "DE": "1.96", "TR": "1.03", "BR": "1.53", "JP": "1.74"},
    (HABIT, "android"): {"US": "1.74", "DE": "1.71", "TR": "0.71", "BR": "1.27", "JP": "1.26"},
    (RECIPE, "ios"): {"US": "1.05", "DE": "1.30", "TR": "0.90", "BR": "1.01", "JP": "0.93"},
    (RECIPE, "android"): {"US": "0.57", "DE": "0.47", "TR": "0.49", "BR": "0.41", "JP": "0.34"},
}
_RPI_LATE: Final[dict[str, str]] = {"DE": "1.39", "JP": "0.70", "TR": "0.68"}
REVENUE_PER_INSTALL: Final[dict[tuple[str, str, str], Decimal]] = {
    (role, platform, c): Decimal(v) for (role, platform), row in _RPI.items() for c, v in row.items()
}
REVENUE_PER_INSTALL_LATE: Final[dict[tuple[str, str, str], Decimal]] = {
    (PUZZLE, "android", c): Decimal(v) for c, v in _RPI_LATE.items()
}

# The target return of every campaign in a cell (role, platform, country), chosen so the S1 cells meet
# ``S1_TARGETS`` given their organic installs; other cells return 1.0. The S2 campaign returns
# ``S2_TARGET`` from ``S2_FROM`` and ``S2_TARGET_BEFORE`` before.
CAMPAIGN_TARGET: Final[dict[tuple[str, str, str], Decimal]] = {
    (PUZZLE, "ios", "US"): Decimal("0.482"),
    (PUZZLE, "ios", "DE"): Decimal("0.578"),
    (PUZZLE, "ios", "JP"): Decimal("0.318"),
    (PUZZLE, "ios", "TR"): Decimal("0.856"),
    (PUZZLE, "ios", "BR"): Decimal("0.907"),
    (PUZZLE, "android", "BR"): Decimal("1.136"),
    (PUZZLE, "android", "TR"): Decimal("1.218"),
    (PUZZLE, "android", "DE"): Decimal("1.799"),
    (PUZZLE, "android", "JP"): Decimal("1.302"),
}
CAMPAIGN_TARGET_DEFAULT: Final = Decimal("1.0")
S2_TARGET_BEFORE: Final = Decimal("1.0")
_COST_CENT: Final = Decimal("0.0001")


def cost_per_install(role: str, source: str, platform: str, country: str, late: bool = False) -> Decimal:
    """The seeded cost per install in USD of a campaign of ``role``/``source``/``platform`` in ``country``;
    ``late`` is the S2 campaign from ``S2_FROM`` (its target drops to ``S2_TARGET``)."""
    revenue = REVENUE_PER_INSTALL.get((role, platform, country), Decimal(1))
    if (role, source, platform) == S2_CAMPAIGN:
        if late:
            revenue = REVENUE_PER_INSTALL_LATE.get((role, platform, country), revenue)
            return (revenue / S2_TARGET).quantize(_COST_CENT)
        return (revenue / S2_TARGET_BEFORE).quantize(_COST_CENT)
    target = CAMPAIGN_TARGET.get((role, platform, country), CAMPAIGN_TARGET_DEFAULT)
    return (revenue / target).quantize(_COST_CENT)


def flat_price(role: str, country: str) -> tuple[Decimal, str] | None:
    """The monthly plan's price of a calibrated role, or ``None`` (the generator's default price list)."""
    return FLAT_PRICES.get(role, {}).get(country)


def flat_purchase_rate(role: str, platform: str, country: str) -> Decimal:
    return FLAT_PURCHASE_RATES.get((role, platform, country), FLAT_PURCHASE_RATE)


def paid_range(role: str, source: str, platform: str, country: str, stepped: bool) -> tuple[int, int]:
    if stepped and (role, source, platform) == SPEND_STEP:
        return SPEND_STEP_PAID
    return PAID_INSTALLS_BY_CELL.get((role, source, platform, country), PAID_INSTALLS)


class CategorySampler:
    """Systematic sampling over categories: ``draw()`` returns a category with its seeded share, and over
    ``n`` calls each category comes up ``n x share`` times give or take one (largest remainder)."""

    def __init__(self, rng: random.Random, shares: dict[str, Decimal]) -> None:
        self._shares = dict(sorted(shares.items()))
        self._acc = {k: Decimal(str(round(rng.random(), 9))) * v for k, v in self._shares.items()}

    def draw(self) -> str:
        for k, v in self._shares.items():
            self._acc[k] += v
        pick = max(self._acc, key=lambda k: (self._acc[k], k))
        self._acc[pick] -= 1
        return pick


ORGANIC: Final = "organic"


def media_shares(lead: str | None = None, lead_share: Decimal | None = None) -> dict[str, Decimal]:
    """The attribution shares of a group of paying users: ``ATTRIBUTED_SHARE`` carry a media source, split
    evenly, except that ``lead`` carries exactly ``lead_share``; the rest are organic."""
    shares = {ORGANIC: 1 - ATTRIBUTED_SHARE}
    others = [m for m in MEDIA_SOURCES if m != lead]
    rest = ATTRIBUTED_SHARE
    if lead is not None and lead_share is not None:
        shares[lead] = lead_share
        rest -= lead_share
    for m in others:
        shares[m] = rest / len(others)
    return shares
