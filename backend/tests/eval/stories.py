# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: S608 - the client builds its SQL from fixed text and seeded IDs only; MIA's sandbox runs it (S-02)

"""The story eval (P22.07, G-12): one scripted MCP client proves every README claim of the demo story.

A deterministic client on the pattern of ``tests/eval/agent.py``: it knows nothing but the MCP tools and the
known-truths file, and it never imports ``mia``. It runs the main story S0 (why the recipe app earns less than
the other demo apps), the six secondary stories S1-S6 of
``docs/research/public-readiness-2026-12/demo-story.md`` §2 and the two-conversation memory beat (§3) against
a published demo generation (``--end 2026-09-30``) over a real socket. Every assertion compares a value read
from a tool result with the truths' ``stories`` section (version 4); the arithmetic (sums, currency
conversion, the ratios) is this client's, never MIA's (U-01, ADR-0002).

**The claim table.** ``CLAIMS`` below maps each README claim ID to its story, its wording, the tool readings
it rests on and the truths it is compared with; ``ASSERTIONS`` holds the one assertion per ID
(``@assertion``). ``docs/connectors/testing.md`` links the table and shows it in full. Wording rules (J-06):
trial starts come from RevenueCat and installs from the stores ("trial starts (RevenueCat) per first-time
install (stores)"), and the commit is "PR #212"; no claim says RevenueCat holds installs.

**Self-checks.** The harness refuses itself before it judges: a claim without an assertion, an assertion that
compares a value that did not come from a tool result (``Seen``), and a truths file of another version each
fail with the claim named (``HarnessError``).
"""

import contextvars
import json
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from string import Template
from typing import Any, Final, Protocol

from mcp.types import CallToolResult

TRUTHS_VERSION: Final = 4
FIXTURES: Final = Path(__file__).resolve().parent / "fixtures" / "story-notes"
"""The memory beat's note texts. They spell no demo name: ``$app``, ``$repo``, ``$annual_ios`` and
``$annual_android`` are filled in by ``render_note`` (P22 root cause: a rename is ``mia.demo.identity``
alone)."""
NOTE_FIELDS: Final = ("app", "repo", "annual_ios", "annual_android")
BRIEF_LIMIT: Final = 8_500
"""The brief conversation 2 gets stays at most this many bytes (task spec P22.07)."""


@dataclass(frozen=True)
class Claim:
    claim_id: str
    story: str
    text: str
    reads: str = ""
    """The tool readings → the truths' ``stories`` keys the assertion compares them with."""


CLAIMS: Final[tuple[Claim, ...]] = (
    Claim(
        "S0a",
        "S0",
        "Earned about as much per install as the other apps until the release, then far less",
        "sql_query (portfolio): 30-day USD revenue of first-event cohorts per install -> ads.calibration",
    ),
    Claim(
        "S0b",
        "S0",
        "Android trial starts (RevenueCat) per first-time install (stores) fell; trial-to-paid stayed flat",
        "sql_query: trial starts, conversions and installs by store and period -> recipe.rates",
    ),
    Claim(
        "S0c",
        "S0",
        "Google Play production rolled 4.12.0 out at 20 %, then completed; no commit is named",
        "sql_query on hist.app_builds -> recipe.rollout, releases; repo_commit NULL everywhere",
    ),
    Claim(
        "S0d",
        "S0",
        "GA4: Android 4.12.x users tap the trial button, few reach purchase_start",
        "sql_query on core.ga4_report_rows -> recipe.ga4 purchase-start ratios, taps per user",
    ),
    Claim(
        "S0e",
        "S0",
        "PR #212 changed the paywall two days before the 4.12.0 release commit",
        "repo_log (src/paywall) -> recipe.repository subject, date, paths; releases",
    ),
    Claim(
        "S0f",
        "S0",
        "The code compares the store identifier and returns silently",
        "repo_read of both files -> recipe.repository lines",
    ),
    Claim(
        "S0g",
        "S0",
        "Google Play's product identifier carries the base plan",
        "sql_query on core.products, hist.offerings; project_overview -> recipe.products, recipe.offering",
    ),
    Claim(
        "S1",
        "S1",
        "Return by country and platform: Android BR best, iOS JP worst",
        "sql_query: cohort USD revenue and USD spend per OS and country -> ads.s1.targets",
    ),
    Claim(
        "S2a",
        "S2",
        "The TikTok Android campaign returns little and claims 3x the Google Play install rise",
        "sql_query: returns, claims, Play first-time installs, TikTok payers -> ads.s2, ads.paid_installs,"
        " ads.campaigns, installs",
    ),
    Claim(
        "S2b",
        "S2",
        "The pause applies only after the human's approval and reads back as applied",
        "live_entity_get, actions_propose, the panel's approval, actions_get -> the read-back",
    ),
    Claim(
        "S3",
        "S3",
        "US Android has no spend and the most revenue per install, about 1.4x US iOS",
        "sql_query (as S1) -> ads.s1.no_spend, ads.s3",
    ),
    Claim(
        "S4",
        "S4",
        "Refunds jumped when the current offering changed to annual_first",
        "sql_query on hist.offerings, core.revenue_events -> refunds",
    ),
    Claim(
        "S5",
        "S5",
        "Meta tr over-claims and few new payers name Facebook Ads",
        "sql_query on the Meta tr campaign, conversions, payers -> ads.s5, ads.paid_installs",
    ),
    Claim(
        "S6",
        "S6",
        "Last week: a restatement, a release, a spend step with a 10 % install rise, refunds still high",
        "sql_query with and without as_of; hist.app_builds; refunds by purchase week and by refund day"
        " -> ads.restatement,"
        " ads.spend_step, releases, refunds.daily",
    ),
    Claim(
        "M1",
        "memory",
        "Conversation 2 starts from what conversation 1 learned",
        "memory_write x3, memory_log; a fresh client's project_overview -> the fixtures' notes",
    ),
)


class HarnessError(AssertionError):
    """The harness itself is wrong (not MIA): the message names the claim."""


@dataclass(frozen=True)
class Seen[T]:
    """A value read from tool results; only a ``Seen`` may be compared with the truths."""

    value: T
    tools: tuple[str, ...]

    def map[U](self, fn: Callable[..., U]) -> "Seen[U]":
        return Seen(fn(self.value), self.tools)


def joined(parts: Mapping[str, "Seen[Any]"]) -> "Seen[dict[str, Any]]":
    """Several tool readings as one ``Seen`` (a dict of their values)."""
    tools: list[str] = []
    for part in parts.values():
        if not isinstance(part, Seen):
            raise HarnessError(f"{_current.get()}: a part is not a tool result")
        tools.extend(t for t in part.tools if t not in tools)
    return Seen({k: v.value for k, v in parts.items()}, tuple(tools))


Assertion = Callable[["Seen[Any]", Mapping[str, Any]], None]
ASSERTIONS: dict[str, Assertion] = {}
_current: contextvars.ContextVar[str] = contextvars.ContextVar("claim", default="?")


def assertion(claim_id: str) -> Callable[[Assertion], Assertion]:
    def register(fn: Assertion) -> Assertion:
        ASSERTIONS[claim_id] = fn
        return fn

    return register


class ClaimError(AssertionError):
    pass


def _seen(value: object, what: str) -> Any:
    if not isinstance(value, Seen):
        raise HarnessError(f"{_current.get()}: {what} is not a value read from a tool result")
    return value.value


def check(ok: bool, message: str) -> None:
    if not ok:
        raise ClaimError(message)


def close(observed: object, target: Decimal, tolerance: Decimal, what: str) -> None:
    """``observed`` (a ``Seen`` number) lies within ``tolerance`` (relative) of the truths' ``target``."""
    value = Decimal(str(_seen(observed, what)))
    check(
        abs(value - target) <= abs(target) * tolerance,
        f"{what}: {value:.4f} not within {tolerance} of {target}",
    )


def within(observed: object, target: Decimal, band: Decimal, what: str) -> None:
    """``observed`` lies within ``band`` (absolute) of ``target``."""
    value = Decimal(str(_seen(observed, what)))
    check(abs(value - target) <= band, f"{what}: {value:.4f} not within ±{band} of {target}")


def equal(observed: object, expected: object, what: str) -> None:
    value = _seen(observed, what)
    check(value == expected, f"{what}: {value!r} != {expected!r}")


