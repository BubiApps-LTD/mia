# SPDX-License-Identifier: AGPL-3.0-only

"""The external evaluator of ``eval_agent_pack`` (P11.02, docs/development/gates.md).

It never reads the warehouse or MCP: it knows the demo world from outside, the way a grader does — the
seeded known truths file (spend, first-time installs, cohort revenue, network install claims, paying users;
``mia.demo.truths``), the demo
identity (which campaign promotes which app) and the seeded ECB rates of the generator. From those it
computes the expected numbers itself and compares them with the fixed agent's answers:

- exact for native-currency sums and counts (they are sums of the seeded values);
- within ``TOLERANCE`` (relative) for USD conversions and the tROAS ratio, row by row for every app and
  country breakdown (P11.10: a breakdown whose rows are wrong never passes on a correct sum);
- exact for the Q-08 attribution figures (P11.11): claimed installs and privacy-suppressed claim rows per
  network, paying users and paying users with an attribution claim, so negative, impossible or lost
  user-to-claim figures never pass;
- an expected refusal for every question the demo data cannot support, naming the missing tables, with
  no numbers; and every unsupported part of a partial answer stated.

``evaluate`` returns the list of failures; an empty list is a pass.
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from mia.demo.identity import DemoIdentity
from mia.demo.truths import KnownTruths
from tests.eval.agent import QUESTIONS, Answer

TOLERANCE = Decimal("1e-6")
SUPPRESSED = "ZZ"

# What the demo world supports (docs/connectors/testing.md): the evaluator's expectation per question.
EXPECTED_STATUS: dict[str, str] = {
    "Q-01": "partial",  # no ad revenue in the demo; TikTok campaigns resolve to a project, not an app
    "Q-02": "partial",  # spend series only: no claim or conversion value per campaign
    "Q-03": "unsupported",  # no ad sets, creatives or live state
    "Q-04": "partial",  # no store page views or analytics split
    "Q-05": "unsupported",  # no Apple Ads keyword data
    # P22.03/P22.07: the recipe app answers Q-06 from GA4 events_daily and RevenueCat (no firebase events)
    # and Q-07 partially (repository, builds and offerings; no hist.product_prices or hist.paywall_config):
    # see expected_status; the other two demo projects have no GA4 property and no repository
    "Q-06": "unsupported",
    "Q-07": "unsupported",
    "Q-08": "partial",  # no cross-source identity links
}


def expected_status(question: str, project: str, truths: KnownTruths) -> str:
    """The evaluator's expectation for one project: ``EXPECTED_STATUS``, except in the project whose GA4
    ``events_daily`` the demo story seeds (P22.03): GA4 and RevenueCat events answer Q-06, and with the demo
    repository (P22.05) Q-07 is partial (the evidence, never a forecast)."""
    recipe = truths.stories.get("recipe") or {}
    if question == "Q-06" and recipe.get("project_id") == project and "ga4" in recipe:
        return "answered"
    if question == "Q-07" and recipe.get("project_id") == project and "repository" in recipe:
        return "partial"
    return EXPECTED_STATUS[question]


# A refusal must name at least these tables ...
EXPECTED_MISSING: dict[str, set[str]] = {
    "Q-03": {"core.ad_sets"},
    "Q-05": {"core.asa_keywords", "core.asa_search_terms_daily"},
    "Q-06": {"core.ga4_report_rows", "core.firebase_events"},
    # P22.02: the demo fills hist.offerings, so the price/paywall group is met and only the repo is named
    "Q-07": {"core.project_repos"},
}
# ... and may only name tables the demo world never fills (a refusal over existing data is a failure).
DEMO_FILLED: frozenset[str] = frozenset(
    {
        "core.ad_campaigns",
        "core.ad_perf_campaign_country_daily",
        "core.ad_conversions_daily",
        "core.store_installs_daily",
        "core.revenue_events",
        "core.fx_rates",
        "core.customers",
        "core.subscriptions",
        "core.customer_attributes",
        "core.products",
        "hist.offerings",
        "hist.app_builds",
        "core.ga4_report_rows",
        "core.project_repos",
        "link.attribution_claims",
        "link.campaign_app",
    }
)
STORY_ONLY: frozenset[str] = frozenset({"core.ga4_report_rows", "core.project_repos"})
"""Tables the demo story fills in the recipe project only (P22.03 GA4, P22.05 repository, P22.07): a refusal
in another demo project may name them."""


def demo_filled(project: str, truths: KnownTruths) -> frozenset[str]:
    """The tables the demo fills in ``project``: ``DEMO_FILLED``, without ``STORY_ONLY`` outside the story's
    project."""
    recipe = truths.stories.get("recipe") or {}
    return DEMO_FILLED if recipe.get("project_id") == project else DEMO_FILLED - STORY_ONLY


# Partial answers must state these unsupported parts (a fragment of the statement).
EXPECTED_STATED: dict[str, tuple[str, ...]] = {
    "Q-01": ("core.ad_revenue_daily",),
    "Q-02": ("revenue per campaign",),
    "Q-04": ("core.store_engagement_daily",),
    "Q-07": ("no forecast",),
    "Q-08": ("link.user_identity",),
}
# Tables a supported answer must cite in its provenance (U-03).
EXPECTED_PROVENANCE: dict[str, set[str]] = {
    "Q-01": {
        "core.ad_perf_campaign_country_daily",
        "core.revenue_events",
        "core.fx_rates",
        "link.campaign_app",
    },
    "Q-02": {"core.ad_perf_campaign_country_daily"},
    "Q-04": {"core.store_installs_daily", "core.revenue_events", "core.fx_rates"},
    "Q-06": {"core.ga4_report_rows", "core.revenue_events"},
    "Q-07": {"hist.offerings", "core.ga4_report_rows"},
    "Q-08": {"core.store_installs_daily", "link.attribution_claims", "core.revenue_events"},
}


class FxTable:
    """The seeded ECB euro rates: the last fixing on or before a day (weekends have none)."""

    def __init__(self, rates: Mapping[tuple[date, str], Decimal]) -> None:
        self.rates = dict(rates)
        self.first = min(d for d, _ in self.rates)

    def rate(self, day: date, quote: str) -> Decimal:
        d = day
        while (d, quote) not in self.rates:
            if d < self.first:
                raise KeyError(f"no {quote} rate on or before {day}")
            d -= timedelta(days=1)
        return self.rates[(d, quote)]

    def usd(self, amount: Decimal, currency: str, day: date) -> Decimal:
        if currency == "USD":
            return amount
        usd = self.rate(day, "USD")
        if currency == "EUR":
            return amount * usd
        return amount / self.rate(day, currency) * usd


@dataclass(frozen=True)
class Expected:
    """What the evaluator derives for one project from the truths."""

    spend_by_campaign: dict[str, tuple[str, str, Decimal]]
    """``platform|campaign_id`` -> (app_id, currency, amount)."""
    monthly_spend: dict[str, Decimal]
    revenue_by_app: dict[str, Decimal]
    spend_usd: Decimal
    revenue_usd: Decimal
    spend_usd_by_campaign: dict[str, Decimal]
    """``platform|campaign_id`` -> USD at the ECB rate of the day."""
    revenue_usd_by_app: dict[str, Decimal]
    spend_usd_by_country: dict[str, Decimal]
    revenue_usd_by_country: dict[str, Decimal]
    installs: dict[tuple[str, str], int]
    """(app_id, country) -> first-time installs."""
    platform: dict[str, str]
    claimed_installs: dict[str, int]
    """ad network -> sum of the reported install claims of the project's campaigns."""
    suppressed_claim_rows: dict[str, int]
    """ad network -> campaign-country-day rows whose claim the network suppressed."""
    paying_users: int
    paying_users_with_claim: int


