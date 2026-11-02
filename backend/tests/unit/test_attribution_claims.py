# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.04: ``link.acquisition_episodes`` and ``link.attribution_claims``.

RevenueCat attributes (one customer with the AdServices Apple Ads ids, one with generic attribution
attributes), AppsFlyer raw installs and organic installs, Adjust upload lines and a GA4 BigQuery export go
into the lake the way their connectors write them. Every install, reinstall, re-attribution and first open a
source reports is one episode; every source's claim stays, several per user and per person, attached to the
episode it attributes. MIA picks no winner, builds no ``meta_install_referrer`` claim (owner decision KR3)
and matches nothing that the source does not report itself (V-07).
"""

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from mia.connectors.adjust.activities import ACTIVITY_SCHEMA
from mia.connectors.appsflyer.reports import RAW_SCHEMA as AF_RAW
from mia.connectors.bigquery_bridge.events import EVENTS_SCHEMA as BQ_EVENTS
from mia.connectors.revenuecat.connector import SCHEMAS as RC
from mia.datadir import WAREHOUSE_FILE
from mia.lake import LakeWriter, PullMeta
from mia.state.projects import ProjectStore
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse

PROJECT = "prj-weather"
RC_PROJECT, AF_APP, ADJ_APP, DATASET = "proj1a2b3c", "id1500000001", "adj-token-1", "analytics_123456"
DAY = date(2026, 1, 5)
T0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
REPO = Path(__file__).resolve().parents[3]


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 8, 6, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


def _pull(
    writer: LakeWriter,
    source: str,
    stream: str,
    account: str,
    schema: pa.Schema,
    rows: Sequence[Mapping[str, Any]],
    *,
    window: bool = False,
) -> None:
    meta = PullMeta(
        source=source, stream=stream, account_id=account, api_version="v1",
        window_start=DAY if window else None, window_end=DAY if window else None,
    )  # fmt: skip
    filled = [{f.name: r.get(f.name) for f in schema} for r in rows]
    writer.write_pull(meta, schema, [pa.RecordBatch.from_pylist(filled, schema=schema)])


def _af(appsflyer_id: str, minutes: int, **fields: Any) -> dict[str, Any]:
    at = T0 + timedelta(minutes=minutes)
    return {
        "source_date": DAY, "source_tz": "UTC", "app_id": AF_APP, "report": "installs_report",
        "install_time": at, "event_time": at, "attributed_touch_time": at - timedelta(minutes=5),
        "attributed_touch_type": "click", "conversion_type": "install", "platform": "ios",
        "appsflyer_id": appsflyer_id, "is_primary_attribution": "true", "is_retargeting": "false",
        **fields,
    }  # fmt: skip


def _adjust(line: int, kind: str, network: str, adid: str, minutes: int, **fields: Any) -> dict[str, Any]:
    at = T0 + timedelta(minutes=minutes)
    return {
        "source_date": DAY, "source_tz": "UTC", "app_token": ADJ_APP, "source_file": "f1.csv.gz",
        "line_number": line, "activity_kind": kind, "created_at": at, "installed_at": at, "click_time": at,
        "network_name": network, "campaign_name": "Winter", "adid": adid, "os_name": "ios",
        **fields,
    }  # fmt: skip


def _ga4(name: str, pseudo_id: str, minutes: int, source: str | None, **fields: Any) -> dict[str, Any]:
    stamp = int((T0 + timedelta(minutes=minutes)).timestamp() * 1_000_000)
    return {
        "source_date": DAY, "source_tz": "UTC", "event_date": "20260105", "event_timestamp": stamp,
        "event_name": name, "user_pseudo_id": pseudo_id, "platform": "IOS", "stream_id": "s1",
        "app_info": {"id": "com.example.weather"},
        "traffic_source": {"name": "Spring", "medium": "cpc", "source": source} if source else None,
        **fields,
    }  # fmt: skip


def write_lake(lake: Path) -> None:
    writer = LakeWriter(lake, clock=Clock())
    _pull(writer, "revenuecat", "customer_attributes", RC_PROJECT, RC["customer_attributes"], [
        # the AdServices answer handed to RevenueCat
        {"customer_id": "user-1", "name": "$mediaSource", "value": "Apple Search Ads", "updated_at": T0},
        {"customer_id": "user-1", "name": "$appleAdsCampaignId", "value": "542370539", "updated_at": T0},
        {"customer_id": "user-1", "name": "$appleAdsKeywordId", "value": "87675432", "updated_at": T0},
        {"customer_id": "user-1", "name": "$claimType", "value": "Click", "updated_at": T0},
        {"customer_id": "user-1", "name": "$conversionType", "value": "Download", "updated_at": T0},
        {"customer_id": "user-1", "name": "$appsflyerId", "value": "af-1", "updated_at": T0},
        # an app-written attribution attribute without platform ids
        {"customer_id": "user-2", "name": "$mediaSource", "value": "Facebook Ads", "updated_at": T0},
        {"customer_id": "user-2", "name": "$campaign", "value": "tr_install_q4", "updated_at": T0},
        # a Meta Install Referrer value written under an app-chosen name is no claim (KR3)
        {"customer_id": "user-3", "name": "meta_install_referrer", "value": "utm_source=fb",
         "updated_at": T0},
    ])  # fmt: skip
    _pull(writer, "appsflyer", "installs", AF_APP, AF_RAW, [
        _af("af-1", 0, media_source="googleadwords_int", campaign="Spring", campaign_id="2001",
            adset_id="3001", ad_id="4001", channel="Search", reengagement_window="30d"),
        # the same device re-installs later from Apple Ads: a second episode with its own claim
        _af("af-1", 600, media_source="Apple Search Ads", campaign_id="542370539",
            conversion_type="reinstall", keywords="weather app"),
        # Meta-attributed: platform from the media source, campaign fields hidden (M-12)
        _af("af-2", 30, media_source="Facebook Ads", campaign="Hidden", campaign_id="9001"),
        # an unknown partner keeps its text, no platform is guessed
        _af("af-3", 40, media_source="some_network_int", campaign_id="777"),
    ], window=True)  # fmt: skip
    _pull(writer, "appsflyer", "organic_installs", AF_APP, AF_RAW, [
        _af("af-4", 50, report="organic_installs_report", media_source="organic",
            attributed_touch_type=None, attributed_touch_time=None),
    ], window=True)  # fmt: skip
    _pull(writer, "adjust", "raw_activities", ADJ_APP, ACTIVITY_SCHEMA, [
        _adjust(1, "install", "Apple Search Ads", "adid-1", 0),
        _adjust(2, "reattribution", "Instagram Installs", "adid-1", 900),
        _adjust(3, "install", "Organic", "adid-2", 5, click_time=None),
    ])  # fmt: skip
    _pull(writer, "bigquery_bridge", "events", DATASET, BQ_EVENTS, [
        _ga4("first_open", "fai-1", 1, "google"),
        _ga4("session_start", "fai-1", 2, "google"),
        # first_open lies before the export: the earliest exported event carries the first-user source
        _ga4("session_start", "fai-2", 3, "(direct)"),
        _ga4("session_start", "fai-2", 4, "(direct)"),
        # no traffic source: no claim, but still the user's episode
        _ga4("first_open", "fai-3", 5, None),
    ], window=True)  # fmt: skip


def registry(store: ProjectStore) -> None:
    store.create_project("MagicWeather", project_id=PROJECT)
    store.add_app(PROJECT, platform="ios", name="MagicWeather", bundle_id="com.example.weather",
                  apple_adam_id="1500000001", app_id="app-weather-ios")  # fmt: skip
    store.add_connection(
        "conn-rc", source="revenuecat", level="project", display_name="RC", owner_project_id=PROJECT
    )
    store.bind(PROJECT, "conn-rc", "rc_project", RC_PROJECT)
    store.add_connection("conn-af", source="appsflyer", level="account", display_name="AF")
    store.bind(PROJECT, "conn-af", "mmp_app", AF_APP)
    store.add_connection("conn-adj", source="adjust", level="account", display_name="Adjust")
    store.bind(PROJECT, "conn-adj", "mmp_app", ADJ_APP)
    store.add_connection("conn-bq", source="bigquery_bridge", level="account", display_name="BQ")
    store.bind(PROJECT, "conn-bq", "bq_dataset", DATASET)


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from mia.state import open_state

    tmp_path = tmp_path_factory.mktemp("claims")
    write_lake(tmp_path / "lake")
    store = ProjectStore(open_state(tmp_path / "state.sqlite"))
    registry(store)
    target = tmp_path / WAREHOUSE_FILE
    rebuild_warehouse(
        tmp_path / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), store.snapshot()
    )
    return target


def _rows(target: Path, sql: str) -> list[tuple[Any, ...]]:
    with duckdb.connect(str(target), read_only=True) as conn:
        conn.execute("SET TimeZone = 'UTC'")
        return conn.execute(sql).fetchall()


def m(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def test_every_reported_acquisition_event_is_one_episode(warehouse: Path) -> None:
    rows = _rows(
        warehouse,
        "SELECT episode_source, account_id, user_id_type, user_key, conversion_type, install_at, touch_at,"
        " is_primary_attribution, reengagement_window, app_id, project_id FROM link.acquisition_episodes"
        " ORDER BY ALL",
    )
    assert rows == [
        ("adjust", ADJ_APP, "adjust_adid", "adid-1", "install", m(0), m(0), None, None, None, PROJECT),
        ("adjust", ADJ_APP, "adjust_adid", "adid-1", "reattribution", m(900), m(900), None, None, None,
         PROJECT),
        ("adjust", ADJ_APP, "adjust_adid", "adid-2", "install", m(5), None, None, None, None, PROJECT),
        ("appsflyer", AF_APP, "appsflyer_id", "af-1", "install", m(0), m(-5), True, "30d", "app-weather-ios",
         PROJECT),
        ("appsflyer", AF_APP, "appsflyer_id", "af-1", "reinstall", m(600), m(595), True, None,
         "app-weather-ios", PROJECT),
        ("appsflyer", AF_APP, "appsflyer_id", "af-2", "install", m(30), m(25), True, None, "app-weather-ios",
         PROJECT),
        ("appsflyer", AF_APP, "appsflyer_id", "af-3", "install", m(40), m(35), True, None, "app-weather-ios",
         PROJECT),
        ("appsflyer", AF_APP, "appsflyer_id", "af-4", "install", m(50), None, True, None, "app-weather-ios",
         PROJECT),
        ("ga4", DATASET, "firebase_app_instance_id", "fai-1", "first_open", m(1), None, None, None,
         "app-weather-ios", PROJECT),
        ("ga4", DATASET, "firebase_app_instance_id", "fai-3", "first_open", m(5), None, None, None,
         "app-weather-ios", PROJECT),
    ]  # fmt: skip
    ids = _rows(warehouse, "SELECT episode_id FROM link.acquisition_episodes")
    assert len({i for (i,) in ids}) == len(ids) == 10


def test_claims_of_every_source_side_by_side(warehouse: Path) -> None:
    rows = _rows(
        warehouse,
        "SELECT c.claim_source, c.provider, c.user_id_type, c.user_key, e.conversion_type, c.platform,"
        " c.campaign_id, c.keyword_id, c.media_source, c.medium, c.campaign, c.claim_type, c.conversion_type,"
        " c.project_id FROM link.attribution_claims AS c"
        " LEFT JOIN link.acquisition_episodes AS e ON e.episode_id = c.episode_id ORDER BY ALL",
    )
    assert rows == [
        ("adjust", "adjust", "adjust_adid", "adid-1", "install", "apple_ads", None, None, "Apple Search Ads",
         None, "Winter", "click", "install", PROJECT),
        # Meta network: no campaign (M-12)
        ("adjust", "adjust", "adjust_adid", "adid-1", "reattribution", "meta_ads", None, None,
         "Instagram Installs", None, None, "click", "reattribution", PROJECT),
        ("appsflyer", "appsflyer", "appsflyer_id", "af-1", "install", "google_ads", "2001", None,
         "googleadwords_int", "Search", "Spring", "click", "install", PROJECT),
        ("appsflyer", "appsflyer", "appsflyer_id", "af-1", "reinstall", "apple_ads", "542370539", None,
         "Apple Search Ads", None, None, "click", "reinstall", PROJECT),
        ("appsflyer", "appsflyer", "appsflyer_id", "af-2", "install", "meta_ads", None, None, "Facebook Ads",
         None, None, "click", "install", PROJECT),
        ("appsflyer", "appsflyer", "appsflyer_id", "af-3", "install", None, "777", None, "some_network_int",
         None, None, "click", "install", PROJECT),
        ("asa_adservices", "revenuecat", "revenuecat_app_user_id", "user-1", None, "apple_ads", "542370539",
         "87675432", "Apple Search Ads", None, None, "Click", "Download", PROJECT),
        ("ga4_first_user", "ga4", "firebase_app_instance_id", "fai-1", "first_open", None, None, None,
         "google", "cpc", "Spring", None, None, PROJECT),
        ("ga4_first_user", "ga4", "firebase_app_instance_id", "fai-2", None, None, None, None, "(direct)",
         "cpc", "Spring", None, None, PROJECT),
        ("revenuecat_attr", "revenuecat", "revenuecat_app_user_id", "user-2", None, None, None, None,
         "Facebook Ads", None, "tr_install_q4", None, None, PROJECT),
    ]  # fmt: skip


def test_many_claims_per_user_and_no_arbitration(warehouse: Path) -> None:
    # af-1 has two episodes, each with its own claim; the same person (RevenueCat user-1 reports af-1) also
    # holds the AdServices claim. All stay: MIA picks no winner and keeps no "winning" flag.
    per_user = dict(
        _rows(
            warehouse,
            "SELECT user_key, count(*) FROM link.attribution_claims GROUP BY user_key HAVING count(*) > 1",
        )
    )
    assert per_user == {"af-1": 2, "adid-1": 2}
    person = _rows(
        warehouse,
        "SELECT c.claim_source, c.platform FROM link.user_identity AS i"
        " JOIN link.attribution_claims AS c"
        " ON c.user_key = i.personal_value_b AND c.user_id_type = i.id_type_b"
        " WHERE i.value_a = 'user-1'"
        " UNION ALL SELECT claim_source, platform FROM link.attribution_claims WHERE user_key = 'user-1'"
        " ORDER BY ALL",
    )
    assert person == [
        ("appsflyer", "apple_ads"),
        ("appsflyer", "google_ads"),
        ("asa_adservices", "apple_ads"),
    ]
    columns = {c for (c,) in _rows(warehouse, "SELECT column_name FROM meta.columns WHERE dataset ="
                                              " 'link.attribution_claims'")}  # fmt: skip
    assert not columns & {"winning", "is_winner", "rank", "weight", "share", "credit", "score"}
    # every claim's episode exists; claims carry only the episode they attribute
    orphans = _rows(
        warehouse,
        "SELECT count(*) FROM link.attribution_claims AS c ANTI JOIN link.acquisition_episodes AS e"
        " ON e.episode_id = c.episode_id WHERE c.episode_id IS NOT NULL",
    )
    assert orphans == [(0,)]


def test_no_meta_install_referrer_tenjin_or_organic_claim(warehouse: Path) -> None:
    sources = {s for (s,) in _rows(warehouse, "SELECT DISTINCT claim_source FROM link.attribution_claims")}
    assert sources == {"revenuecat_attr", "asa_adservices", "appsflyer", "adjust", "ga4_first_user"}
    keys = {k for (k,) in _rows(warehouse, "SELECT user_key FROM link.attribution_claims")}
    assert keys.isdisjoint({"user-3", "af-4", "adid-2", "fai-3"})
    # the hidden Meta campaign never reaches the claim
    values = {v for row in _rows(warehouse, "SELECT * FROM link.attribution_claims") for v in row}
    assert values.isdisjoint({"Hidden", "9001"})


_FUZZY = re.compile(
    r"\b(levenshtein|damerau_levenshtein|editdist3|jaro_similarity|jaro_winkler_similarity|jaccard|hamming"
    r"|mismatches|soundex|metaphone|similarity|ilike|like|glob|similar\s+to|regexp_matches|contains"
    r"|starts_with|ends_with|prefix|suffix|lower|upper|lcase|ucase|strip_accents|nfc_normalize)\b|~~",
    re.IGNORECASE,
)
_HEURISTIC_INPUTS = re.compile(r"\b(ip|user_agent|device_type|device_model|os_version|country|language)\b")


@pytest.mark.parametrize("model", ["acquisition_episodes", "attribution_claims"])
def test_claim_sql_uses_no_fuzzy_or_heuristic_matching(model: str) -> None:
    """V-07: episodes and claims use only exact, source-reported keys."""
    sql = (REPO / "warehouse" / "sql" / "link" / f"{model}.sql").read_text()
    code = "\n".join(line.split("--", 1)[0] for line in sql.splitlines())
    assert _FUZZY.findall(code) == []
    assert _HEURISTIC_INPUTS.findall(code) == []
