# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.03: ``link.user_alias`` and ``link.user_identity`` (V-07).

RevenueCat webhooks, export rows, the REST scan, an AppsFlyer raw installs report, the AppLovin MAX
user-level report and an Adapty export go into the lake the way their connectors write them. The link
tables hold exactly the pairs one source reports on one record. Ids that only look alike (another case, one
character more), share a device, IP, country or time, or meet through a third id are never linked: there is
no probabilistic matching, and the SQL of the link layer uses no similarity or pattern-matching function.
"""

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from mia.connectors.adapty.export import EVENTS_SCHEMA as ADAPTY_EVENTS
from mia.connectors.applovin_max.reports import USER_SCHEMA
from mia.connectors.appsflyer.reports import RAW_SCHEMA as AF_RAW
from mia.connectors.revenuecat.connector import SCHEMAS as RC
from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
from mia.connectors.revenuecat.webhook import WEBHOOK_SCHEMA, parse_event
from mia.datadir import WAREHOUSE_FILE
from mia.lake import LakeWriter, PullMeta
from mia.state.projects import ProjectStore
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import rebuild_warehouse

PROJECT = "prj-weather"
RC_PROJECT, AF_APP, MAX_ACC, ADAPTY_APP = "proj1a2b3c", "id1500000001", "max", "adapty-app-1"
DAY = date(2026, 1, 5)
T0 = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
ZERO_IDFA = "00000000-0000-0000-0000-000000000000"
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


def _event(event_id: str, event_type: str, minutes: int, **fields: Any) -> dict[str, Any]:
    stamp = int((T0 + timedelta(minutes=minutes)).timestamp() * 1000)
    body = {"id": event_id, "type": event_type, "event_timestamp_ms": stamp}
    return parse_event(json.dumps({"api_version": "1.0", "event": {**body, **fields}}).encode())


def write_lake(lake: Path) -> None:
    writer = LakeWriter(lake, clock=Clock())
    _pull(writer, "revenuecat", "webhook_events", RC_PROJECT, WEBHOOK_SCHEMA, [
        _event("ev-1", "INITIAL_PURCHASE", 0, app_user_id="$RCAnonymousID:a1", original_app_user_id="user-1",
               aliases=["$RCAnonymousID:a1", "user-1", "$RCAnonymousID:a2"]),
        _event("ev-2", "RENEWAL", 60, app_user_id="user-1", original_app_user_id="user-1",
               aliases=["$RCAnonymousID:a1", "user-1"]),
        _event("ev-3", "TRANSFER", 90, transferred_from=["old-1"], transferred_to=["user-1"]),
        # a dashboard test event links nothing
        _event("ev-4", "TEST", 120, app_user_id="test-x", original_app_user_id="test-y", aliases=["test-z"]),
    ])  # fmt: skip
    tx = {"source_date": DAY, "source_tz": "UTC", "start_time": T0, "updated_at": T0, "export_file": "f1"}
    _pull(writer, "revenuecat", "transactions", RC_PROJECT, TRANSACTIONS_SCHEMA, [
        {**tx, "store_transaction_id": "tx-1", "rc_original_app_user_id": "user-2",
         "rc_last_seen_app_user_id_alias": "user-2b"},
        {**tx, "store_transaction_id": "tx-2", "rc_original_app_user_id": "user-3",
         "rc_last_seen_app_user_id_alias": "user-3"},
    ])  # fmt: skip
    _pull(writer, "revenuecat", "customers", RC_PROJECT, RC["customers"], [
        {"customer_id": "user-1"}, {"customer_id": "user-4"},
    ])  # fmt: skip
    _pull(writer, "revenuecat", "subscriptions", RC_PROJECT, RC["subscriptions"], [
        {"subscription_id": "sub-1", "customer_id": "user-1", "original_customer_id": "old-9",
         "starts_at": T0},
        {"subscription_id": "sub-2", "customer_id": "user-4", "original_customer_id": "user-4",
         "starts_at": T0},
    ])  # fmt: skip
    _pull(writer, "revenuecat", "customer_attributes", RC_PROJECT, RC["customer_attributes"], [
        {"customer_id": "user-1", "name": "$idfv", "value": "IDFV-1", "updated_at": T0},
        {"customer_id": "user-1", "name": "$appsflyerId", "value": "af-1", "updated_at": T0},
        # contact details and attribution are no identity links
        {"customer_id": "user-1", "name": "$email", "value": "someone@example.com", "updated_at": T0},
        {"customer_id": "user-1", "name": "$mediaSource", "value": "googleadwords_int", "updated_at": T0},
        # user-4 shares user-1's country, device and time, but no id: never linked to user-1
        {"customer_id": "user-4", "name": "$idfv", "value": "idfv-1", "updated_at": T0},
    ])  # fmt: skip
    install = {"source_date": DAY, "source_tz": "UTC", "app_id": AF_APP, "report": "installs_report",
               "install_time": T0, "event_time": T0, "ip": "203.0.113.7", "country_code": "US",
               "device_type": "iPhone15,2", "platform": "ios",
               "media_source": "googleadwords_int"}  # fmt: skip
    _pull(writer, "appsflyer", "installs", AF_APP, AF_RAW, [
        {**install, "appsflyer_id": "af-1", "customer_user_id": "user-1", "idfv": "IDFV-1",
         "idfa": ZERO_IDFA},
        # same IP, device, country and install time as af-1, its IDFV one character longer
        {**install, "appsflyer_id": "af-2", "idfv": "IDFV-1x", "idfa": ZERO_IDFA},
    ], window=True)  # fmt: skip
    _pull(writer, "applovin_max", "user_revenue_daily", MAX_ACC, USER_SCHEMA, [
        {"source_date": DAY, "source_tz": "UTC", "package_name": "com.example.weather", "platform": "ios",
         "ad_unit_id": "unit-1", "user_id": "user-1", "idfv": "IDFV-1", "idfa": "IDFA-7", "currency": "USD"},
        {"source_date": DAY, "source_tz": "UTC", "package_name": "com.example.weather", "platform": "ios",
         "ad_unit_id": "unit-1", "idfv": "IDFV-9", "currency": "USD"},
    ], window=True)  # fmt: skip
    _pull(writer, "adapty", "events", ADAPTY_APP, ADAPTY_EVENTS, [
        {"source_date": DAY, "source_tz": "UTC", "event_key": "pe-1", "event_key_basis": "profile_event_id",
         "event_type": "subscription_started", "event_datetime": T0, "profile_id": "prof-1",
         "customer_user_id": "User-1", "idfv": "IDFV-1", "export_file": "e1"},
    ])  # fmt: skip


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


@pytest.fixture
def warehouse(tmp_path: Path) -> Path:
    from mia.state import open_state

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
        return conn.execute(sql).fetchall()


def test_user_alias_lists_the_aliases_and_transfers_revenuecat_reports(warehouse: Path) -> None:
    rows = _rows(
        warehouse,
        "SELECT user_key, alias_key, relation, merged_into, evidence_source, evidence_ref, first_seen_at,"
        " last_seen_at, project_id FROM link.user_alias ORDER BY ALL",
    )
    hour, half = T0 + timedelta(hours=1), T0 + timedelta(minutes=90)
    assert rows == [
        ("user-1", "$RCAnonymousID:a1", "alias", "user-1", "revenuecat_webhook", "ev-1", T0, hour, PROJECT),
        ("user-1", "$RCAnonymousID:a2", "alias", "user-1", "revenuecat_webhook", "ev-1", T0, T0, PROJECT),
        ("user-1", "old-1", "transfer", None, "revenuecat_webhook", "ev-3", half, half, PROJECT),
        (
            "user-1",
            "old-9",
            "original_purchaser",
            None,
            "revenuecat_rest_subscription",
            "sub-1",
            T0,
            T0,
            PROJECT,
        ),
        ("user-2", "user-2b", "alias", "user-2", "revenuecat_export", "tx-1", T0, T0, PROJECT),
    ]


def test_user_identity_holds_only_the_pairs_a_source_reports_on_one_record(warehouse: Path) -> None:
    rows = _rows(
        warehouse,
        "SELECT namespace, account_id, id_type_a, coalesce(value_a, ad_value_a), id_type_b,"
        " coalesce(value_b, personal_value_b, ad_value_b) FROM link.user_identity ORDER BY ALL",
    )
    assert rows == [
        ("adapty", ADAPTY_APP, "adapty_profile_id", "prof-1", "adapty_customer_user_id", "User-1"),
        ("adapty", ADAPTY_APP, "adapty_profile_id", "prof-1", "idfv", "IDFV-1"),
        ("applovin_max", MAX_ACC, "max_user_id", "user-1", "idfa", "IDFA-7"),
        ("applovin_max", MAX_ACC, "max_user_id", "user-1", "idfv", "IDFV-1"),
        ("appsflyer", AF_APP, "appsflyer_id", "af-1", "appsflyer_customer_user_id", "user-1"),
        ("appsflyer", AF_APP, "appsflyer_id", "af-1", "idfv", "IDFV-1"),
        ("appsflyer", AF_APP, "appsflyer_id", "af-2", "idfv", "IDFV-1x"),
        ("revenuecat", RC_PROJECT, "revenuecat_app_user_id", "user-1", "appsflyer_id", "af-1"),
        ("revenuecat", RC_PROJECT, "revenuecat_app_user_id", "user-1", "idfv", "IDFV-1"),
        ("revenuecat", RC_PROJECT, "revenuecat_app_user_id", "user-4", "idfv", "idfv-1"),
    ]


def test_user_identity_columns_split_device_ids_and_carry_project_app_and_times(warehouse: Path) -> None:
    rows = _rows(
        warehouse,
        "SELECT namespace, value_a, ad_value_a, value_b, ad_value_b, app_ref, app_id, project_id,"
        " first_observed_at, first_source_date, set_at FROM link.user_identity"
        " WHERE id_type_b = 'idfv' AND namespace IN ('appsflyer', 'revenuecat')"
        " AND value_a IN ('af-1', 'user-1') ORDER BY ALL",
    )
    assert rows == [
        ("appsflyer", "af-1", None, None, "IDFV-1", AF_APP, "app-weather-ios", PROJECT, T0, DAY, None),
        ("revenuecat", "user-1", None, None, "IDFV-1", None, None, PROJECT, T0, DAY, T0),
    ]


def test_no_probabilistic_matching(warehouse: Path) -> None:
    """V-07: look-alike ids, a shared IP, device, country or time, or a chain via a third id never link."""
    values = {
        v
        for row in _rows(
            warehouse,
            "SELECT value_a, ad_value_a, value_b, personal_value_b, ad_value_b FROM link.user_identity",
        )
        for v in row
        if v is not None
    }
    assert ZERO_IDFA not in values  # the all-zero IDFA of a device without consent links nothing
    assert "someone@example.com" not in values
    assert "googleadwords_int" not in values
    pairs = {
        frozenset((a, b))
        for a, b in _rows(
            warehouse,
            "SELECT coalesce(value_a, ad_value_a), coalesce(value_b, personal_value_b, ad_value_b)"
            " FROM link.user_identity",
        )
    }
    # look-alikes: other case, one character more
    assert frozenset(("prof-1", "user-1")) not in pairs
    assert frozenset(("af-2", "IDFV-1")) not in pairs
    assert frozenset(("af-1", "af-2")) not in pairs
    assert frozenset(("user-4", "IDFV-1")) not in pairs
    assert frozenset(("user-1", "user-4")) not in pairs
    # chains: user-1 -> af-1 -> IDFV-1 (AppsFlyer) and IDFV-1 -> prof-1 (Adapty) never make user-1 <-> prof-1
    assert frozenset(("af-1", "prof-1")) not in pairs
    assert frozenset(("user-1", "IDFA-7")) in pairs
    assert frozenset(("IDFA-7", "IDFV-1")) not in pairs  # MAX reports them together, but side A is user_id
    namespaces = _rows(warehouse, "SELECT DISTINCT namespace, account_id FROM link.user_identity")
    assert len({n for n, _ in namespaces}) == len(namespaces)  # one account per source: nothing crosses
    aliases = _rows(warehouse, "SELECT user_key, alias_key FROM link.user_alias")
    assert {k for row in aliases for k in row}.isdisjoint({"test-x", "test-y", "test-z", "user-3", "user-4"})


_FUZZY = re.compile(
    r"\b(levenshtein|damerau_levenshtein|editdist3|jaro_similarity|jaro_winkler_similarity|jaccard|hamming"
    r"|mismatches|soundex|metaphone|similarity|ilike|like|glob|similar\s+to|regexp_matches|contains"
    r"|starts_with|ends_with|prefix|suffix|lower|upper|lcase|ucase|strip_accents|nfc_normalize)\b|~~",
    re.IGNORECASE,
)
_HEURISTIC_INPUTS = re.compile(r"\b(ip|user_agent|device_type|device_model|os_version|country|language)\b")


@pytest.mark.parametrize("model", ["user_alias", "user_identity"])
def test_identity_sql_uses_no_fuzzy_or_heuristic_matching(model: str) -> None:
    sql = (REPO / "warehouse" / "sql" / "link" / f"{model}.sql").read_text()
    code = "\n".join(line.split("--", 1)[0] for line in sql.splitlines())
    assert _FUZZY.findall(code) == []
    assert _HEURISTIC_INPUTS.findall(code) == []


def test_ids_hashed_in_core_stay_hashed_in_the_link_table(warehouse: Path) -> None:
    """S-10: an id MIA hashes for agents in core keeps a hashed column in link.user_identity.

    RevenueCat id attributes come from ``core.customer_attributes.personal_value`` (``direct``, hashed). A
    link column holding one of those values must be hashed as well, or the link table would serve in plain
    text what core hides, and the plain column would no longer join the consistent hash of core.
    """
    exposure = dict(
        _rows(
            warehouse,
            "SELECT dataset || '.' || column_name, mcp_exposure FROM meta.columns"
            " WHERE dataset IN ('core.customer_attributes', 'link.user_identity')",
        )
    )
    assert exposure["core.customer_attributes.personal_value"] == "hash"
    personal = {v for (v,) in _rows(warehouse, "SELECT personal_value FROM core.customer_attributes")} - {
        None
    }
    assert {"af-1", "IDFV-1"} <= personal
    columns = ("value_a", "personal_value_b", "ad_value_a", "value_b", "ad_value_b")
    rows = _rows(
        warehouse,
        "SELECT value_a, personal_value_b, ad_value_a, value_b, ad_value_b FROM link.user_identity"
        " WHERE namespace = 'revenuecat'",
    )
    for row in rows:
        for column, value in zip(columns, row, strict=True):
            if value in personal:
                assert exposure[f"link.user_identity.{column}"] == "hash", (column, value)
    assert ("af-1",) in _rows(
        warehouse,
        "SELECT personal_value_b FROM link.user_identity WHERE id_type_b = 'appsflyer_id'"
        " AND namespace = 'revenuecat'",
    )