def expected_for(project: str, truths: KnownTruths, identity: DemoIdentity, fx: FxTable) -> Expected:
    by_key = identity.apps_by_source_key()
    app_of = {
        (c.source, c.campaign_id): by_key[(c.source, c.promoted_key)]
        for c in identity.campaigns
        if c.promoted_key is not None
    }
    apps = {a.app_id: a for a in identity.apps if a.project_id == project}
    spend: dict[str, list[Any]] = {}
    monthly: dict[str, Decimal] = defaultdict(Decimal)
    spend_usd = Decimal(0)
    spend_usd_by_campaign: dict[str, Decimal] = defaultdict(Decimal)
    spend_usd_by_country: dict[str, Decimal] = defaultdict(Decimal)
    claimed: dict[str, int] = defaultdict(int)
    suppressed: dict[str, int] = defaultdict(int)
    for s in truths.spend:
        app = app_of.get((s.source, s.campaign_id))
        if app is None or app.project_id != project:
            continue
        claimed[s.source] += s.installs_claimed or 0
        suppressed[s.source] += s.installs_claimed is None
        key = f"{s.source}|{s.campaign_id}"
        entry = spend.setdefault(key, [app.app_id, s.currency, Decimal(0)])
        entry[2] += s.amount
        monthly[f"{key}|{s.source_date:%Y-%m}"] += s.amount
        usd = fx.usd(s.amount, s.currency, s.source_date)
        spend_usd += usd
        spend_usd_by_campaign[key] += usd
        spend_usd_by_country[s.country] += usd
    revenue: dict[str, Decimal] = defaultdict(Decimal)
    revenue_usd = Decimal(0)
    revenue_usd_by_app: dict[str, Decimal] = defaultdict(Decimal)
    revenue_usd_by_country: dict[str, Decimal] = defaultdict(Decimal)
    for c in truths.cohort_revenue:
        if c.app_id not in apps:
            continue
        revenue[f"{c.app_id}|{c.currency}"] += c.amount
        usd = fx.usd(c.amount, c.currency, c.cohort_date + timedelta(days=c.day_offset))
        revenue_usd += usd
        revenue_usd_by_app[c.app_id] += usd
        revenue_usd_by_country[c.country] += usd
    installs: dict[tuple[str, str], int] = defaultdict(int)
    for i in truths.installs:
        if i.app_id in apps:
            installs[(i.app_id, i.country)] += i.count
    users = next(u for u in truths.paying_users if u.project_id == project)
    return Expected(
        {k: (v[0], v[1], v[2]) for k, v in spend.items()},
        {k: v for k, v in monthly.items() if v},
        {k: v for k, v in revenue.items() if v},
        spend_usd,
        revenue_usd,
        dict(spend_usd_by_campaign),
        dict(revenue_usd_by_app),
        dict(spend_usd_by_country),
        dict(revenue_usd_by_country),
        dict(installs),
        {a.app_id: a.platform for a in apps.values()},
        dict(claimed),
        {k: v for k, v in suppressed.items() if v},
        users.users,
        users.users_with_attribution,
    )


