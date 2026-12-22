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