def check_table(claims: Iterable[Claim] = CLAIMS, assertions: Mapping[str, Assertion] = ASSERTIONS) -> None:
    """Every claim has exactly one assertion and every assertion a claim."""
    ids = [c.claim_id for c in claims]
    missing = [c for c in ids if c not in assertions]
    if missing:
        raise HarnessError(f"claims without an assertion: {', '.join(missing)}")
    extra = sorted(set(assertions) - set(ids))
    if extra:
        raise HarnessError(f"assertions without a claim: {', '.join(extra)}")


def check_truths(doc: Mapping[str, Any], claims: Iterable[Claim] = CLAIMS) -> Mapping[str, Any]:
    """The truths' ``stories`` section of a version 4 file; another version fails every claim by name."""
    ids = ", ".join(c.claim_id for c in claims)
    if doc.get("version") != TRUTHS_VERSION:
        raise HarnessError(f"{ids}: truths version {doc.get('version')!r}, the claims need {TRUTHS_VERSION}")
    if doc.get("computed_by_mia") is not False:
        raise HarnessError(f"{ids}: the truths must be seeded, never computed by MIA")
    stories = doc.get("stories")
    if not isinstance(stories, dict) or not {"recipe", "refunds", "releases", "ads"} <= set(stories):
        raise HarnessError(f"{ids}: the truths hold no demo story (stories is empty)")
    return stories


def judge(
    observations: Mapping[str, Seen[Any]],
    truths: Mapping[str, Any],
    claims: Iterable[Claim] = CLAIMS,
    assertions: Mapping[str, Assertion] = ASSERTIONS,
) -> list[str]:
    """Run every claim's assertion; returns the failures (claim ID first), empty when every claim holds."""
    claims = tuple(claims)
    check_table(claims, assertions)
    stories = check_truths(truths, claims)
    # the stores' seeded first-time installs ride along (S2a: the Play rise is Play's count less the installs
    # the campaign did not buy); the stories section names no key of that name
    seeded = {**stories, "store_installs": truths.get("installs", [])}
    failures: list[str] = []
    for claim in claims:
        token = _current.set(claim.claim_id)
        try:
            if claim.claim_id not in observations:
                raise HarnessError(f"{claim.claim_id}: no tool result was collected")
            observed = observations[claim.claim_id]
            if not isinstance(observed, Seen):
                raise HarnessError(f"{claim.claim_id}: the observation is not a tool result")
            assertions[claim.claim_id](observed, seeded)
        except ClaimError as exc:
            failures.append(f"{claim.claim_id} ({claim.text}): {exc}")
        finally:
            _current.reset(token)
    return failures


# --- the client --------------------------------------------------------------------------------------------