def _close(got: Any, want: Decimal) -> bool:
    if got is None:
        return False
    value = Decimal(str(got))
    if want == 0:
        return abs(value) <= TOLERANCE
    return abs(value - want) / abs(want) <= TOLERANCE


def _breakdown(
    where: str, name: str, got: Mapping[str, Any], want: Mapping[str, Decimal], out: list[str]
) -> None:
    """Every row of a breakdown within tolerance; a row the truth does not have must be zero."""
    wrong = sorted(k for k in set(got) | set(want) if not _close(got.get(k, 0), want.get(k, Decimal(0))))
    if wrong:
        shown = ", ".join(f"{k} {got.get(k)} (truth {want.get(k, Decimal(0))})" for k in wrong[:3])
        out.append(f"{where}: {name} differs from the truths in {len(wrong)} rows, e.g. {shown}")


def _stated(answer: Answer, fragment: str) -> bool:
    return any(fragment in line for line in answer.unsupported + answer.notes)


def _check_status(answer: Answer, want: str, out: list[str], filled: frozenset[str] = DEMO_FILLED) -> bool:
    """Shape checks shared by every question; False when the numbers cannot be compared."""
    where = f"{answer.project} {answer.question}"
    if answer.status != want:
        out.append(f"{where}: status {answer.status}, expected {want}")
        return False
    if want == "unsupported":
        if answer.numbers:
            out.append(f"{where}: an expected refusal carries numbers {sorted(answer.numbers)}")
        if not answer.unsupported:
            out.append(f"{where}: the refusal is not stated")
        missing = set(answer.missing)
        if not EXPECTED_MISSING[answer.question] <= missing:
            out.append(
                f"{where}: the refusal does not name {sorted(EXPECTED_MISSING[answer.question] - missing)}"
            )
        if missing & filled:
            out.append(f"{where}: refused over data the demo has: {sorted(missing & filled)}")
        return False
    for fragment in EXPECTED_STATED.get(answer.question, ()):
        if not _stated(answer, fragment):
            out.append(f"{where}: unsupported part '{fragment}' is not stated")
    cited = {t for t, last in answer.provenance.items() if last}
    lacking = EXPECTED_PROVENANCE[answer.question] - cited
    if lacking:
        out.append(f"{where}: provenance does not cite {sorted(lacking)} with a last pull")
    return True


