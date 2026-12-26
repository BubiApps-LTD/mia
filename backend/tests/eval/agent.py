# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: S608 - the agent builds its SQL from fixed text only; MIA's sandbox runs it (S-02)

"""The fixed agent of ``eval_agent_pack`` (P11.02, docs/development/gates.md).

A deterministic, scripted MCP client that answers the core questions Q-01…Q-08
(docs/product/core-questions.md) for one project. It knows nothing but the MCP tools: it reads the
catalog, checks which of the data a question needs has rows in the project, queries that data with
``sql_query`` (paging with ``sql_page``) and computes its answer itself. The arithmetic (sums, currency
conversion, the tROAS ratio) is the agent's, never MIA's (U-01, ADR-0002): MIA only serves the rows.

Method per question (fixed, so the evaluator can compare numbers):

- A question names **required** data groups: each group needs at least one table that is in the catalog
  and has rows in the project. A missing group makes the answer ``unsupported`` (an explicit refusal with
  the missing tables, no numbers).
- **Optional** tables and data-derived gaps (e.g. claims without a campaign ID) turn an answer
  ``partial``: the numbers are given and the unsupported parts are stated.
- Money is converted to USD with the ECB euro reference rates of ``core.fx_rates``: the last fixing on or
  before the day (spend: ``source_date``; revenue: the UTC day of ``occurred_at``).
- tROAS is blended: all purchase revenue of the project over all spend bound to it, whole period.

The agent never imports ``mia``: what it knows comes over MCP, with provenance recorded per answer.
"""

import json
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal, Protocol

from mcp.types import CallToolResult

Status = Literal["answered", "partial", "unsupported"]

PERF = "core.ad_perf_campaign_country_daily"
REVENUE = "core.revenue_events"
FX = "core.fx_rates"
CAMPAIGN_APP = "link.campaign_app"
CLAIMS = "link.attribution_claims"
INSTALLS = "core.store_installs_daily"


@dataclass(frozen=True)
class Need:
    required: tuple[tuple[str, ...], ...]
    """Groups of tables; each group needs at least one table with rows."""
    optional: tuple[tuple[str, str], ...] = ()
    """(table, the part of the answer it would add) — stated as unsupported when empty."""


NEEDS: dict[str, Need] = {
    "Q-01": Need(
        ((PERF,), (REVENUE,), (FX,), (CAMPAIGN_APP,)),
        (
            ("core.ad_revenue_daily", "ad revenue (only purchase revenue is counted)"),
            ("core.user_ad_revenue", "user-level ad revenue"),
        ),
    ),
    "Q-02": Need(
        ((PERF,), ("core.ad_campaigns",)),
        (
            ("core.ad_sets", "ad set level series (campaign level only)"),
            ("core.ad_change_events", "when budget and bid changes happened and who made them"),
        ),
    ),
    "Q-03": Need((("core.ad_sets",), ("core.creatives",), ("core.ad_creative_map",), (PERF,))),
    "Q-04": Need(
        ((INSTALLS,), (REVENUE,), (PERF,), (FX,)),
        (
            ("core.store_engagement_daily", "store page views and conversion by country"),
            ("core.ga4_report_rows", "organic vs. paid split from analytics"),
        ),
    ),
    "Q-05": Need(
        (("core.asa_keywords",), ("core.asa_search_terms_daily",)),
        (
            ("core.asa_search_term_popularity", "search term popularity outside campaigns"),
            ("core.asa_impression_share", "impression share"),
        ),
    ),
    "Q-06": Need((("core.ga4_report_rows", "core.firebase_events"), (REVENUE,))),
    "Q-07": Need(
        (
            ("core.ga4_report_rows", "core.firebase_events"),
            ("hist.product_prices", "hist.offerings", "hist.paywall_config", "core.experiment_enrollments"),
            ("core.project_repos",),
        )
    ),
    "Q-08": Need(
        ((CLAIMS,), (INSTALLS,), (PERF,), (REVENUE,)),
        (
            ("link.user_identity", "cross-source user matching (who is the same user in each source)"),
            ("core.mmp_installs", "MMP install attribution"),
        ),
    ),
}
QUESTIONS: tuple[str, ...] = tuple(NEEDS)

# The ECB fixes rates against the euro; the agent converts through EUR to USD.
_FX_CTE = "fx AS (SELECT source_date, quote, rate FROM core.fx_rates WHERE base = 'EUR')"


