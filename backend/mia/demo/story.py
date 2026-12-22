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