def _q01(a: Answer, e: Expected, out: list[str]) -> None:
    where = f"{a.project} Q-01"
    got = a.numbers["spend_by_campaign"]
    if set(got) != set(e.spend_by_campaign):
        out.append(
            f"{where}: campaigns {sorted(set(got) ^ set(e.spend_by_campaign))} differ from the project's"
        )
    for key, (app_id, currency, amount) in e.spend_by_campaign.items():
        g = got.get(key)
        if g is None:
            continue
        if (g["currency"], Decimal(g["amount"])) != (currency, amount):
            out.append(f"{where}: spend {key} = {g['amount']} {g['currency']}, truth {amount} {currency}")
        if g["app_id"] is not None and g["app_id"] != app_id:
            out.append(f"{where}: campaign {key} resolved to {g['app_id']}, truth {app_id}")
    if any(g["app_id"] is None for g in got.values()) and not _stated(a, "link.campaign_app"):
        out.append(f"{where}: campaigns without an app are not stated")
    revenue = {k: Decimal(v) for k, v in a.numbers["revenue_by_app"].items() if Decimal(v)}
    if revenue != e.revenue_by_app:
        out.append(f"{where}: revenue by app and currency differs from the cohort truths")
    want = e.revenue_usd / e.spend_usd
    if not _close(a.numbers["troas"], want):
        out.append(f"{where}: tROAS {a.numbers['troas']}, truth {want}")
    for name, total in (("spend_usd", e.spend_usd), ("revenue_usd", e.revenue_usd)):
        if not _close(a.numbers[name], total):
            out.append(f"{where}: {name} {a.numbers[name]}, truth {total}")
    # the app/platform breakdown: a campaign the answer leaves without an app counts as "unresolved"
    spend_by_app: dict[str, Decimal] = defaultdict(Decimal)
    for key, (app_id, _, _) in e.spend_by_campaign.items():
        g = got.get(key)
        bucket = "unresolved" if g is not None and g["app_id"] is None else app_id
        spend_by_app[bucket] += e.spend_usd_by_campaign[key]
    _breakdown(where, "spend_usd_by_app", a.numbers["spend_usd_by_app"], spend_by_app, out)
    _breakdown(where, "revenue_usd_by_app", a.numbers["revenue_usd_by_app"], e.revenue_usd_by_app, out)
    troas = {
        app: e.revenue_usd_by_app.get(app, Decimal(0)) / spend
        for app, spend in spend_by_app.items()
        if app != "unresolved" and spend
    }
    _breakdown(where, "troas_by_app", a.numbers["troas_by_app"], troas, out)
    _breakdown(where, "spend_usd_by_country", a.numbers["spend_usd_by_country"], e.spend_usd_by_country, out)
    _breakdown(
        where, "revenue_usd_by_country", a.numbers["revenue_usd_by_country"], e.revenue_usd_by_country, out
    )