class McpClient(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> CallToolResult: ...


class Human(Protocol):
    """MIA's panel, driven as the owner would (the test provides it over the same socket)."""

    def writes_on(self, source: str, action_type: str) -> None: ...

    def approve(self, action_id: str) -> Mapping[str, Any]: ...

    def approve_memory(self, project: str, proposal_id: str) -> Mapping[str, Any]: ...


class ToolCallError(RuntimeError):
    pass


def _text(result: CallToolResult) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


class StoryClient:
    """One MCP conversation: every reading comes back as a ``Seen``."""

    def __init__(self, client: McpClient, budget: int = 8000) -> None:
        self.client = client
        self.budget = budget

    async def raw(self, tool: str, args: dict[str, Any]) -> CallToolResult:
        return await self.client.call_tool(tool, args)

    async def call(self, tool: str, args: dict[str, Any]) -> Seen[dict[str, Any]]:
        result = await self.raw(tool, args)
        if result.is_error or result.structured_content is None:
            raise ToolCallError(f"{tool}: {_text(result)[:500]}")
        if "provenance" not in _text(result)[:40]:
            raise ToolCallError(f"{tool}: the result does not start with provenance (U-03)")
        return Seen(dict(result.structured_content), (tool,))

    async def rows(self, project: str, sql: str, as_of: str | None = None) -> Seen[list[dict[str, Any]]]:
        args: dict[str, Any] = {"project": project, "sql": sql, "budget": self.budget}
        if as_of is not None:
            args["as_of"] = as_of
        page = (await self.call("sql_query", args)).value
        columns: list[str] = page["columns"]
        rows: list[list[Any]] = list(page["rows"])
        while page["query_id"] is not None:
            page = (await self.call("sql_page", {"project": project, "query_id": page["query_id"]})).value
            rows.extend(page["rows"])
        return Seen([dict(zip(columns, r, strict=True)) for r in rows], ("sql_query",))


def _d(text: str) -> date:
    return date.fromisoformat(text)


def _dec(value: object) -> Decimal:
    return Decimal(str(value)) if value is not None else Decimal(0)


def _ratio(a: object, b: object) -> Decimal:
    den = _dec(b)
    return _dec(a) / den if den else Decimal(0)


def _refund_sql(annual: str, refund_days: int, first: date, last: date) -> str:
    """App Store purchases bought ``first``..``last``: all, the annual plan's, those with a user, and the
    annual ones refunded within ``refund_days`` (S4, S6)."""
    return (
        "WITH p AS (SELECT user_key, product_id, occurred_at FROM core.revenue_events"
        " WHERE store = 'app_store' AND event_type = 'initial_purchase'"
        " AND " + _DAY.format(col="occurred_at") + f" BETWEEN DATE '{first}' AND DATE '{last}'),"
        " r AS (SELECT user_key, product_id, occurred_at FROM core.revenue_events"
        " WHERE event_type = 'refund')"
        f" SELECT count(*) AS purchases, count(*) FILTER (WHERE p.product_id = '{annual}') AS annual,"
        f" count(*) FILTER (WHERE p.product_id = '{annual}' AND p.user_key IS NOT NULL) AS annual_known,"
        f" count(*) FILTER (WHERE p.product_id = '{annual}' AND EXISTS (SELECT 1 FROM r"
        " WHERE r.user_key = p.user_key AND r.product_id = p.product_id AND r.occurred_at > p.occurred_at"
        f" AND r.occurred_at <= p.occurred_at + INTERVAL {refund_days} DAY)) AS quick_refunds FROM p"
    )


def _refunded_sql(annual: str, first: date, last: date) -> str:
    """The annual App Store plan's refunds that happened on a day ``first``..``last`` (by refund day, whenever
    the plan was bought), and the annual plans bought on those days (S6)."""
    day = _DAY.format(col="occurred_at")
    where = (
        f"store = 'app_store' AND product_id = '{annual}' AND {day} BETWEEN DATE '{first}' AND DATE '{last}'"
    )
    return (
        f"SELECT count(*) FILTER (WHERE event_type = 'refund') AS refunds,"
        f" count(*) FILTER (WHERE event_type = 'initial_purchase') AS annual"
        f" FROM core.revenue_events WHERE {where}"
    )


def refund_day_shares(refund_days: tuple[int, int]) -> dict[int, Decimal]:
    """How many days after its purchase day an annual refund falls (S6): ``REFUND_DAYS`` (low, high) draws
    low…high-1 whole days plus up to a day of seconds, so the refund day is low…high days later, the two
    ends half as likely as the days between."""
    low, high = refund_days
    half = Decimal(1) / (2 * (high - low))
    out: dict[int, Decimal] = defaultdict(Decimal)
    for k in range(low, high):
        out[k] += half  # the seconds stay on the same day
        out[k + 1] += half  # the seconds cross midnight
    return dict(out)


def refunds_due(
    daily: Iterable[Mapping[str, Any]], refund_days: tuple[int, int], first: date, last: date
) -> Decimal:
    """The annual refunds the truths' purchase days (``refunds.daily``) put on ``first``..``last``, by
    refund day."""
    shares = refund_day_shares(refund_days)
    due = Decimal(0)
    for d in daily:
        bought = _d(d["purchase_date"])
        due += d["annual_refunds"] * sum(
            (v for k, v in shares.items() if first <= bought + timedelta(days=k) <= last), Decimal(0)
        )
    return due


def last_week(end: date) -> tuple[date, date]:
    """The window's last full Monday-to-Sunday week (S6: 2026-09-21…27 for an end of 2026-09-30)."""
    sunday = end - timedelta(days=(end.weekday() + 1) % 7)
    return sunday - timedelta(days=6), sunday


# SQL fragments: the ECB rates (EUR based) convert any currency to USD on the day (the client's conversion).
_FX = "fx AS (SELECT source_date, quote, rate FROM core.fx_rates WHERE base = 'EUR')"


def _usd(amount: str, currency: str) -> str:
    return (
        f"CASE WHEN {currency} = 'USD' THEN {amount} WHEN {currency} = 'EUR' THEN {amount} * u.rate"
        f" ELSE {amount} / q.rate * u.rate END"
    )


def _fx_join(alias: str, day: str, currency: str) -> str:
    return (
        f" ASOF LEFT JOIN fx AS q ON q.quote = {alias}.{currency} AND {alias}.{day} >= q.source_date"
        f" ASOF LEFT JOIN fx AS u ON u.quote = 'USD' AND {alias}.{day} >= u.source_date"
    )


_OS = "CASE {col} WHEN 'app_store' THEN 'ios' WHEN 'app_store_connect' THEN 'ios' ELSE 'android' END"
_DAY = "CAST(timezone('UTC', {col}) AS DATE)"


def _cohort_sql(first: date, last: date, horizon_days: int | None, by: str) -> str:
    """USD revenue of the users whose first revenue event falls in ``first``..``last`` (each user's first
    event is the proxy of the install: RevenueCat holds no installs), within ``horizon_days`` of it, per
    ``by``; and the stores' first-time installs over the same days per ``by``."""
    horizon = f" AND r.occurred_at < f.t0 + INTERVAL {horizon_days} DAY" if horizon_days else ""
    group = {"project": "project_id", "cell": "os, country"}[by]
    return (
        f"WITH {_FX},"
        " rev AS (SELECT project_id, user_key, occurred_at, " + _DAY.format(col="occurred_at") + " AS d,"
        " " + _OS.format(col="store") + " AS os, country, currency, price FROM core.revenue_events"
        " WHERE user_key IS NOT NULL),"
        f" revu AS (SELECT rev.*, {_usd('rev.price', 'rev.currency')} AS usd"
        f" FROM rev{_fx_join('rev', 'd', 'currency')}),"
        " f AS (SELECT project_id, user_key, min(occurred_at) AS t0 FROM rev GROUP BY ALL),"
        f" coh AS (SELECT {', '.join('r.' + g.strip() for g in group.split(','))}, sum(r.usd) AS usd"
        " FROM f JOIN revu AS r USING (project_id, user_key)"
        " WHERE " + _DAY.format(col="f.t0") + f" BETWEEN DATE '{first}' AND DATE '{last}'{horizon}"
        " GROUP BY ALL),"
        " inst AS (SELECT project_id, " + _OS.format(col="source") + " AS os, country,"
        " sum(first_time_installs) AS installs FROM core.store_installs_daily"
        f" WHERE source_date BETWEEN DATE '{first}' AND DATE '{last}' GROUP BY ALL),"
        f" ins AS (SELECT {group}, sum(installs) AS installs FROM inst GROUP BY ALL)"
        f" SELECT {group}, coh.usd AS revenue_usd, ins.installs FROM ins LEFT JOIN coh USING ({group})"
        " ORDER BY ALL"
    )


def _spend_sql(project_filter: str, first: date, last: date) -> str:
    """USD spend per OS and country of the app campaigns; the OS is the campaign name's second word from
    the end (``<app> <platform> <account>``, the naming the project memory describes)."""
    return (
        f"WITH {_FX},"
        " sp AS (SELECT split_part(c.name, ' ', -2) AS os, p.country, p.source_date AS d, p.currency, p.spend"
        " FROM core.ad_perf_campaign_country_daily AS p JOIN core.ad_campaigns AS c"
        " USING (platform, account_id, campaign_id)"
        f" WHERE c.name <> 'Website traffic'{project_filter}"
        f" AND p.source_date BETWEEN DATE '{first}' AND DATE '{last}')"
        f" SELECT os, country, sum({_usd('sp.spend', 'sp.currency')}) AS spend_usd"
        f" FROM sp{_fx_join('sp', 'd', 'currency')} GROUP BY ALL ORDER BY ALL"
    )


@dataclass
class Projects:
    puzzle: str
    habit: str
    recipe: str


@dataclass
class StoryRun:
    observations: dict[str, Seen[Any]] = field(default_factory=dict)
    answers: dict[str, str] = field(default_factory=dict)
    """The agent's one-line answer per story (texts the README quotes after a recorded run)."""


async def run_stories(
    agent: McpClient,
    memory_writer: McpClient,
    memory_reader_factory: Callable[[], Awaitable[Any]],
    human: Human,
    truths: Mapping[str, Any],
) -> StoryRun:
    """Collect every claim's tool readings. ``agent`` holds an all-projects token with ``read`` and
    ``propose``; ``memory_writer`` a recipe-project token with ``read`` and ``memory``; the factory opens a
    fresh client (conversation 2) and returns ``(client, closer)``."""
    stories = check_truths(truths)
    recipe, refunds, ads = stories["recipe"], stories["refunds"], stories["ads"]
    p = Projects(ads["s1"]["project_id"], refunds["project_id"], recipe["project_id"])
    run = StoryRun()
    c = StoryClient(agent)
    obs = run.observations

    # S0 step 1: which project, what is bound to it (U-09: one project's facts)
    overview = await c.call("project_overview", {"project": p.recipe})

    # S0a: revenue per first-time install by project, before and after the release (portfolio scope)
    cal = ads["calibration"]
    horizon = int(cal["horizon_days"])
    s0a = {}
    for name in ("before", "after"):
        first, last = _d(cal[f"{name}_from_date"]), _d(cal[f"{name}_to_date"])
        s0a[name] = await c.rows("portfolio", _cohort_sql(first, last, horizon, "project"))
    obs["S0a"] = joined(s0a).map(
        lambda v: {
            k: {r["project_id"]: _ratio(r["revenue_usd"], r["installs"]) for r in rows}
            for k, rows in v.items()
        }
    )

    # S0b: trial starts (RevenueCat) per first-time install (stores), and trial-to-paid, by platform
    # the weeks on 4.11.2 before the rollout, and the weeks on 4.12.x whose trials end inside the window
    on_4_11 = next(v for v in recipe["versions"] if v["platform"] == "android" and v["version"] == "4.11.2")
    trial_days = int(recipe["lags_days"]["trial"])
    android_before = (_d(on_4_11["from_date"]), _d(recipe["rollout"]["start_date"]) - timedelta(days=2))
    android_after = (
        _d(recipe["rollout"]["complete_date"]),
        _d(stories_end(truths)) - timedelta(days=trial_days + 1),
    )
    s0b = {}
    for name, (first, last) in (("before", android_before), ("after", android_after)):
        s0b[name] = await c.rows(
            p.recipe,
            "WITH t AS (SELECT " + _OS.format(col="store") + " AS os,"
            " count(*) FILTER (WHERE event_type = 'trial_start' AND "
            + _DAY.format(col="occurred_at")
            + f" BETWEEN DATE '{first}' AND DATE '{last}') AS trial_starts,"
            " count(*) FILTER (WHERE event_type = 'trial_convert' AND "
            + _DAY.format(col="occurred_at")
            + f" BETWEEN DATE '{first + timedelta(days=trial_days)}'"
            + f" AND DATE '{last + timedelta(days=trial_days)}')"
            " AS converts"
            " FROM core.revenue_events GROUP BY ALL),"
            " i AS (SELECT " + _OS.format(col="source") + " AS os, sum(first_time_installs) AS installs"
            f" FROM core.store_installs_daily WHERE source_date BETWEEN DATE '{first}' AND DATE '{last}'"
            " GROUP BY ALL) SELECT os, trial_starts, converts, installs FROM t JOIN i USING (os) ORDER BY os",
        )
    obs["S0b"] = joined(s0b).map(
        lambda v: {
            k: {
                r["os"]: {
                    "trial_start_rate": _ratio(r["trial_starts"], r["installs"]),
                    "trial_convert_rate": _ratio(r["converts"], r["trial_starts"]),
                }
                for r in rows
            }
            for k, rows in v.items()
        }
    )

    # S0c: what changed on that date: Google Play's production track, by version
    builds = await c.rows(
        p.recipe,
        "SELECT platform, track, version, release_state, user_fraction, repo_commit,"
        " CAST(" + _DAY.format(col="valid_from") + " AS VARCHAR) AS first_seen FROM hist.app_builds"
        " ORDER BY platform, track, valid_from",
    )
    commits = await c.rows(
        "portfolio", "SELECT count(*) AS named FROM hist.app_builds WHERE repo_commit IS NOT NULL"
    )
    obs["S0c"] = joined({"builds": builds, "commits": commits})

    # S0d: which funnel step breaks, by platform and app version (GA4 events_daily; GA4's own counts)
    ga4 = await c.rows(
        p.recipe,
        "SELECT json_extract_string(dimensions, '$.platform') AS platform,"
        " json_extract_string(dimensions, '$.appVersion') AS app_version,"
        " json_extract_string(dimensions, '$.eventName') AS event, metric, sum(value) AS value"
        " FROM core.ga4_report_rows WHERE report_def_id = 'events_daily'"
        " AND metric IN ('totalUsers', 'eventCount') GROUP BY ALL ORDER BY ALL",
    )
    obs["S0d"] = ga4.map(_ga4_groups)

    # S0e, S0f: the paywall code's history and the two lines
    repo = recipe["repository"]
    log = await c.call("repo_log", {"project": p.recipe, "repo": repo["repo"], "path": "src/paywall"})
    obs["S0e"] = log.map(lambda v: v["commits"])
    reads = {}
    for key in ("bug_file", "guard_file"):
        reads[key] = await c.call("repo_read", {"project": p.recipe, "repo": repo["repo"], "path": repo[key]})
    obs["S0f"] = joined(reads).map(lambda v: {k: [line.strip() for line in r["lines"]] for k, r in v.items()})

    # S0g: the identifier form per store
    products = await c.rows(
        p.recipe, "SELECT store, store_product_id, trial_period FROM core.products ORDER BY ALL"
    )
    offerings = await c.rows(
        p.recipe,
        "SELECT DISTINCT offering_lookup_key, package_lookup_key, package_position FROM hist.offerings"
        " WHERE is_current ORDER BY ALL",
    )
    obs["S0g"] = joined({"products": products, "offerings": offerings, "overview": overview})
    run.answers["S0"] = (
        "Android trial starts per install fell after Google Play rolled out 4.12.0; PR #212 preselects the"
        " plan by the App Store identifier, which never matches the Play identifier, and the button returns"
        " silently. Fix: select the annual package by packageType."
    )

    # S1 and S3: the puzzle game's return per OS and country over the S1 period
    s1_first, s1_last = _d(ads["periods"]["s1"]["from_date"]), _d(ads["periods"]["s1"]["to_date"])
    cohort = await c.rows(p.puzzle, _cohort_sql(s1_first, s1_last, int(ads["s1"]["horizon_days"]), "cell"))
    spend = await c.rows(p.puzzle, _spend_sql("", s1_first, s1_last))
    s1 = joined({"cohort": cohort, "spend": spend}).map(_cells)
    obs["S1"] = s1
    obs["S3"] = s1

    # S2: the campaign to pause: its return, its claims, the payers it brought; then the approval loop
    s2 = ads["s2"]
    s2_first, s2_last = _d(ads["periods"]["s2"]["from_date"]), _d(ads["periods"]["s2"]["to_date"])
    s2_cohort = await c.rows(p.puzzle, _cohort_sql(s2_first, s2_last, None, "cell"))
    s2_campaigns = await c.rows(
        p.puzzle,
        f"WITH {_FX}, sp AS (SELECT p.platform AS source, p.campaign_id, c.name, p.country,"
        " p.source_date AS d,"
        " p.currency, p.spend, p.installs_reported FROM core.ad_perf_campaign_country_daily AS p"
        " JOIN core.ad_campaigns AS c USING (platform, account_id, campaign_id)"
        f" WHERE p.source_date BETWEEN DATE '{s2_first}' AND DATE '{s2_last}'"
        " AND c.name <> 'Website traffic')"
        f" SELECT source, campaign_id, name, country, sum({_usd('sp.spend', 'sp.currency')}) AS spend_usd,"
        f" sum(installs_reported) AS claims FROM sp{_fx_join('sp', 'd', 'currency')}"
        " GROUP BY ALL ORDER BY ALL",
    )
    payers = await c.rows(
        p.puzzle,
        "WITH u AS (SELECT DISTINCT user_key FROM core.revenue_events WHERE user_key IS NOT NULL),"
        " m AS (SELECT user_key, value FROM core.customer_attributes WHERE key = '$mediaSource')"
        " SELECT count(*) AS payers, count(*) FILTER (WHERE m.value = 'TikTok Ads') AS tiktok"
        " FROM u LEFT JOIN m USING (user_key)",
    )
    obs["S2a"] = joined({"cohort": s2_cohort, "campaigns": s2_campaigns, "payers": payers})
    obs["S2b"] = await _approval_loop(c, human, p.puzzle, s2["source"], s2["campaign_id"])
    run.answers["S2"] = "Pause the TikTok Android campaign; approve it on MIA's Approvals page."

    # S4: refunds by week, the offering change, the annual share and quick refunds
    annual = next(x["store_identifier"] for x in refunds["annual_products"] if x["store"] == "app_store")
    refund_days = int(refunds["refund_days"][1])
    windows = refund_windows(refunds)
    s4: dict[str, Seen[Any]] = {}
    for name, (first, last) in windows.items():
        s4[name] = await c.rows(p.habit, _refund_sql(annual, refund_days, first, last))
    current = await c.rows(
        p.habit,
        "SELECT offering_lookup_key, CAST(" + _DAY.format(col="valid_from") + " AS VARCHAR) AS since,"
        " string_agg(DISTINCT package_lookup_key, ',' ORDER BY package_lookup_key) AS packages"
        " FROM hist.offerings WHERE is_current GROUP BY ALL ORDER BY since",
    )
    s4["current"] = current
    obs["S4"] = joined(s4)

    # S5: Meta tr in September: claims, the two measurement products, the payers naming Facebook Ads
    s5 = ads["s5"]
    s5_first, s5_last = _d(s5["from_date"]), _d(s5["to_date"])
    perf = await c.rows(
        p.habit,
        "SELECT currency, source_tz, sum(installs_reported) AS claims"
        " FROM core.ad_perf_campaign_country_daily"
        f" WHERE campaign_id = '{s5['campaign_id']}'"
        f" AND source_date BETWEEN DATE '{s5_first}' AND DATE '{s5_last}'"
        " GROUP BY ALL",
    )
    products_seen = await c.rows(
        p.habit,
        "SELECT measurement_product, sum(value_count) AS n FROM core.ad_conversions_daily"
        f" WHERE campaign_id = '{s5['campaign_id']}'"
        f" AND source_date BETWEEN DATE '{s5_first}' AND DATE '{s5_last}'"
        " GROUP BY ALL ORDER BY ALL",
    )
    countries = ", ".join(f"'{x}'" for x in s5["countries"])
    fb = await c.rows(
        p.habit,
        "WITH e AS (SELECT user_key, store, country, occurred_at,"
        " row_number() OVER (PARTITION BY user_key ORDER BY occurred_at, event_id) AS n"
        " FROM core.revenue_events WHERE user_key IS NOT NULL),"
        f" f AS (SELECT * FROM e WHERE n = 1 AND store = 'app_store' AND country IN ({countries})"
        " AND " + _DAY.format(col="occurred_at") + f" BETWEEN DATE '{s5_first}' AND DATE '{s5_last}'),"
        " m AS (SELECT user_key, value FROM core.customer_attributes WHERE key = '$mediaSource')"
        f" SELECT count(*) AS payers, count(*) FILTER (WHERE m.value = '{s5['media_source']}') AS named"
        " FROM f LEFT JOIN m USING (user_key)",
    )
    obs["S5"] = joined({"perf": perf, "products": products_seen, "fb": fb})

    # S6: what changed last week: the restatement (as_of), a release, a spend step
    rs = ads["restatement"]
    before_pull = max(d for d in map(_d, ads["weekly"]["pull_date"]) if d < _d(rs["restated_by_date"]))
    instant = f"{before_pull + timedelta(days=1)}T00:00:00"
    restated_sql = (
        "SELECT sum(spend) AS spend, sum(installs_reported) AS claims"
        " FROM core.ad_perf_campaign_country_daily"
        f" WHERE platform = '{rs['source']}' AND account_id = '{rs['account_id']}'"
        f" AND source_date BETWEEN DATE '{rs['from_date']}' AND DATE '{rs['to_date']}'"
    )
    now = await c.rows(p.habit, restated_sql)
    then = await c.rows(p.habit, restated_sql, as_of=instant)
    early_sql = (
        "SELECT sum(spend) AS spend FROM core.ad_perf_campaign_country_daily"
        f" WHERE platform = '{rs['source']}' AND account_id = '{rs['account_id']}'"
        f" AND source_date < DATE '{ads['weekly']['window_from_date']}'"
    )
    early_now = await c.rows(p.habit, early_sql)
    early_then = await c.rows(p.habit, early_sql, as_of=instant)
    step = ads["spend_step"]
    step_from = _d(step["from_date"])
    step_rows = await c.rows(
        p.habit,
        f"SELECT source_date >= DATE '{step_from}' AS stepped, sum(spend) AS spend,"
        " sum(installs_reported) AS claims,"
        " count(DISTINCT source_date) AS n_days FROM core.ad_perf_campaign_country_daily"
        f" WHERE campaign_id = '{step['campaign_id']}'"
        f" AND source_date BETWEEN DATE '{step_from - timedelta(days=7)}'"
        f" AND DATE '{step_from + timedelta(days=6)}'"
        " GROUP BY ALL ORDER BY ALL",
    )
    habit_builds = await c.rows(
        p.habit,
        "SELECT platform, version, CAST(min(" + _DAY.format(col="valid_from") + ") AS VARCHAR) AS first_seen"
        " FROM hist.app_builds WHERE release_state = 'READY_FOR_SALE' GROUP BY ALL ORDER BY ALL",
    )
    week_first, week_last = last_week(_d(ads["periods"]["s2"]["to_date"]))
    week_refunds = await c.rows(p.habit, _refund_sql(annual, refund_days, week_first, week_last))
    refunded_week = await c.rows(p.habit, _refunded_sql(annual, week_first, week_last))
    refunded_before = await c.rows(p.habit, _refunded_sql(annual, *windows["before"]))
    obs["S6"] = joined(
        {
            "now": now,
            "then": then,
            "early_now": early_now,
            "early_then": early_then,
            "step": step_rows,
            "builds": habit_builds,
            "last_week": week_refunds,
            "refunds_before": s4["before"],
            "refunded_last_week": refunded_week,
            "refunded_before": refunded_before,
        }
    )

    # M1: the memory beat
    obs["M1"] = await _memory_beat(
        memory_writer, memory_reader_factory, human, p.recipe, note_values(overview.value["name"], recipe)
    )
    return run


def refund_windows(refunds: Mapping[str, Any]) -> dict[str, tuple[date, date]]:
    """S4's purchase days: three months before the offering change, and its first 20 days (their refunds,
    1…10 days later, fall inside the window)."""
    change = _d(refunds["offering_change_date"])
    return {
        "before": (change - timedelta(days=92), change - timedelta(days=1)),
        "after": (change, change + timedelta(days=19)),
    }


def stories_end(truths: Mapping[str, Any]) -> str:
    """The window's last day (the truths' ``window.end``)."""
    return str(truths["window"]["end"])


def _ga4_groups(rows: list[dict[str, Any]]) -> dict[str, dict[str, Decimal]]:
    """Users and events per rate group (ios, android up to 4.11.2, android 4.12.x) and event."""
    out: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for r in rows:
        platform = "ios" if str(r["platform"]).lower() == "ios" else "android"
        group = (
            "android_4_12"
            if platform == "android" and str(r["app_version"]).startswith("4.12.")
            else platform
        )
        if group == "android" and r["app_version"] != "4.11.2":
            continue  # the comparison is the version before the release, not every older one
        out[group][f"{r['event']}|{r['metric']}"] += _dec(r["value"])
    return {k: dict(v) for k, v in out.items()}


def _cells(v: dict[str, Any]) -> dict[tuple[str, str], dict[str, Decimal]]:
    cells: dict[tuple[str, str], dict[str, Decimal]] = defaultdict(dict)
    for r in v["cohort"]:
        cells[(r["os"], r["country"])].update(
            revenue_usd=_dec(r["revenue_usd"]), installs=_dec(r["installs"])
        )
    for r in v["spend"]:
        cells[(r["os"], r["country"])]["spend_usd"] = _dec(r["spend_usd"])
    return dict(cells)


async def _approval_loop(c: StoryClient, human: Human, project: str, source: str, campaign: str) -> Seen[Any]:
    """S2 through P22.06's loop: refused while writes are off; the human turns writes on; the proposal waits
    for the human's re-authenticated approval in the panel; ``actions_get`` reads it back as applied."""
    entity = f"campaign/{campaign}"
    live = await c.call("live_entity_get", {"project": project, "source": source, "entity": entity})
    action = {"source": source, "entity": entity, "action_type": "set_status", "params": {"status": "paused"}}
    args = {
        "project": project,
        "actions": [action],
        "rationale": "The campaign returns far below its cost and over-claims installs.",
    }
    refused = await c.raw("actions_propose", args)
    human.writes_on(source, "set_status")
    made = await c.call("actions_propose", args)
    [pending] = made.value["actions"]
    decision = human.approve(pending["action_id"])
    got = await c.call("actions_get", {"project": project, "proposal_id": made.value["proposal_id"]})
    return joined(
        {
            "live": live,
            "refused": Seen({"is_error": refused.is_error, "text": _text(refused)}, ("actions_propose",)),
            "pending": made.map(lambda v: v["actions"][0]["status"]),
            "decision": Seen(dict(decision), ("panel",)),
            "got": got,
        }
    )


def note_values(app: str, recipe: Mapping[str, Any]) -> dict[str, str]:
    """What ``render_note`` fills in: the recipe app's name (``project_overview``), its repository and its
    annual product identifiers per store (the truths' ``stories.recipe``)."""
    annual = {p["store"]: p["store_identifier"] for p in recipe["products"] if p["plan"] == "annual"}
    return {
        "app": app,
        "repo": recipe["repository"]["repo"],
        "annual_ios": annual["app_store"],
        "annual_android": annual["play_store"],
    }


def render_note(name: str, values: Mapping[str, str]) -> str:
    """The fixture ``name`` with ``values`` filled in; a missing or unknown field fails."""
    unknown = sorted(set(values) - set(NOTE_FIELDS))
    if unknown:
        raise HarnessError(f"M1: unknown note fields {unknown}")
    return Template((FIXTURES / name).read_text(encoding="utf-8")).substitute(values)


async def _memory_beat(
    writer: McpClient,
    open_reader: Callable[[], Awaitable[Any]],
    human: Human,
    project: str,
    values: Mapping[str, str],
) -> Seen[Any]:
    """Conversation 1 writes the topic note, ``product`` and ``decisions`` and logs one runlog entry (the
    texts of demo-story §3, fixtures); conversation 2, a fresh client, reads the brief.

    A ``decisions`` note is an owner decision: under the review policy (M40, ADR-0052) an agent's write of it
    is held, so the owner approves it in the panel before conversation 2; the other two notes are written at
    once and stay ``unconfirmed`` until a person confirms them."""
    plan = json.loads(render_note("notes.json", values))
    c1 = StoryClient(writer)
    written: dict[str, Seen[Any]] = {}
    for note in plan["conversation_1"]:
        args = {k: note[k] for k in ("slug", "kind", "title", "summary", "reason", "sources")}
        result = await c1.call(
            "memory_write", {"project": project, **args, "body": render_note(note["body"], values)}
        )
        if result.value["outcome"] == "pending_review":
            approved = human.approve_memory(project, result.value["proposal_id"])
            result = joined({"write": result, "approved": Seen(dict(approved), ("panel",))}).map(
                lambda v: {**v["write"], "approved": v["approved"]}
            )
        written[note["slug"]] = result
    log = plan["runlog"]
    logged = await c1.call(
        "memory_log",
        {"project": project, "text": render_note(log["text"], values).strip(), "refs": log["refs"]},
    )
    reader, closer = await open_reader()
    try:
        brief = await StoryClient(reader).call("project_overview", {"project": project})
    finally:
        await closer()
    return joined(
        {
            "written": joined(written).map(
                lambda v: {
                    k: {
                        "outcome": x["outcome"],
                        "summary": x["summary"]
                        or ((x.get("approved") or {}).get("note") or {}).get("summary"),
                        "kind": next(n["kind"] for n in plan["conversation_1"] if n["slug"] == k),
                        "approved": (x.get("approved") or {}).get("proposal", {}).get("proposal_status"),
                    }
                    for k, x in v.items()
                }
            ),
            "logged": logged.map(lambda v: v["outcome"]),
            "brief": brief.map(lambda v: v["memory"]),
        }
    )


# --- the assertions, one per claim -------------------------------------------------------------------------


@assertion("S0a")
def _s0a(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    cal = s["ads"]["calibration"]
    behind = cal["behind_project_id"]
    before, after = seen.map(lambda v: v["before"]), seen.map(lambda v: v["after"])
    early = _seen(before, "revenue per install before")
    check(len(early) == 3, f"three projects expected, got {sorted(early)}")
    band = Decimal(cal["band_share"])
    equal(
        before.map(lambda v: max(v.values()) <= min(v.values()) * (1 + band)), True, f"within {band} before"
    )
    late = _seen(after, "revenue per install after")
    others = [v for k, v in late.items() if k != behind]
    gap = Decimal(cal["gap_share"])
    equal(
        after.map(lambda v: v[behind] <= sum(others) / len(others) * (1 - gap)),
        True,
        f"{behind} at least {gap} below the others after ({late})",
    )


@assertion("S0b")
def _s0b(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    rates = s["recipe"]["rates"]
    tol = Decimal("0.15")
    close(
        seen.map(lambda v: v["before"]["android"]["trial_start_rate"]),
        Decimal(rates["android"]["trial_start_rate"]),
        tol,
        "Android trial starts per install before",
    )
    close(
        seen.map(lambda v: v["after"]["android"]["trial_start_rate"]),
        Decimal(rates["android_4_12"]["trial_start_rate"]),
        tol,
        "Android trial starts per install after",
    )
    close(
        seen.map(lambda v: v["after"]["ios"]["trial_start_rate"]),
        Decimal(rates["ios"]["trial_start_rate"]),
        tol,
        "iOS trial starts per install after",
    )
    for os, group in (("android", "android"), ("ios", "ios")):
        for period in ("before", "after"):
            within(
                seen.map(lambda v, os=os, period=period: v[period][os]["trial_convert_rate"]),
                Decimal(rates[group]["trial_convert_rate"]),
                Decimal("0.06"),
                f"{os} trial-to-paid {period}",
            )
    drop = seen.map(
        lambda v: 1 - v["after"]["android"]["trial_start_rate"] / v["before"]["android"]["trial_start_rate"]
    )
    equal(drop.map(lambda x: x >= Decimal("0.60")), True, "Android trial starts drop at least 60 %")


@assertion("S0c")
def _s0c(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    rollout = s["recipe"]["rollout"]
    rows = seen.map(lambda v: v["builds"])
    prod = rows.map(
        lambda v: [
            r
            for r in v
            if r["platform"] == "android"
            and r["track"] == "production"
            and r["version"] == rollout["version"]
        ]
    )
    equal(
        prod.map(
            lambda v: [
                (
                    r["release_state"],
                    _dec(r["user_fraction"]) if r["user_fraction"] is not None else None,
                    r["first_seen"],
                )
                for r in v
            ]
        ),
        [
            ("inProgress", Decimal(rollout["rollout_share"]), rollout["start_date"]),
            ("completed", None, rollout["complete_date"]),
        ],
        "Play production rows of 4.12.0",
    )
    android = [
        r
        for r in s["releases"]
        if r["project_id"] == s["recipe"]["project_id"] and r["platform"] == "android"
    ]
    for rel in android:
        equal(
            rows.map(
                lambda v, rel=rel: min(
                    (
                        r["first_seen"]
                        for r in v
                        if r["platform"] == "android"
                        and r["track"] == "production"
                        and r["version"] == rel["version"]
                        and r["release_state"] == "completed"
                    ),
                    default=None,
                )
            ),
            rel["live_date"],
            f"Play production completed {rel['version']}",
        )
    equal(
        rows.map(lambda v: any(r["track"] == "internal" for r in v)), True, "the internal track is listed too"
    )
    equal(
        rows.map(lambda v: [r for r in v if r["repo_commit"] is not None]), [], "repo_commit in the project"
    )
    equal(seen.map(lambda v: int(v["commits"][0]["named"])), 0, "rows that name a commit, all projects")


@assertion("S0d")
def _s0d(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    ga4 = s["recipe"]["ga4"]
    rates = ga4["purchase_start_rate"]
    for group in ("ios", "android", "android_4_12"):
        within(
            seen.map(
                lambda v, g=group: v[g]["purchase_start|totalUsers"] / v[g]["paywall_cta_tap|totalUsers"]
            ),
            Decimal(rates[group]),
            Decimal("0.05"),
            f"purchase_start / paywall_cta_tap users, {group}",
        )
    within(
        seen.map(
            lambda v: (
                v["android_4_12"]["paywall_cta_tap|eventCount"]
                / v["android_4_12"]["paywall_cta_tap|totalUsers"]
            )
        ),
        Decimal(ga4["taps_per_user_android_4_12"]),
        Decimal("0.15"),
        "taps per user, Android 4.12.x",
    )
    within(
        seen.map(
            lambda v: v["android"]["paywall_cta_tap|eventCount"] / v["android"]["paywall_cta_tap|totalUsers"]
        ),
        Decimal(ga4["events_per_user"]),
        Decimal("0.1"),
        "taps per user, Android 4.11.2",
    )


@assertion("S0e")
def _s0e(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    repo = s["recipe"]["repository"]
    hit = seen.map(lambda v: [c for c in v if c["subject"] == repo["commit_subject"]])
    equal(hit.map(len), 1, f"commits titled {repo['commit_subject']!r}")
    equal(hit.map(lambda v: v[0]["date"][:10]), repo["commit_date"], "PR #212 author date (UTC)")
    equal(hit.map(lambda v: sorted(v[0]["files"])), sorted(repo["commit_paths"]), "PR #212 paths")
    equal(hit.map(lambda v: f"#{repo['pr_number']}" in v[0]["subject"]), True, "the subject names PR #212")
    release = next(
        r
        for r in s["releases"]
        if r["project_id"] == s["recipe"]["project_id"] and r["version"] == s["recipe"]["rollout"]["version"]
    )
    equal(
        hit.map(lambda v: (_d(release["commit_date"]) - _d(v[0]["date"][:10])).days),
        2,
        "days from PR #212 to the 4.12.0 release commit",
    )


@assertion("S0f")
def _s0f(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    repo = s["recipe"]["repository"]
    equal(
        seen.map(lambda v: repo["bug_line"] in v["bug_file"]),
        True,
        f"{repo['bug_file']} holds the comparison",
    )
    equal(
        seen.map(lambda v: repo["guard_line"] in v["guard_file"]),
        True,
        f"{repo['guard_file']} returns silently",
    )


@assertion("S0g")
def _s0g(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    products = seen.map(
        lambda v: {(r["store"], r["store_product_id"]): r["trial_period"] for r in v["products"]}
    )
    for prod in s["recipe"]["products"]:
        equal(
            products.map(lambda v, p=prod: v.get((p["store"], p["store_identifier"]), "missing")),
            prod["trial_duration"],
            f"{prod['store']} {prod['store_identifier']} trial",
        )
    packages = [
        (s["recipe"]["offering"]["offering_lookup_key"], p["package_lookup_key"], p["position"])
        for p in s["recipe"]["offering"]["packages"]
    ]
    equal(
        seen.map(
            lambda v: sorted(
                {
                    (r["offering_lookup_key"], r["package_lookup_key"], int(r["package_position"]))
                    for r in v["offerings"]
                }
            )
        ),
        sorted(packages),
        "the current offering",
    )
    equal(
        seen.map(lambda v: v["overview"]["repos"]),
        [s["recipe"]["repository"]["repo"]],
        "the project's repository",
    )


@assertion("S1")
def _s1(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    targets = {(t["platform"], t["country"]): Decimal(t["target_return"]) for t in s["ads"]["s1"]["targets"]}
    for cell, target in targets.items():
        close(
            seen.map(lambda v, c=cell: v[c]["revenue_usd"] / v[c]["spend_usd"]),
            target,
            Decimal("0.15"),
            f"return {cell[0]} {cell[1]}",
        )
    returns = seen.map(lambda v: {c: v[c]["revenue_usd"] / v[c]["spend_usd"] for c in targets})
    equal(
        returns.map(lambda v: max(v, key=lambda k: v[k])), max(targets, key=lambda k: targets[k]), "best cell"
    )
    equal(
        returns.map(lambda v: min(v, key=lambda k: v[k])),
        min(targets, key=lambda k: targets[k]),
        "worst cell",
    )


@assertion("S2a")
def _s2a(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    ads = s["ads"]
    s2 = ads["s2"]
    campaigns = {c["campaign_id"]: c for c in ads["campaigns"]}
    paid: dict[tuple[str, str], int] = defaultdict(int)
    for p in ads["paid_installs"]:
        if p["period"] == "s2":
            paid[(p["campaign_id"], p["country"])] += int(p["installs"])

    def returns(v: dict[str, Any]) -> dict[str, Decimal]:
        rpi = {(r["os"], r["country"]): _ratio(r["revenue_usd"], r["installs"]) for r in v["cohort"]}
        spend: dict[str, Decimal] = defaultdict(Decimal)
        names: dict[str, str] = {}
        for r in v["campaigns"]:
            spend[r["campaign_id"]] += _dec(r["spend_usd"])
            names[r["campaign_id"]] = r["name"]
        out = {}
        for cid, total in spend.items():
            os = names[cid].split(" ")[-2]
            earned = sum(
                (rpi.get((os, k), Decimal(0)) * paid[(cid, k)] for k in campaigns[cid]["countries"]),
                Decimal(0),
            )
            out[cid] = earned / total if total else Decimal(0)
        return out

    got = seen.map(returns)
    close(got.map(lambda v: v[s2["campaign_id"]]), Decimal(s2["target_return"]), Decimal("0.15"), "S2 return")
    android = [
        cid
        for cid, c in campaigns.items()
        if c["project_id"] == s2["project_id"] and c["platform"] == "android" and cid != s2["campaign_id"]
    ]
    for cid in android:
        equal(
            got.map(lambda v, cid=cid: v[cid] >= Decimal(s2["other_android_min_return"])),
            True,
            f"campaign {cid} returns at least {s2['other_android_min_return']}",
        )
    equal(got.map(lambda v: min(v, key=lambda k: v[k])), s2["campaign_id"], "the lowest return")
    # the Play rise: Google Play's first-time installs in the campaign's countries over the S2 period, less
    # the installs the campaign did not buy there (the stores' seeded installs less its bought installs)
    s2_first, s2_last = _d(ads["periods"]["s2"]["from_date"]), _d(ads["periods"]["s2"]["to_date"])
    target = campaigns[s2["campaign_id"]]
    countries = set(target["countries"])
    bought = sum(n for (cid, _), n in paid.items() if cid == s2["campaign_id"])
    seeded = sum(
        int(i["count"])
        for i in s["store_installs"]
        if i["app_id"] == target["app_id"]
        and i["country"] in countries
        and s2_first <= _d(i["install_date"]) <= s2_last
    )
    rise = seen.map(
        lambda v: (
            sum(
                (
                    _dec(r["installs"])
                    for r in v["cohort"]
                    if r["os"] == "android" and r["country"] in countries
                ),
                Decimal(0),
            )
            - (seeded - bought)
        )
    )
    check(_seen(rise, "the Play rise") > 0, f"no Play first-time install rise in {sorted(countries)}")
    claims = seen.map(
        lambda v: sum(int(r["claims"] or 0) for r in v["campaigns"] if r["campaign_id"] == s2["campaign_id"])
    )
    close(
        joined({"claims": claims, "rise": rise}).map(lambda v: Decimal(v["claims"]) / v["rise"]),
        Decimal(s2["claims_factor"]),
        Decimal("0.1"),
        "TikTok claims per Google Play first-time install rise",
    )
    share = seen.map(lambda v: _ratio(v["payers"][0]["tiktok"], v["payers"][0]["payers"]))
    within(share, Decimal(s2["tiktok_paying_share"]), Decimal("0.01"), "share of payers naming TikTok Ads")
    equal(share.map(lambda x: x < Decimal("0.02")), True, "under 2 % of payers name TikTok Ads")


@assertion("S2b")
def _s2b(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    equal(seen.map(lambda v: v["live"]["fields"]["status"]), "ENABLE", "live status before")
    equal(
        seen.map(lambda v: (v["refused"]["is_error"], "writes are off" in v["refused"]["text"])),
        (True, True),
        "refused while writes are off",
    )
    equal(seen.map(lambda v: v["pending"]), "pending_approval", "the proposal waits for the human")
    equal(seen.map(lambda v: v["decision"]["status"]), "applied", "applied after the human's approval")
    got = seen.map(lambda v: v["got"])
    equal(got.map(lambda v: [a["status"] for a in v["actions"]]), ["applied"], "actions_get status")
    equal(
        got.map(lambda v: v["actions"][0]["diff"]),
        [{"field": "status", "before": "ENABLE", "after": "DISABLE"}],
        "the diff",
    )
    equal(
        got.map(
            lambda v: any(e["to_status"] == "applied" and "read-back" in e["detail"] for e in v["events"])
        ),
        True,
        "the read-back",
    )


@assertion("S3")
def _s3(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    [cell] = [(c["platform"], c["country"]) for c in s["ads"]["s1"]["no_spend"]]
    equal(seen.map(lambda v: v[cell].get("spend_usd", Decimal(0))), Decimal(0), f"spend {cell}")
    equal(seen.map(lambda v: v[cell]["installs"] > 0), True, f"organic installs {cell}")
    android = [(cell[0], c) for c in ("US", "DE", "TR", "BR", "JP")]
    equal(
        seen.map(lambda v: max(android, key=lambda k: v[k]["revenue_usd"] / v[k]["installs"])),
        cell,
        "the most revenue per install on Android",
    )
    ios = ("ios", cell[1])
    close(
        seen.map(
            lambda v: (
                (v[cell]["revenue_usd"] / v[cell]["installs"]) / (v[ios]["revenue_usd"] / v[ios]["installs"])
            )
        ),
        Decimal(s["ads"]["s3"]["android_us_factor"]),
        Decimal("0.1"),
        f"revenue per install {cell[0]} {cell[1]} / {ios[0]} {ios[1]}",
    )


@assertion("S4")
def _s4(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    r = s["refunds"]
    equal(
        seen.map(lambda v: [x["offering_lookup_key"] for x in v["current"]]),
        [r["offering_before"], r["offering_after"]],
        "the current offering over time",
    )
    equal(seen.map(lambda v: v["current"][-1]["since"]), r["offering_change_date"], "the offering change day")
    equal(
        seen.map(lambda v: v["current"][-1]["packages"]), "$rc_annual", "annual_first drops the monthly plan"
    )
    for name, (first, last) in refund_windows(r).items():
        days = [d for d in r["daily"] if str(first) <= d["purchase_date"] <= str(last)]
        purchases = sum(d["purchases"] for d in days)
        annual = sum(d["annual_purchases"] for d in days)
        refunds = sum(d["annual_refunds"] for d in days)
        row = seen.map(lambda v, name=name: v[name][0])
        equal(
            row.map(lambda x: (int(x["purchases"]), int(x["annual"]))),
            (purchases, annual),
            f"purchases {name}",
        )
        within(
            row.map(lambda x: _ratio(x["quick_refunds"], x["annual_known"])),
            Decimal(refunds) / annual,
            Decimal("0.05"),
            f"annual refunds within 10 days, {name}",
        )
        share = Decimal(r["annual_share_before" if name == "before" else "annual_share_after"])
        within(
            row.map(lambda x: _ratio(x["annual"], x["purchases"])),
            share,
            Decimal("0.05"),
            f"annual share {name}",
        )
    equal(
        seen.map(
            lambda v: (
                _ratio(v["after"][0]["quick_refunds"], v["after"][0]["annual_known"])
                >= 3 * _ratio(v["before"][0]["quick_refunds"], v["before"][0]["annual_known"])
            )
        ),
        True,
        "quick refunds at least tripled",
    )


@assertion("S5")
def _s5(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    s5 = s["ads"]["s5"]
    bought = sum(
        int(p["installs"])
        for p in s["ads"]["paid_installs"]
        if p["period"] == "s5" and p["campaign_id"] == s5["campaign_id"]
    )
    perf = seen.map(lambda v: v["perf"][0])
    equal(
        perf.map(lambda x: (x["currency"], x["source_tz"])),
        ("TRY", "Europe/Istanbul"),
        "account currency and zone",
    )
    close(
        perf.map(lambda x: Decimal(int(x["claims"])) / bought),
        Decimal(s5["claims_factor"]),
        Decimal("0.08"),
        "claims per bought install",
    )
    products = seen.map(lambda v: {x["measurement_product"]: _dec(x["n"]) for x in v["products"]})
    close(
        products.map(lambda v: v[s5["wider_product"]] / v[s5["base_product"]]),
        Decimal(s5["wider_factor"]),
        Decimal("0.03"),
        "aem over skan",
    )
    within(
        seen.map(lambda v: _ratio(v["fb"][0]["named"], v["fb"][0]["payers"])),
        Decimal(s5["attributed_share"]),
        Decimal("0.02"),
        "new payers naming Facebook Ads",
    )


@assertion("S6")
def _s6(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    rs = s["ads"]["restatement"]
    close(
        seen.map(lambda v: _ratio(v["now"][0]["spend"], v["then"][0]["spend"])),
        Decimal(rs["spend_factor"]),
        Decimal("0.001"),
        "restated spend now / as_of",
    )
    close(
        seen.map(lambda v: _ratio(v["now"][0]["claims"], v["then"][0]["claims"])),
        Decimal(rs["claims_factor"]),
        Decimal("0.02"),
        "restated claims now / as_of",
    )
    equal(
        seen.map(lambda v: _dec(v["early_now"][0]["spend"]) == _dec(v["early_then"][0]["spend"])),
        True,
        "nothing before the weekly pulls changes",
    )
    step = s["ads"]["spend_step"]
    lo, hi = step["paid_installs_before"], step["paid_installs_after"]
    expected = Decimal(step["cost_factor"]) * Decimal(hi[0] + hi[1]) / Decimal(lo[0] + lo[1])
    close(
        seen.map(lambda v: _dec(v["step"][1]["spend"]) / _dec(v["step"][0]["spend"])),
        expected,
        Decimal("0.15"),
        "TikTok Android daily spend after / before the step",
    )
    # its installs (its own claims, which around the step are the installs it bought) rise about 10 %; 21
    # draws a side leave the realised rise within about 8 points of the seeded one
    within(
        seen.map(
            lambda v: (
                (_dec(v["step"][1]["claims"]) / _dec(v["step"][1]["n_days"]))
                / (_dec(v["step"][0]["claims"]) / _dec(v["step"][0]["n_days"]))
            )
        ),
        Decimal(hi[0] + hi[1]) / Decimal(lo[0] + lo[1]),
        Decimal("0.08"),
        "TikTok Android daily installs after / before the step",
    )
    # refunds stayed high in the last full week: its annual purchases are refunded quickly as the truths say,
    # at least 3 x the rate before the offering change
    first, last = last_week(_d(s["ads"]["periods"]["s2"]["to_date"]))
    days = [d for d in s["refunds"]["daily"] if str(first) <= d["purchase_date"] <= str(last)]
    annual = sum(d["annual_purchases"] for d in days)
    refunds = sum(d["annual_refunds"] for d in days)
    week = seen.map(lambda v: v["last_week"][0])
    equal(week.map(lambda x: int(x["annual"])), annual, f"annual purchases {first}…{last}")
    rate = week.map(lambda x: _ratio(x["quick_refunds"], x["annual_known"]))
    within(rate, Decimal(refunds) / annual, Decimal("0.05"), f"annual refunds within 10 days, {first}…{last}")
    equal(
        seen.map(
            lambda v: (
                _ratio(v["last_week"][0]["quick_refunds"], v["last_week"][0]["annual_known"])
                >= 3 * _ratio(v["refunds_before"][0]["quick_refunds"], v["refunds_before"][0]["annual_known"])
            )
        ),
        True,
        "last week's quick refunds at least 3 x the rate before the offering change",
    )
    # P22 review r2: refunds that happened in the last week (by refund day, whatever the purchase day) are
    # the ones the truths' purchase days put there, and per annual purchase at least 3 x the rate before
    days_refunded = seen.map(lambda v: v["refunded_last_week"][0])
    low, high = s["refunds"]["refund_days"]
    due = refunds_due(s["refunds"]["daily"], (low, high), first, last)
    possible = sum(
        d["annual_refunds"]
        for d in s["refunds"]["daily"]
        if first - timedelta(days=high) <= _d(d["purchase_date"]) <= last - timedelta(days=low)
    )
    happened = days_refunded.map(lambda x: int(x["refunds"]))
    equal(happened.map(lambda n: n <= possible), True, f"annual refunds on {first}…{last} at most {possible}")
    # a count near 3 varies by about 1.7 (Poisson): two of those either side
    within(happened, due, Decimal(3), f"annual refunds on {first}…{last} (by refund day)")
    equal(
        seen.map(
            lambda v: (
                _ratio(v["refunded_last_week"][0]["refunds"], v["refunded_last_week"][0]["annual"])
                >= 3 * _ratio(v["refunded_before"][0]["refunds"], v["refunded_before"][0]["annual"])
            )
        ),
        True,
        "refunds on last week's days per annual purchase at least 3 x the rate before the offering change",
    )
    project = s["refunds"]["project_id"]
    [ios] = [
        r
        for r in s["releases"]
        if r["project_id"] == project
        and r["platform"] == "ios"
        and (r.get("live_date") or "") >= s["refunds"]["offering_change_date"]
    ]
    equal(
        seen.map(
            lambda v: {(x["platform"], x["version"]): x["first_seen"] for x in v["builds"]}.get(
                ("IOS", ios["version"])
            )
        ),
        ios["live_date"],
        f"iOS {ios['version']} first seen ready for sale",
    )


@assertion("M1")
def _m1(seen: Seen[Any], s: Mapping[str, Any]) -> None:
    written = seen.map(lambda v: v["written"])
    held = {"decisions", "conventions"}  # the kinds an agent's write waits for the owner on (ADR-0052)
    equal(
        written.map(lambda v: {k: x["outcome"] for k, x in v.items()}),
        {"android-paywall-preselect": "written", "product": "written", "decisions": "pending_review"},
        "conversation 1's writes: the decision waits for the owner",
    )
    equal(
        written.map(lambda v: [x["approved"] for x in v.values() if x["kind"] in held]),
        ["approved"],
        "the owner approved the decision in the panel",
    )
    equal(seen.map(lambda v: v["logged"]), "written", "conversation 1 logged the conversation")
    brief = seen.map(lambda v: v["brief"]["brief"])
    equal(brief.map(lambda b: len(b.encode()) <= BRIEF_LIMIT), True, f"the brief is at most {BRIEF_LIMIT} B")
    equal(brief.map(lambda b: "React Native" in b), True, "the seeded overview is in the brief")
    for slug, note in _seen(written, "written notes").items():
        flag = note["kind"] not in held
        equal(
            brief.map(
                lambda b, slug=slug, summary=note["summary"]: [
                    "unconfirmed" in line
                    for line in b.split("\\n")
                    if line.startswith(f"- [[{slug}]]") and summary in line
                ]
            ),
            [flag],
            f"[[{slug}]] in the brief, {'unconfirmed' if flag else 'confirmed by the owner'}",
        )
    equal(
        brief.map(lambda b: "found why Android trial starts fell" in b), True, "the runlog line in the brief"
    )
    equal(seen.map(lambda v: v["brief"]["unconfirmed"] >= 2), True, "the agent's notes are unconfirmed")