def _usd(amount: str, currency: str) -> str:
    """SQL that converts ``amount`` in ``currency`` to USD; needs the ``q`` and ``u`` FX joins of the day."""
    return (
        f"CASE WHEN {currency} = 'USD' THEN {amount}"
        f" WHEN {currency} = 'EUR' THEN {amount} * u.rate"
        f" ELSE {amount} / q.rate * u.rate END"
    )


def _fx_joins(alias: str, day: str, currency: str) -> str:
    return (
        f" ASOF LEFT JOIN fx AS q ON q.quote = {alias}.{currency} AND {alias}.{day} >= q.source_date"
        f" ASOF LEFT JOIN fx AS u ON u.quote = 'USD' AND {alias}.{day} >= u.source_date"
    )


# Revenue rows of the project with their app and the UTC day of the event.
_REV_CTE = (
    "rev AS (SELECT a.app_id, CAST(timezone('UTC', r.occurred_at) AS DATE) AS d, r.currency, r.price,"
    " r.country FROM core.revenue_events AS r JOIN core.apps AS a"
    " ON (r.store = 'app_store' AND a.platform = 'ios' AND a.bundle_id = r.store_app_ref)"
    " OR (r.store = 'play_store' AND a.platform = 'android' AND a.package_name = r.store_app_ref))"
)
# Spend rows of the project with the app the source-reported key resolves to (NULL when it does not).
_SPEND_CTE = (
    "sp AS (SELECT p.platform, p.campaign_id, c.app_id, p.source_date AS d, p.currency, p.spend, p.country"
    " FROM core.ad_perf_campaign_country_daily AS p LEFT JOIN link.campaign_app AS c"
    " ON c.platform = p.platform AND c.campaign_id = p.campaign_id AND c.account_id = p.account_id)"
)
_INSTALLS_SQL = (
    "SELECT a.app_id, i.country, sum(i.first_time_installs) AS installs"
    " FROM core.store_installs_daily AS i JOIN core.apps AS a"
    " ON (i.source = 'app_store_connect' AND a.platform = 'ios' AND a.apple_adam_id = i.store_app_ref)"
    " OR (i.source = 'google_play' AND a.platform = 'android' AND a.package_name = i.store_app_ref)"
    " GROUP BY ALL ORDER BY ALL"
)


