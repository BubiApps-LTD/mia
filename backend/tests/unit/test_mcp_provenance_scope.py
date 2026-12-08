# SPDX-License-Identifier: AGPL-3.0-only

"""P14.17: provenance never says 'no pull yet' for a populated relation.

``Freshness`` has a state: ``pulled`` (with the time), ``never_pulled`` or ``not_bound``. In a project
scope a table whose stream sources are pulled in the generation but none of them is bound to the project
says 'no source bound to this project', not 'no pull yet' (which reads as 'never synced'). Tables MIA
builds from its own state or catalog (``connectors/...`` sources, ``raw.published_pulls``) are as fresh
as the generation. A table nobody ever pulled still says 'no pull yet'.
"""

from datetime import UTC, datetime

from mia.mcp.provenance import NEVER_PULLED, NOT_BOUND, PULLED, build_provenance
from mia.mcp.reader import Dataset, FreshnessLookup, GenerationMeta
from mia.mcp.sandbox.compiler import Relations
from mia.mcp.status import OwnAccounts, StreamPulls

T = datetime(2026, 12, 7, 14, 2, tzinfo=UTC)
PUBLISHED = datetime(2026, 12, 7, 15, 30, tzinfo=UTC)
AD = "core.ad_campaigns"
REVENUE = "core.revenue_events"


def _dataset(name: str, *sources: str) -> Dataset:
    layer = name.split(".", 1)[0]
    return Dataset(name, layer, "d", "g", ("k",), tuple(sources), (), (), None)


def _pull(source: str, stream: str, account: str) -> StreamPulls:
    return StreamPulls(source, stream, 1, T, T, "complete", "2026-12-06", 0, account)


def _meta() -> GenerationMeta:
    datasets = {
        AD: _dataset(AD, "google_ads/campaigns", "meta_ads/campaigns"),
        REVENUE: _dataset(REVENUE, "revenuecat/transactions"),
        "core.store_reviews": _dataset("core.store_reviews", "app_store_connect/customer_reviews"),
        "meta.capabilities": _dataset("meta.capabilities", "connectors/capabilities", "state/connections"),
        "meta.ga4_report_defs": _dataset("meta.ga4_report_defs", "connectors/ga4"),
    }
    pulls = (_pull("google_ads", "campaigns", "123"), _pull("revenuecat", "transactions", "proj1"))
    return GenerationMeta(
        n=3,
        published_at=PUBLISHED,
        columns={},
        relations=Relations({}),
        datasets=datasets,
        catalog_columns={},
        pulls=pulls,
        account_pulls=pulls,
    )


def _revenuecat_only() -> OwnAccounts:
    return OwnAccounts(frozenset({("revenuecat", "proj1")}), frozenset())


def test_unbound_source_says_not_bound_in_a_project_scope() -> None:
    provenance = build_provenance([AD], FreshnessLookup(_meta(), _revenuecat_only()))
    short = provenance.short()
    assert "no source bound to this project" in short
    assert "no pull yet" not in short
    tables = provenance.structured()["tables"]
    assert isinstance(tables, list)
    assert [(t["state"], t["last_pull"]) for t in tables] == [(NOT_BOUND, None)]


def test_portfolio_and_bound_scopes_show_the_pull() -> None:
    for own in (None, OwnAccounts(frozenset({("google_ads", "123")}), frozenset())):
        provenance = build_provenance([AD], FreshnessLookup(_meta(), own))
        assert "pulled 2026-12-07T14:02Z" in provenance.short()
        assert provenance.structured()["tables"][0]["state"] == PULLED  # type: ignore[index]
    mine = build_provenance([REVENUE], FreshnessLookup(_meta(), _revenuecat_only()))
    assert "pulled 2026-12-07T14:02Z" in mine.short()


def test_a_table_nobody_pulled_still_says_no_pull_yet() -> None:
    for own in (None, _revenuecat_only()):
        provenance = build_provenance(["core.store_reviews"], FreshnessLookup(_meta(), own))
        assert "core.store_reviews (no pull yet)" in provenance.short()
        assert provenance.structured()["tables"][0]["state"] == NEVER_PULLED  # type: ignore[index]


def test_a_bound_source_that_has_not_pulled_yet_is_never_pulled_not_unbound() -> None:
    own = OwnAccounts(frozenset({("google_ads", "999")}), frozenset())  # its own account has no pull yet
    provenance = build_provenance([AD], FreshnessLookup(_meta(), own))
    assert "core.ad_campaigns (no pull yet)" in provenance.short()


def test_tables_built_from_connector_declarations_carry_the_generation_time() -> None:
    for own in (None, _revenuecat_only()):
        provenance = build_provenance(
            ["meta.capabilities", "meta.ga4_report_defs"], FreshnessLookup(_meta(), own)
        )
        short = provenance.short()
        assert "no pull yet" not in short
        assert short.count("2026-12-07T15:30Z") == 2


def test_unknown_raw_stream_of_an_unbound_source_says_not_bound() -> None:
    provenance = build_provenance(["raw.google_ads__campaigns"], FreshnessLookup(_meta(), _revenuecat_only()))
    assert "no source bound to this project" in provenance.short()
