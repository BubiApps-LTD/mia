# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.07: join recipes (blueprint §8.10, U-01, V-07).

The catalog's join recipes name keys only, never a formula: every table and column a recipe names is
documented, and the recipe joins on exact key equality (``catalog:check``). For every core question
(``docs/product/core-questions.md``) the tables it needs are connected hop by hop through recipes that equate
a column of one table with a column of the other, so an agent can walk revenue ↔ claims ↔ campaigns and the
other question paths from ``catalog_describe`` alone. No recipe uses a pattern or fuzzy match (V-07).
"""

import importlib.util
import itertools
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Final

import duckdb
import pytest

from mia.warehouse import catalog_dir, load_catalog

REPO = Path(__file__).resolve().parents[3]

# Each path is a chain of tables; every neighbouring pair needs a recipe that equates their keys.
QUESTION_PATHS: dict[str, list[list[str]]] = {
    "Q-01 tROAS by app, platform and country": [
        [
            "core.revenue_events",
            "link.attribution_claims",
            "core.ad_campaigns",
            "core.ad_perf_campaign_country_daily",
        ],
        ["link.attribution_claims", "link.acquisition_episodes", "link.user_identity", "core.mmp_installs"],
        ["link.attribution_claims", "link.user_identity", "core.revenue_events"],
        ["core.ad_perf_campaign_country_daily", "link.campaign_app", "core.apps", "core.projects"],
        ["core.revenue_events", "core.fx_rates", "core.ad_perf_campaign_country_daily"],
        ["core.ad_revenue_daily", "core.fx_rates", "core.user_ad_revenue"],
        ["core.user_ad_revenue", "link.user_identity"],
        ["core.user_ad_revenue", "core.ad_revenue_daily", "core.projects"],
        ["core.revenue_events", "core.apps"],
    ],
    "Q-02 ad sets with growing or falling ROAS": [
        ["core.ad_perf_campaign_country_daily", "hist.ad_perf_campaign_country_daily_versions"],
        ["core.ad_campaigns", "core.ad_sets", "hist.ad_entity_changes", "core.ad_change_events"],
        ["core.ad_perf_campaign_country_daily", "core.ad_change_events"],
        ["link.attribution_claims", "core.ad_sets"],
    ],
    "Q-03 ads to turn off, turn on or scale": [
        ["core.ad_sets", "core.ad_campaigns", "core.google_asset_perf_daily"],
        ["core.ad_campaigns", "core.ad_conversions_daily", "core.conversion_actions"],
        ["core.ad_conversions_daily", "hist.ad_conversions_daily_versions"],
    ],
    "Q-04 which country to advertise in": [
        [
            "core.store_installs_daily",
            "link.store_app",
            "core.apps",
            "link.campaign_app",
            "core.ad_campaigns",
        ],
        ["core.store_engagement_daily", "core.store_installs_daily"],
        ["core.store_sales", "core.store_installs_daily"],
        ["core.revenue_events", "core.apps", "core.firebase_events"],
        ["core.ga4_report_rows", "core.projects"],
    ],
    "Q-05 which keywords to target": [
        [
            "core.asa_search_term_popularity",
            "core.asa_keywords",
            "core.asa_search_terms_daily",
            "core.ad_campaigns",
        ],
        ["core.asa_impression_share", "core.apps"],
        ["core.revenue_events", "link.attribution_claims", "core.asa_keywords"],
    ],
    "Q-06 where the funnel breaks": [
        ["core.firebase_events", "link.user_identity", "core.customers"],
        ["core.revenue_events", "core.customers", "core.subscriptions"],
        ["core.paywall_events", "core.revenue_events"],
        ["core.ga4_report_rows", "meta.ga4_report_defs"],
    ],
    "Q-07 whether a price, paywall or onboarding change improves conversion": [
        ["hist.product_prices", "core.products", "core.subscriptions", "hist.offerings"],
        ["hist.paywall_config", "core.paywall_events"],
        ["hist.app_builds", "core.project_repos"],
        ["hist.app_builds", "core.firebase_events"],
        ["hist.app_builds", "link.store_app"],
    ],
    "Q-08 attribution health and unmatched users": [
        ["link.user_identity", "core.customers", "core.customer_attributes"],
        ["link.attribution_claims", "core.customers"],
        ["link.user_alias", "core.customers"],
        ["link.acquisition_episodes", "link.user_identity"],
        ["meta.capabilities", "core.projects"],
    ],
}

_REF = r"((?:core|hist|link|meta)\.[a-z_][a-z0-9_]*)\.[a-z_][a-z0-9_]*"
_EQUALITY = re.compile(rf"{_REF}\s*(?:=|IS NOT DISTINCT FROM)\s*{_REF}")
_CONTAINS = re.compile(rf"list_contains\(\s*{_REF}\s*,\s*{_REF}\s*\)")


def gate() -> ModuleType:
    spec = importlib.util.spec_from_file_location("catalog_check", REPO / "infra/scripts/catalog_check.py")
    assert spec is not None
    assert spec.loader is not None
    sys.path.insert(0, str(REPO / "infra/scripts"))
    try:
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(REPO / "infra/scripts"))
    return module


def key_edges() -> set[frozenset[str]]:
    """Pairs of tables some recipe joins by equating a column of each (placeholders do not count)."""
    edges: set[frozenset[str]] = set()
    for dataset in load_catalog(catalog_dir()).datasets.values():
        for recipe in dataset.join_recipes:
            for pattern in (_EQUALITY, _CONTAINS):
                for a, b in pattern.findall(recipe):
                    if a != b:
                        edges.add(frozenset((a, b)))
    return edges


def test_every_recipe_in_the_repository_names_documented_keys_only() -> None:
    problems = [p for p in gate().check(str(REPO)) if "join recipe" in p or "join_recipes" in p]
    assert problems == []


@pytest.mark.parametrize("question", sorted(QUESTION_PATHS))
def test_core_question_tables_are_joined_by_key_recipes(question: str) -> None:
    edges = key_edges()
    datasets = load_catalog(catalog_dir()).datasets
    missing = []
    for path in QUESTION_PATHS[question]:
        for table in path:
            assert table in datasets, f"{question}: {table} is not in the catalog"
        missing += [f"{a} ↔ {b}" for a, b in itertools.pairwise(path) if frozenset((a, b)) not in edges]
    assert missing == [], f"{question}: no key recipe for {missing}"


def test_revenue_claims_campaigns_chain_is_one_recipe() -> None:
    """The blueprint example exists: revenue ↔ claims ↔ campaigns on user and campaign keys."""
    recipes = load_catalog(catalog_dir())["core.revenue_events"].join_recipes
    chain = [
        r for r in recipes if "link.attribution_claims.user_key" in r and "core.ad_campaigns.campaign_id" in r
    ]
    assert chain, recipes


DOCUMENTED = {
    "core.revenue_events": {"user_key", "account_id", "price", "currency"},
    "link.attribution_claims": {"user_key", "account_id", "campaign_id", "platform"},
    "core.ad_campaigns": {"platform", "campaign_id", "name"},
    "hist.offerings": {"valid_from", "valid_to", "product_id"},
}


@pytest.mark.parametrize(
    ("recipe", "needle"),
    [
        ("core.revenue_events.user_key = link.attribution_claims.user_key", None),
        ("core.revenue_events.user_key = link.attribution_claims.user_key AND x.platform = 'a-b/c'", None),
        (
            "hist.offerings.valid_from <= <the day's start> AND hist.offerings.valid_to > <instant>",
            "own table",
        ),
        ("core.revenue_events.price / core.ad_campaigns.campaign_id", "arithmetic"),
        ("core.revenue_events.user_key = link.attribution_claims.user_key + 1", "arithmetic"),
        ("sum(core.revenue_events.price) = core.ad_campaigns.campaign_id", "calls `sum`"),
        ("core.revenue_events.user_key = link.attribution_claims.userkey", "not a documented column"),
        ("core.revenue_events.user_key = link.attribution_xx.user_key", "undocumented table"),
        ("core.ad_campaigns.name = link.attribution_claims.campaign_id", "own table"),
        ("core.revenue_events.user_key LIKE link.attribution_claims.user_key", "fuzzy"),
        ("levenshtein(core.revenue_events.user_key, link.attribution_claims.user_key) < 2", "fuzzy"),
        ("core.revenue_events.user_key ~ link.attribution_claims.user_key", "fuzzy"),
        ("core.revenue_events.user_key is the same person as link.attribution_claims.user_key", "with `=`"),
    ],
)
def test_recipe_rules(recipe: str, needle: str | None) -> None:
    problems = gate().recipe_problems("core.revenue_events", recipe, DOCUMENTED)
    if needle is None:
        assert problems == []
    else:
        assert any(needle in p for p in problems), problems


def test_v07_no_recipe_matches_probabilistically() -> None:
    """V-07: identity and attribution recipes join only on source-reported keys by exact equality."""
    fuzzy = re.compile(
        r"\b(like|ilike|similar|glob|regexp\w*|levenshtein|jaro\w*|soundex|lower|upper|trim)\b|~", re.I
    )
    for dataset in load_catalog(catalog_dir()).datasets.values():
        for recipe in dataset.join_recipes:
            assert not fuzzy.search(re.sub(r"<[^<>=]*>", "", recipe)), (dataset.name, recipe)


_NAMED = re.compile(r"\b((?:raw|core|hist|link|meta)\.[a-z_][a-z0-9_]*)")


def test_every_recipe_compiles_in_project_scope(tmp_path: Path) -> None:
    """P14.07: every relation a join recipe or pitfall names can be read in project scope, or the text says
    it is portfolio scope only, so the catalog never sends an agent to a relation the sandbox refuses."""
    from mia.mcp.sandbox import SandboxRejected
    from mia.mcp.sandbox.compiler import Filter, Relations, Scope, compile_query
    from mia.warehouse import load_models, rebuild_warehouse
    from mia.warehouse.graph import models_dir

    catalog = load_catalog(catalog_dir())
    (tmp_path / "lake").mkdir()
    target = tmp_path / "mia.duckdb"
    rebuild_warehouse(tmp_path / "lake", target, load_models(models_dir()), catalog)
    with duckdb.connect(str(target), read_only=True) as conn:
        raw_views = dict(
            conn.execute(
                "SELECT schema_name || '.' || table_name, list(column_name ORDER BY column_index) "
                "FROM duckdb_columns() WHERE schema_name = 'raw' GROUP BY ALL"
            ).fetchall()
        )
    # the built raw views win: a raw catalog file may omit columns (P14.19, the glossary fills them at build)
    tables = {**{n: [c.name for c in d.columns] for n, d in catalog.datasets.items()}, **raw_views}
    relations = Relations.from_columns(tables)
    problems = []
    for dataset in catalog.datasets.values():
        for text in (*dataset.join_recipes, *dataset.pitfalls):
            for name in sorted(set(_NAMED.findall(text))):
                if name.endswith("_"):
                    continue  # a name pattern (raw.appsflyer__agg_*), not one relation
                rule = relations.get(name)
                if rule is None:
                    problems.append(f"{dataset.name}: {name} is not a relation of the generation")
                    continue
                if rule.filter is Filter.PORTFOLIO_ONLY and "portfolio scope" not in text:
                    problems.append(f"{dataset.name}: {name} is portfolio-only but the text does not say so")
                    continue
                if rule.filter is not Filter.PORTFOLIO_ONLY:
                    compile_query(f"SELECT * FROM {name}", Scope("p1"), relations)  # noqa: S608
        for recipe in dataset.join_recipes:
            # P14.21: the column check never refuses a recipe an agent copies into its JOIN condition
            if "<" in recipe:
                continue  # a placeholder (<fact>, <the day's start in UTC>), not SQL
            condition = _PROSE.sub("", recipe)
            names = sorted(set(_NAMED.findall(condition)))
            rules = [relations.get(n) for n in names]
            if any(r is None or r.filter is Filter.PORTFOLIO_ONLY for r in rules):
                continue
            sql = f"SELECT 1 FROM {', '.join(names)} WHERE {condition}"  # noqa: S608
            try:
                compile_query(sql, Scope("p1"), relations)
            except SandboxRejected as exc:
                problems.append(f"{dataset.name}: {recipe}: {exc}")
    assert problems == []


_PROSE: Final = re.compile(r"\s+\((?![^()]*[=<>])[^()]*\)")
"""A parenthetical note of a recipe ("(iOS, selector_type store_app)"): after a space and without a
comparison, unlike a call's arguments or a grouped condition."""