class McpClient(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> CallToolResult: ...


@dataclass
class Answer:
    question: str
    project: str
    status: Status
    numbers: dict[str, Any] = field(default_factory=dict)
    """Named figures; keys of nested dicts are strings joined with ``|``."""
    unsupported: list[str] = field(default_factory=list)
    """Parts of the question the data cannot answer, stated explicitly."""
    missing: list[str] = field(default_factory=list)
    """Required tables with no rows (an ``unsupported`` answer names them)."""
    notes: list[str] = field(default_factory=list)
    """Caveats the agent passes on (privacy suppression, overlapping claims...)."""
    provenance: dict[str, str | None] = field(default_factory=dict)
    """table -> last pull of every table the answer read (from the results' provenance, U-03)."""


class ToolError(RuntimeError):
    pass


def _text(result: CallToolResult) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


class FixedAgent:
    def __init__(self, client: McpClient, budget: int = 8000) -> None:
        self.client = client
        self.budget = budget
        self.catalog: set[str] | None = None

    async def _call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        result = await self.client.call_tool(tool, args)
        if result.is_error or result.structured_content is None:
            raise ToolError(f"{tool}: {_text(result)[:500]}")
        if "provenance" not in _text(result)[:40]:
            raise ToolError(f"{tool}: the result does not start with provenance (U-03)")
        return dict(result.structured_content)

    async def query(self, project: str, sql: str, answer: Answer) -> list[dict[str, Any]]:
        """Run ``sql`` in the project and follow every page; record the provenance of the result."""
        page = await self._call("sql_query", {"project": project, "sql": sql, "budget": self.budget})
        columns: list[str] = page["columns"]
        rows: list[list[Any]] = list(page["rows"])
        for table in page["provenance"].get("tables", []):
            answer.provenance[table["table"]] = table["last_pull"]
        while page["query_id"] is not None:
            page = await self._call("sql_page", {"project": project, "query_id": page["query_id"]})
            rows.extend(page["rows"])
        return [dict(zip(columns, r, strict=True)) for r in rows]

    async def tables(self) -> set[str]:
        if self.catalog is None:
            listed = await self._call("catalog_list", {})
            tables = {t["table"] for t in listed["tables"]}
            while listed["next_cursor"] is not None:  # the listing pages within the budget (P14.21)
                listed = await self._call("catalog_list", {"cursor": listed["next_cursor"]})
                tables |= {t["table"] for t in listed["tables"]}
            self.catalog = tables
        return self.catalog

    async def row_counts(self, project: str, names: set[str], answer: Answer) -> dict[str, int]:
        """Rows per table in the project; a table outside the catalog counts as 0."""
        present = sorted(names & await self.tables())
        counts = dict.fromkeys(names, 0)
        if present:
            sql = " UNION ALL ".join(f"SELECT '{t}' AS t, count(*) AS n FROM {t}" for t in present)
            probe = Answer(answer.question, project, "answered")  # availability is not part of the answer
            for row in await self.query(project, sql, probe):
                counts[row["t"]] = int(row["n"])
        return counts

    async def answer(self, question: str, project: str) -> Answer:
        need = NEEDS[question]
        answer = Answer(question, project, "answered")
        names = {t for group in need.required for t in group} | {t for t, _ in need.optional}
        counts = await self.row_counts(project, names, answer)
        for group in need.required:
            if not any(counts[t] for t in group):
                answer.missing.extend(group)
        if answer.missing:
            answer.status = "unsupported"
            answer.unsupported.append(
                f"{question} cannot be answered with MIA data in {project}: no rows in "
                + ", ".join(answer.missing)
            )
            return answer
        for table, part in need.optional:
            if not counts[table]:
                answer.unsupported.append(f"{part}: {table} has no rows")
        await getattr(self, "_" + question.replace("-", "").lower())(project, answer)
        if answer.unsupported:
            answer.status = "partial"
        return answer

    async def answer_all(self, project: str) -> dict[str, Answer]:
        return {q: await self.answer(q, project) for q in QUESTIONS}

    # --- the questions ---------------------------------------------------------------------------------

    async def _q01(self, project: str, answer: Answer) -> None:
        """Q-01: tROAS by app, platform and country."""
        campaigns = await self.query(
            project,
            f"WITH {_SPEND_CTE} SELECT platform, campaign_id, app_id, currency, sum(spend) AS spend"
            " FROM sp GROUP BY ALL ORDER BY ALL",
            answer,
        )
        by_campaign = {
            f"{r['platform']}|{r['campaign_id']}": {
                "app_id": r["app_id"],
                "currency": r["currency"],
                "amount": Decimal(r["spend"]),
            }
            for r in campaigns
        }
        revenue = await self.query(
            project,
            f"WITH {_REV_CTE} SELECT app_id, currency, sum(price) AS amount"
            " FROM rev GROUP BY ALL ORDER BY ALL",
            answer,
        )
        revenue_by_app = {f"{r['app_id']}|{r['currency']}": Decimal(r["amount"]) for r in revenue}
        usd = await self.query(
            project,
            f"WITH {_FX_CTE}, {_SPEND_CTE}, {_REV_CTE},"
            f" s AS (SELECT sp.app_id, sp.country, {_usd('sp.spend', 'sp.currency')} AS spend_usd"
            f" FROM sp{_fx_joins('sp', 'd', 'currency')}),"
            f" r AS (SELECT rev.app_id, rev.country, {_usd('rev.price', 'rev.currency')} AS revenue_usd"
            f" FROM rev{_fx_joins('rev', 'd', 'currency')})"
            " SELECT 'spend' AS kind, app_id, country, sum(spend_usd) AS usd FROM s GROUP BY ALL"
            " UNION ALL SELECT 'revenue', app_id, country, sum(revenue_usd) FROM r GROUP BY ALL"
            " ORDER BY ALL",
            answer,
        )
        spend_usd: dict[str, Decimal] = defaultdict(Decimal)
        revenue_usd: dict[str, Decimal] = defaultdict(Decimal)
        country_spend: dict[str, Decimal] = defaultdict(Decimal)
        country_revenue: dict[str, Decimal] = defaultdict(Decimal)
        for r in usd:
            value = Decimal(str(r["usd"]))
            app = r["app_id"] or "unresolved"
            if r["kind"] == "spend":
                spend_usd[app] += value
                country_spend[r["country"]] += value
            else:
                revenue_usd[app] += value
                country_revenue[r["country"]] += value
        total_spend = sum(spend_usd.values(), Decimal(0))
        total_revenue = sum(revenue_usd.values(), Decimal(0))
        answer.numbers = {
            "spend_by_campaign": by_campaign,
            "revenue_by_app": revenue_by_app,
            "spend_usd_by_app": dict(spend_usd),
            "revenue_usd_by_app": dict(revenue_usd),
            "spend_usd_by_country": dict(country_spend),
            "revenue_usd_by_country": dict(country_revenue),
            "spend_usd": total_spend,
            "revenue_usd": total_revenue,
            "troas": total_revenue / total_spend if total_spend else None,
            "troas_by_app": {
                app: revenue_usd[app] / spend_usd[app] for app in sorted(spend_usd) if app != "unresolved"
            },
        }
        unresolved = sorted(k for k, v in by_campaign.items() if v["app_id"] is None)
        if unresolved:
            answer.unsupported.append(
                f"app/platform split of {len(unresolved)} campaigns ({', '.join(unresolved)}): bound to the"
                f" project but {CAMPAIGN_APP}.app_id is NULL; their spend counts at project level only"
            )
        answer.notes.append(
            "tROAS is blended: all purchase revenue of the project over all spend bound to it, in USD"
            " at the ECB rate of the day"
        )

    async def _q02(self, project: str, answer: Answer) -> None:
        """Q-02: ad sets with growing or falling ROAS."""
        rows = await self.query(
            project,
            "SELECT platform, campaign_id, strftime(source_date, '%Y-%m') AS month, currency,"
            f" sum(spend) AS spend FROM {PERF} GROUP BY ALL ORDER BY ALL",
            answer,
        )
        monthly = {f"{r['platform']}|{r['campaign_id']}|{r['month']}": Decimal(r["spend"]) for r in rows}
        keyed = await self.query(
            project,
            f"SELECT count(campaign_id) AS n FROM {CLAIMS}",
            answer,
        )
        values = await self.query(
            project, "SELECT count(value_amount) AS n FROM core.ad_conversions_daily", answer
        )
        answer.numbers = {"monthly_spend": monthly}
        if not keyed[0]["n"] and not values[0]["n"]:
            answer.unsupported.append(
                f"revenue per campaign or ad set, so the ROAS trend itself: {CLAIMS} carries no campaign_id"
                " and core.ad_conversions_daily no conversion value; only the spend series is given"
            )

    async def _q03(self, project: str, answer: Answer) -> None:  # pragma: no cover - never supported on demo
        raise NotImplementedError("Q-03 needs ad set, creative and live state data")

    async def _q04(self, project: str, answer: Answer) -> None:
        """Q-04: which country to advertise in."""
        installs = await self.query(project, _INSTALLS_SQL, answer)
        usd = await self.query(
            project,
            f"WITH {_FX_CTE}, {_SPEND_CTE}, {_REV_CTE}"
            f" SELECT 'spend' AS kind, sp.country, sum({_usd('sp.spend', 'sp.currency')}) AS usd"
            f" FROM sp{_fx_joins('sp', 'd', 'currency')} GROUP BY ALL"
            f" UNION ALL SELECT 'revenue', rev.country, sum({_usd('rev.price', 'rev.currency')})"
            f" FROM rev{_fx_joins('rev', 'd', 'currency')} GROUP BY ALL ORDER BY ALL",
            answer,
        )
        answer.numbers = {
            "installs": {f"{r['app_id']}|{r['country']}": int(r["installs"]) for r in installs},
            "spend_usd_by_country": {
                r["country"]: Decimal(str(r["usd"])) for r in usd if r["kind"] == "spend"
            },
            "revenue_usd_by_country": {
                r["country"]: Decimal(str(r["usd"])) for r in usd if r["kind"] == "revenue"
            },
        }
        if any(r["country"] == "ZZ" for r in installs):
            answer.notes.append(
                "privacy suppression: App Store rows below the threshold are reported under country ZZ,"
                " so per-country iOS installs are lower bounds"
            )

    async def _q05(self, project: str, answer: Answer) -> None:  # pragma: no cover - never supported on demo
        raise NotImplementedError("Q-05 needs Apple Ads keyword data")

    async def _q06(self, project: str, answer: Answer) -> None:
        """Q-06: the funnel steps by platform from GA4 (aggregate) and the trial chain from RevenueCat."""
        ga4 = await self.query(
            project,
            "SELECT dimensions, metric, sum(value) AS total FROM core.ga4_report_rows"
            " WHERE report_def_id = 'events_daily' AND metric IN ('totalUsers', 'eventCount')"
            " GROUP BY ALL ORDER BY ALL",
            answer,
        )
        users: dict[str, int] = defaultdict(int)
        events: dict[str, int] = defaultdict(int)
        for r in ga4:
            dims = json.loads(r["dimensions"])
            key = f"{dims['platform']}|{dims['eventName']}"
            target = users if r["metric"] == "totalUsers" else events
            target[key] += int(Decimal(str(r["total"])))
        trials = await self.query(
            project,
            f"SELECT store, event_type, count(*) AS n FROM {REVENUE}"
            " WHERE event_type IN ('trial_start', 'trial_convert') GROUP BY ALL ORDER BY ALL",
            answer,
        )
        answer.numbers = {
            "ga4_users": dict(users),
            "ga4_events": dict(events),
            "trial_events": {f"{r['store']}|{r['event_type']}": int(r["n"]) for r in trials},
        }
        answer.notes.append(
            "GA4 standard mode has no user ID: its daily users are summed per step and compared with the"
            " RevenueCat trial events in aggregate only, never joined per user"
        )

    async def _q07(self, project: str, answer: Answer) -> None:
        """Q-07 (P22.05: only the recipe app has GA4, offering history and a bound repository): the evidence
        a change would be judged on, never a forecast (MIA computes none, U-01)."""
        repos = await self.query(project, "SELECT repo, role FROM core.project_repos ORDER BY repo", answer)
        offerings = await self.query(project, "SELECT count(*) AS n FROM hist.offerings", answer)
        ga4 = await self.query(
            project,
            "SELECT count(*) AS n FROM core.ga4_report_rows WHERE report_def_id = 'events_daily'",
            answer,
        )
        answer.numbers = {
            "repos": [f"{r['repo']}|{r['role']}" for r in repos],
            "offering_rows": int(offerings[0]["n"]),
            "ga4_rows": int(ga4[0]["n"]),
        }
        answer.unsupported.append(
            "whether a change will improve conversion: no forecast; the agent weighs the offering history,"
            " the GA4 funnel and the repository code (repo_log, repo_read) itself"
        )

    async def _q08(self, project: str, answer: Answer) -> None:
        """Q-08: attribution health and users that do not match."""
        installs = await self.query(project, _INSTALLS_SQL, answer)
        store: dict[str, int] = defaultdict(int)
        for r in installs:
            store[r["app_id"]] += int(r["installs"])
        claims = await self.query(
            project,
            "SELECT platform, sum(installs_reported) AS claimed, count(*) - count(installs_reported)"
            f" AS suppressed FROM {PERF} GROUP BY ALL ORDER BY ALL",
            answer,
        )
        users = await self.query(
            project,
            f"SELECT (SELECT count(*) FROM {REVENUE} WHERE user_key IS NULL) AS events_without_user,"
            f" (SELECT count(DISTINCT user_key) FROM {REVENUE}) AS paying_users,"
            f" (SELECT count(DISTINCT r.user_key) FROM {REVENUE} AS r"
            f" JOIN {CLAIMS} AS c ON c.user_key = r.user_key) AS paying_users_with_claim",
            answer,
        )
        u = users[0]
        claimed = {r["platform"]: int(r["claimed"] or 0) for r in claims}
        suppressed = {r["platform"]: int(r["suppressed"]) for r in claims if r["suppressed"]}
        answer.numbers = {
            "store_first_installs": dict(store),
            "claimed_installs": claimed,
            "suppressed_claim_rows": suppressed,
            "events_without_user": int(u["events_without_user"]),
            "paying_users": int(u["paying_users"]),
            "paying_users_with_claim": int(u["paying_users_with_claim"]),
        }
        total_store, total_claimed = sum(store.values()), sum(claimed.values())
        if total_claimed > total_store:
            answer.notes.append(
                f"networks claim {total_claimed} installs against {total_store} first-time store installs:"
                " the claims overlap (organic and each other's installs)"
            )
        for platform, n in sorted(suppressed.items()):
            answer.notes.append(f"{platform}: {n} rows report no install count (privacy threshold)")
        if u["events_without_user"]:
            answer.notes.append(
                f"{u['events_without_user']} revenue events have no user key and cannot be matched to anyone"
            )
        unmatched = int(u["paying_users"]) - int(u["paying_users_with_claim"])
        if unmatched:
            answer.notes.append(f"{unmatched} paying users have no attribution claim")


def dump(answers: dict[str, Answer]) -> str:
    """The answers as JSON (for the evaluation report); decimals stay exact strings."""

    def enc(value: Any) -> Any:
        if isinstance(value, Decimal):
            return str(value)
        raise TypeError(type(value).__name__)

    return json.dumps({q: a.__dict__ for q, a in answers.items()}, default=enc, indent=1, sort_keys=True)