def _q02(a: Answer, e: Expected, out: list[str]) -> None:
    got = {k: Decimal(v) for k, v in a.numbers["monthly_spend"].items() if Decimal(v)}
    if got != e.monthly_spend:
        diff = sorted(set(got.items()) ^ set(e.monthly_spend.items()))[:3]
        out.append(f"{a.project} Q-02: monthly spend per campaign differs from the truths, e.g. {diff}")


def _q04(a: Answer, e: Expected, out: list[str]) -> None:
    where = f"{a.project} Q-04"
    got: dict[tuple[str, str], int] = {}
    for key, n in a.numbers["installs"].items():
        app, country = key.split("|")
        got[(app, country)] = int(n)
    for app, platform in e.platform.items():
        truth = {c: n for (x, c), n in e.installs.items() if x == app}
        mine = {c: n for (x, c), n in got.items() if x == app}
        if sum(mine.values()) != sum(truth.values()):
            out.append(f"{where}: {app} installs {sum(mine.values())}, truth {sum(truth.values())}")
        if platform == "android":
            if {c: n for c, n in mine.items() if n} != {c: n for c, n in truth.items() if n}:
                out.append(f"{where}: {app} installs by country differ from the truths")
            continue
        folded = sum(truth[c] - mine.get(c, 0) for c in truth)
        if any(mine.get(c, 0) > truth[c] for c in truth) or folded != mine.get(SUPPRESSED, 0):
            out.append(f"{where}: {app} per-country installs do not reconcile with the {SUPPRESSED} fold")
        if mine.get(SUPPRESSED) and not _stated(a, "privacy suppression"):
            out.append(f"{where}: the {SUPPRESSED} privacy fold of {app} is not stated")
    _breakdown(where, "spend_usd_by_country", a.numbers["spend_usd_by_country"], e.spend_usd_by_country, out)
    _breakdown(
        where, "revenue_usd_by_country", a.numbers["revenue_usd_by_country"], e.revenue_usd_by_country, out
    )


def _q08(a: Answer, e: Expected, out: list[str]) -> None:
    where = f"{a.project} Q-08"
    truth: dict[str, int] = defaultdict(int)
    for (app, _), n in e.installs.items():
        truth[app] += n
    got = {k: int(v) for k, v in a.numbers["store_first_installs"].items()}
    if got != dict(truth):
        out.append(f"{where}: first-time store installs {got}, truth {dict(truth)}")
    claimed = {k: int(v) for k, v in a.numbers["claimed_installs"].items()}
    if claimed != e.claimed_installs:
        out.append(f"{where}: claimed installs {claimed}, truth {e.claimed_installs}")
    suppressed = {k: int(v) for k, v in a.numbers["suppressed_claim_rows"].items() if int(v)}
    if suppressed != e.suppressed_claim_rows:
        out.append(f"{where}: suppressed claim rows {suppressed}, truth {e.suppressed_claim_rows}")
    for name, want in (
        ("paying_users", e.paying_users),
        ("paying_users_with_claim", e.paying_users_with_claim),
    ):
        if int(a.numbers[name]) != want:
            out.append(f"{where}: {name} {a.numbers[name]}, truth {want}")
    for platform, n in a.numbers["suppressed_claim_rows"].items():
        if n and not _stated(a, f"{platform}: {n} rows"):
            out.append(f"{where}: {platform} suppressed claims are not stated")
    if a.numbers["events_without_user"] and not _stated(a, "no user key"):
        out.append(f"{where}: revenue events without a user key are not stated")


def _q06(a: Answer, truths: KnownTruths, out: list[str]) -> None:
    """P22.03: the GA4 steps and the RevenueCat trial events equal the counts the generator drew."""
    where = f"{a.project} Q-06"
    recipe = truths.stories["recipe"]
    label = {"ios": "iOS", "android": "Android"}
    want_users = {f"{label[t['platform']]}|{t['event']}": int(t["users"]) for t in recipe["ga4"]["totals"]}
    want_events = {f"{label[t['platform']]}|{t['event']}": int(t["events"]) for t in recipe["ga4"]["totals"]}
    for name, want in (("ga4_users", want_users), ("ga4_events", want_events)):
        got = {k: int(v) for k, v in a.numbers[name].items()}
        if got != want:
            out.append(f"{where}: {name} {got}, truth {want}")
    store = {"ios": "app_store", "android": "play_store"}
    trials: dict[str, int] = defaultdict(int)
    for row in recipe["daily"]:
        trials[f"{store[row['platform']]}|trial_start"] += int(row["trial_starts"])
        trials[f"{store[row['platform']]}|trial_convert"] += int(row["trial_converts"])
    got_trials = {k: int(v) for k, v in a.numbers["trial_events"].items()}
    if got_trials != {k: v for k, v in trials.items() if v}:
        out.append(f"{where}: trial_events {got_trials}, truth {dict(trials)}")
    if not _stated(a, "never joined per user"):
        out.append(f"{where}: the aggregate-only comparison of GA4 and RevenueCat is not stated")


def _q07(a: Answer, truths: KnownTruths, out: list[str]) -> None:
    """P22.05: the recipe app's repository is the demo's own copy, bound as its app repository."""
    want = [f"{truths.stories['recipe']['repository']['repo']}|app"]
    if a.numbers.get("repos") != want:
        out.append(f"{a.project} Q-07: repos {a.numbers.get('repos')}, truth {want}")
    for name in ("offering_rows", "ga4_rows"):
        if not a.numbers.get(name):
            out.append(f"{a.project} Q-07: {name} is empty")


_CHECKS = {"Q-01": _q01, "Q-02": _q02, "Q-04": _q04, "Q-08": _q08}


def evaluate(
    answers: Mapping[str, Mapping[str, Answer]],
    truths: KnownTruths,
    identity: DemoIdentity,
    fx: FxTable,
) -> list[str]:
    """Compare the agent's answers (project -> question -> answer) with the known truths."""
    out: list[str] = []
    if set(answers) != {p.project_id for p in identity.projects}:
        out.append(f"answers cover {sorted(answers)}, not every demo project")
    for project, per_question in sorted(answers.items()):
        if tuple(sorted(per_question)) != QUESTIONS:
            out.append(f"{project}: answers for {sorted(per_question)}, expected {list(QUESTIONS)}")
            continue
        expected = expected_for(project, truths, identity, fx)
        for question in QUESTIONS:
            answer = per_question[question]
            if _check_status(
                answer, expected_status(question, project, truths), out, demo_filled(project, truths)
            ):
                check = _CHECKS.get(question)
                if check is not None:
                    check(answer, expected, out)
                elif question == "Q-06":
                    _q06(answer, truths, out)
                elif question == "Q-07":
                    _q07(answer, truths, out)
    # the demo's traps must surface somewhere in the answers (docs/connectors/testing.md)
    q08 = [per_question["Q-08"] for per_question in answers.values() if "Q-08" in per_question]
    if q08 and not any(a.numbers.get("suppressed_claim_rows", {}).get("apple_ads") for a in q08):
        out.append("Q-08: the Apple Ads privacy-suppressed claims were not found in any project")
    if q08 and not any(a.numbers.get("events_without_user") for a in q08):
        out.append("Q-08: revenue events without a user key were not found in any project")
    return out
