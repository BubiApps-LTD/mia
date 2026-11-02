# SPDX-License-Identifier: AGPL-3.0-only

"""Apple attribution tables (P6.08, ADR-0030 SP-17).

- AppsFlyer ``skan_daily``: the SKAN aggregated performance report (``/api/skadnetworks/v3``) of iOS apps
  only, with every parameter named (install days, unified view, no modeled values), at most 31 days per
  request; columns read by name, one raw row per line and numeric measure, ids, money and ratios kept in
  ``extra_columns``; a header without a day is schema drift. Plan detection tests it per iOS app and a 403
  disables it (``skan_attribution`` capability per detected plan).
- GA4 ``skan_cv_schemas``: one Admin API v1alpha snapshot per property of every iOS data stream's schema.
- ``core.ad_apple_attribution_daily``: Google and Meta ``skan_daily``, AppsFlyer ``skan_daily`` and Adjust
  SKAN activity lines in one table with framework, version, postback, coarse and fine value, source
  identifier, winning, redownload, fidelity and date basis; unsupported fields NULL; the project from the
  campaign link or the ``mmp_app`` binding; the newest pull of an account day replaces it.
- ``hist.conversion_value_schemas``: a version per run of equal snapshots with ``valid_from``/``valid_to``;
  an unchanged snapshot (V-08) extends the version, a change or an empty snapshot closes it.
"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from mia.connectors.adjust.activities import ACTIVITY_SCHEMA, read_upload
from mia.connectors.adjust.connector import DOCS_APP as ADJUST_APP
from mia.connectors.adjust.fake import upload_file, upload_line
from mia.connectors.appsflyer import DATA_STREAMS, PLAN_ACCESS, SKAN_DAILY, AppsFlyerConnector
from mia.connectors.appsflyer.connector import DOCS_ANDROID_APP, DOCS_APP, DOCS_TOKEN
from mia.connectors.appsflyer.fake import FakeAppsFlyerApi, docs_sample, skan_line
from mia.connectors.appsflyer.skan import SKAN_API_VERSION, skan_rows
from mia.connectors.base import BadResponse, make_client
from mia.connectors.ga4.connector import Ga4Connector
from mia.connectors.ga4.fake import DOCS_PROPERTY, FakeGa4Api, skan_sample
from mia.connectors.ga4.fake import docs_sample as ga4_sample
from mia.connectors.ga4.skan_schema import SKAN_SCHEMA_STREAM
from mia.connectors.google_ads.gaql import SKAN_SCHEMA as GOOGLE_SKAN
from mia.connectors.meta_ads.insights import SKAN_SCHEMA as META_SKAN
from mia.lake.writer import LakeWriter, PullMeta
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.graph import load_models, models_dir
from tests._versions_oracle import rebuild_checked as rebuild_warehouse

WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
NOW = datetime(2026, 1, 8, 6, tzinfo=UTC)
CREATED = datetime(2026, 1, 1, tzinfo=UTC)
BOTH = {"api_token": DOCS_TOKEN, "app_ids": f"{DOCS_APP}, {DOCS_ANDROID_APP}"}
GOOGLE_ACCOUNT, GOOGLE_CAMPAIGN = "1234567890", "2001"
META_ACCOUNT, META_CAMPAIGN = "act_1001", "9001"
SNAPSHOT = ProjectSnapshot(
    projects=(Project("prj-weather", "MagicWeather", (), None, None, CREATED),),
    connections=(
        Connection("conn-af", "appsflyer", "project", "prj-weather", "AppsFlyer", "active", None),
        Connection("conn-adj", "adjust", "project", "prj-weather", "Adjust", "active", None),
        Connection("conn-ga4", "ga4", "account", None, "GA4", "active", None),
        Connection("conn-gads", "google_ads", "account", None, "Google Ads", "active", None),
        Connection("conn-meta", "meta_ads", "account", None, "Meta Ads", "active", None),
    ),
    bindings=(
        Binding("prj-weather", "conn-af", "appsflyer", "mmp_app", DOCS_APP, "auto"),
        Binding("prj-weather", "conn-adj", "adjust", "mmp_app", ADJUST_APP, "auto"),
        Binding("prj-weather", "conn-ga4", "ga4", "ga4_property", DOCS_PROPERTY, "manual"),
        Binding("prj-weather", "conn-gads", "google_ads", "campaign", GOOGLE_CAMPAIGN, "manual"),
        Binding("prj-weather", "conn-meta", "meta_ads", "campaign", META_CAMPAIGN, "manual"),
    ),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(minutes=1)
        return self.now


def appsflyer(api: FakeAppsFlyerApi, credential: dict[str, str] | None = None) -> AppsFlyerConnector:
    return AppsFlyerConnector(credential or BOTH, transport=api, now=Clock())


def client(api: Any, domains: frozenset[str]) -> Any:
    return make_client(domains, api)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


def write(
    writer: LakeWriter,
    source: str,
    stream: str,
    account: str,
    schema: pa.Schema,
    rows: list[Any],
    window: tuple[date, date] | None = None,
) -> None:
    meta = PullMeta(
        source=source,
        stream=stream,
        account_id=account,
        window_start=window[0] if window else None,
        window_end=window[1] if window else None,
    )
    batches = [pa.RecordBatch.from_pylist(rows, schema=schema)] if rows else []
    writer.write_pull(meta, schema, batches)


# --- AppsFlyer SKAN stream ---------------------------------------------------------------------------------


async def test_skan_is_asked_for_ios_apps_only_with_every_parameter_named(tmp_path: Path) -> None:
    api = FakeAppsFlyerApi()
    af = appsflyer(api)
    assert af.spec.stream(SKAN_DAILY).max_window_days == 31  # AppsFlyer allows 90 per call
    assert af.spec.stream(SKAN_DAILY).restatement_days == 40  # postbacks arrive for about 35 days
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    records = await af.pull_stream_to_lake(
        client(api, af.egress_domains), writer, SKAN_DAILY, date(2026, 1, 1), date(2026, 2, 10)
    )
    assert [(r.account_id, r.window_start, r.window_end) for r in records] == [
        (DOCS_APP, date(2026, 1, 1), date(2026, 1, 31)),
        (DOCS_APP, date(2026, 2, 1), date(2026, 2, 10)),
    ]
    assert {r.api_version for r in records} == {SKAN_API_VERSION}
    url = api.seen[0]
    assert url.startswith(f"https://hq1.appsflyer.com/api/skadnetworks/v3/data/app/{DOCS_APP}?")
    for part in (
        "start_date=2026-01-01",
        "end_date=2026-01-31",
        "date_type=install",
        "view_type=unified",
        "modeled_conversion_values=false",
    ):
        assert part in url
    assert not [s for s in api.seen if DOCS_ANDROID_APP in s]  # an Android app has no SKAN data
    assert SKAN_DAILY not in af.streams_of(DOCS_ANDROID_APP)


def test_skan_rows_keep_measures_by_name_and_leave_money_and_ratios_in_raw() -> None:
    header = "Install Date,Media Source,Campaign,Campaign ID,Site ID,SKAD Fine Conversion Value,"
    header += "Installs,Cost,CTR\n"
    body = header + "2026-01-05,googleadwords_int,Spring Launch,2001,123,24,6,15.00,0.1\n"
    rows = skan_rows(body.encode(), DOCS_APP)
    assert [(r["measure"], r["value"]) for r in rows] == [("installs", Decimal("6.000000000"))]
    row = rows[0]
    assert (row["source_date"], row["fine_value"], row["campaign_id"], row["coarse_value"]) == (
        date(2026, 1, 5),
        24,
        "2001",
        None,
    )
    assert json.loads(row["extra_columns"]) == {"Site ID": "123", "Cost": "15.00", "CTR": "0.1"}
    with pytest.raises(BadResponse, match="no date column"):
        skan_rows(b"Media Source,Installs\nx,1\n", DOCS_APP)
    assert skan_rows(header.encode(), DOCS_APP) == []  # an empty report is the header only


async def test_plan_detection_disables_skan_when_appsflyer_refuses_it(data_dir: Path) -> None:
    account = docs_sample()
    account.denied |= {(DOCS_APP, "skadnetworks_v3")}
    api = FakeAppsFlyerApi(account=account)
    af = appsflyer(api)
    found = await af.detect_access(client(api, af.egress_domains))
    assert {r["checked_stream"]: r["access"] for r in found[DOCS_APP]}[SKAN_DAILY] == "plan_or_permission"
    assert SKAN_DAILY not in {r["checked_stream"] for r in found[DOCS_ANDROID_APP]}
    assert len(found[DOCS_APP]) == len(DATA_STREAMS) + 1  # the CV schema of an iOS app (P6.11)
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    await af.pull_stream_to_lake(client(api, af.egress_domains), writer, PLAN_ACCESS, *WINDOW)
    asked = len(api.seen)
    assert await af.pull_stream_to_lake(client(api, af.egress_domains), writer, SKAN_DAILY, *WINDOW) == []
    assert len(api.seen) == asked  # a disabled stream is not asked again
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT DISTINCT status, platform FROM meta.capabilities "
            "WHERE source = 'appsflyer' AND question_type = 'skan_attribution'"
        ).fetchall() == [("unavailable", "ios")]


# --- GA4 conversion value schemas --------------------------------------------------------------------------


async def test_ga4_snapshot_reads_the_schema_of_each_ios_data_stream(tmp_path: Path) -> None:
    props = ga4_sample()
    props[0].data_streams, props[0].skan_schemas = skan_sample()
    api = FakeGa4Api(properties=props)
    ga4 = Ga4Connector(transport=api)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    record = await ga4.pull_skan_schemas_to_lake(client(api, ga4.egress_domains), writer, DOCS_PROPERTY)
    assert (record.stream, record.account_id, record.api_version) == (
        SKAN_SCHEMA_STREAM,
        DOCS_PROPERTY,
        "v1alpha",
    )
    assert ga4.spec.stream(SKAN_SCHEMA_STREAM).replacement.mode == "append"
    asked = [s for s in api.seen if "analyticsadmin" in s]
    assert any(s.endswith("/dataStreams/1000000001/sKAdNetworkConversionValueSchema") for s in asked)
    assert not any("1000000002/sKAdNetworkConversionValueSchema" in s for s in asked)  # Android stream
    rows = await ga4.skan_schemas(client(api, ga4.egress_domains), ga4._tokens_for(None), DOCS_PROPERTY)
    assert [(r["postback_window"], r["value_index"], r["fine_value"], r["coarse_value"]) for r in rows] == [
        (1, 0, 1, "low"),
        (1, 1, 24, "high"),
        (2, 0, None, "high"),
    ]
    assert rows[1]["lock_enabled"] is True
    assert json.loads(rows[1]["event_mappings"])[0]["eventName"] == "purchase"


# --- models ------------------------------------------------------------------------------------------------


def _google_rows() -> list[dict[str, Any]]:
    base = {
        "source_date": date(2026, 1, 5),
        "source_tz": "America/Los_Angeles",
        "campaign_id": GOOGLE_CAMPAIGN,
        "source_app_id": None,
        "ad_event_type": "INTERACTION",
    }
    return [
        {
            **base,
            "fine_conversion_value": 24,
            "coarse_conversion_value": None,
            "postback_sequence_index": 0,
            "user_type": "NEW_INSTALLER",
            "attribution_credit": "WON",
            "sk_ad_network_installs": 5,
            "sk_ad_network_total_conversions": 7,
        },
        {
            **base,
            "fine_conversion_value": None,
            "coarse_conversion_value": "HIGH",
            "postback_sequence_index": 1,
            "user_type": "REINSTALLER",
            "attribution_credit": "CONTRIBUTED",
            "sk_ad_network_installs": 0,
            "sk_ad_network_total_conversions": 2,
        },
    ]


def _meta_rows() -> list[dict[str, Any]]:
    return [
        {
            "source_date": date(2026, 1, 5),
            "source_tz": "Europe/Istanbul",
            "campaign_id": META_CAMPAIGN,
            "skan_campaign_id": "12",
            "skan_conversion_id": "3",
            "action_type": "mobile_app_install",
            "value_count": Decimal("4"),
        },
    ]


def _adjust_rows() -> list[dict[str, Any]]:
    columns = (
        "{activity_kind}",
        "{created_at}",
        "{adid}",
        "{network_name}",
        "{campaign_name}",
        "{country}",
        "{sk_version}",
        "{sk_conversion_value}",
        "{sk_coarse_conversion_value}",
        "{sk_postback_sequence_index}",
        "{sk_source_identifier}",
        "{sk_did_win}",
        "{sk_redownload}",
        "{sk_fidelity_type}",
    )
    at = 1767603600  # 2026-01-05 09:00:00 UTC
    lines = [
        upload_line(
            "sk_install",
            at + 60,
            "",
            network_name="Google Ads",
            campaign_name="Spring Launch",
            sk_version="4.0",
            sk_conversion_value="24",
            sk_postback_sequence_index="0",
            sk_source_identifier="1234",
            sk_did_win="true",
            sk_redownload="false",
            sk_fidelity_type="1",
        ),
        upload_line(
            "sk_cv_update",
            at + 120,
            "",
            network_name="Facebook Installs",
            campaign_name="Meta Broad",
            sk_version="4.0",
            sk_coarse_conversion_value="medium",
            sk_postback_sequence_index="1",
        ),
        upload_line("install", at + 180, "adid-0001", network_name="Google Ads"),
    ]
    key = f"uploads/{ADJUST_APP}_2026-01-05T090000_a1b2c3_p1.csv.gz"
    return read_upload(key, upload_file(columns, lines))


async def test_core_table_holds_ad_network_and_mmp_postbacks(data_dir: Path) -> None:
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    write(writer, "google_ads", "skan_daily", GOOGLE_ACCOUNT, GOOGLE_SKAN, _google_rows(), WINDOW)
    write(writer, "meta_ads", "skan_daily", META_ACCOUNT, META_SKAN, _meta_rows(), WINDOW)
    write(writer, "adjust", "raw_activities", ADJUST_APP, ACTIVITY_SCHEMA, _adjust_rows())
    api = FakeAppsFlyerApi()
    af = appsflyer(api)
    await af.pull_stream_to_lake(client(api, af.egress_domains), writer, SKAN_DAILY, *WINDOW)
    with build(data_dir) as conn:
        rows = conn.execute(
            "SELECT source, source_kind, framework, version, date_basis, postback_sequence, fine_value, "
            "coarse_value, source_identifier, winning, redownload, fidelity_type, measure, value_count, "
            "project_id FROM core.ad_apple_attribution_daily "
            "ORDER BY source, source_date, line_ref, postback_sequence, measure"
        ).fetchall()
        by_source: dict[str, list[tuple[Any, ...]]] = {}
        for r in rows:
            by_source.setdefault(r[0], []).append(r)
        assert by_source["google_ads"] == [
            (
                "google_ads",
                "ad_network",
                "skan",
                None,
                None,
                0,
                24,
                None,
                None,
                True,
                False,
                "1",
                "sk_ad_network_installs",
                Decimal("5.000000000"),
                "prj-weather",
            ),
            (
                "google_ads",
                "ad_network",
                "skan",
                None,
                None,
                0,
                24,
                None,
                None,
                True,
                False,
                "1",
                "sk_ad_network_total_conversions",
                Decimal("7.000000000"),
                "prj-weather",
            ),
            (
                "google_ads",
                "ad_network",
                "skan",
                None,
                None,
                1,
                None,
                "high",
                None,
                False,
                True,
                "1",
                "sk_ad_network_installs",
                Decimal("0E-9"),
                "prj-weather",
            ),
            (
                "google_ads",
                "ad_network",
                "skan",
                None,
                None,
                1,
                None,
                "high",
                None,
                False,
                True,
                "1",
                "sk_ad_network_total_conversions",
                Decimal("2.000000000"),
                "prj-weather",
            ),
        ]
        assert by_source["meta_ads"] == [
            (
                "meta_ads",
                "ad_network",
                "skan",
                None,
                None,
                None,
                3,
                None,
                "12",
                None,
                None,
                None,
                "mobile_app_install",
                Decimal("4.000000000"),
                "prj-weather",
            ),
        ]
        assert by_source["adjust"] == [
            (
                "adjust",
                "mmp",
                "skan",
                "4.0",
                "arrival",
                0,
                24,
                None,
                "1234",
                True,
                False,
                "1",
                "sk_install",
                Decimal("1.000000000"),
                "prj-weather",
            ),
            (
                "adjust",
                "mmp",
                "skan",
                "4.0",
                "arrival",
                1,
                None,
                "medium",
                None,
                None,
                None,
                None,
                "sk_cv_update",
                Decimal("1.000000000"),
                "prj-weather",
            ),
        ]  # the install line is not a SKAN activity
        assert len(by_source["appsflyer"]) == 7  # four lines, installs only on first postbacks
        assert conn.execute(
            "SELECT measure, value_count, fine_value, coarse_value, winning, media_source, campaign_id, "
            "date_basis, version FROM core.ad_apple_attribution_daily WHERE source = 'appsflyer' "
            "AND source_date = DATE '2026-01-05' AND postback_sequence = 0 AND media_source = 'Facebook Ads' "
            "ORDER BY measure"
        ).fetchall() == [
            ("installs", Decimal("4.000000000"), 3, "low", False, "Facebook Ads", "9001", "install", "4.0"),
            ("postbacks", Decimal("4.000000000"), 3, "low", False, "Facebook Ads", "9001", "install", "4.0"),
        ]
        assert conn.execute(
            "SELECT campaign_name FROM core.ad_apple_attribution_daily "
            "WHERE source = 'adjust' ORDER BY line_ref"
        ).fetchall() == [("Spring Launch",), (None,)]  # a Meta network line keeps no campaign (M-12)
        assert conn.execute(
            "SELECT count(*) FROM core.ad_apple_attribution_daily WHERE conversion_type IS NOT NULL "
            "OR framework <> 'skan'"
        ).fetchone() == (0,)
        documented = {
            r[0]
            for r in conn.execute(
                "SELECT column_name FROM meta.columns WHERE dataset = 'core.ad_apple_attribution_daily'"
            ).fetchall()
        }
        assert {
            "framework",
            "version",
            "postback_sequence",
            "coarse_value",
            "fine_value",
            "source_identifier",
            "winning",
            "conversion_type",
            "date_basis",
        } <= documented


async def test_a_newer_appsflyer_pull_replaces_its_app_day(data_dir: Path) -> None:
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    api = FakeAppsFlyerApi()
    await appsflyer(api).pull_stream_to_lake(
        client(api, frozenset({"hq1.appsflyer.com"})), writer, SKAN_DAILY, *WINDOW
    )
    account = docs_sample()
    account.skan[DOCS_APP] = [
        skan_line(
            "2026-01-05", "googleadwords_int", "Spring Launch", "2001", "0", "24", "high", 9, installs=9
        )
    ]
    later = FakeAppsFlyerApi(account=account)
    await appsflyer(later).pull_stream_to_lake(
        client(later, frozenset({"hq1.appsflyer.com"})),
        writer,
        SKAN_DAILY,
        date(2026, 1, 5),
        date(2026, 1, 5),
    )
    with build(data_dir) as conn:
        assert conn.execute(
            "SELECT source_date, measure, value_count FROM core.ad_apple_attribution_daily "
            "WHERE source = 'appsflyer' ORDER BY source_date, measure"
        ).fetchall() == [
            (date(2026, 1, 5), "installs", Decimal("9.000000000")),
            (date(2026, 1, 5), "postbacks", Decimal("9.000000000")),
            (date(2026, 1, 6), "installs", Decimal("5.000000000")),
            (date(2026, 1, 6), "postbacks", Decimal("5.000000000")),
        ]


async def test_schema_versions_have_validity_ranges(data_dir: Path) -> None:
    props = ga4_sample()
    props[0].data_streams, props[0].skan_schemas = skan_sample()
    api = FakeGa4Api(properties=props)
    ga4 = Ga4Connector(transport=api)
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    http = client(api, ga4.egress_domains)
    first = await ga4.pull_skan_schemas_to_lake(http, writer, DOCS_PROPERTY)
    same = await ga4.pull_skan_schemas_to_lake(http, writer, DOCS_PROPERTY)
    assert same.status == "unchanged"  # V-08: no new file
    schema = props[0].skan_schemas["1000000001"]
    schema["postbackWindowOne"]["conversionValues"][1]["fineValue"] = 32
    changed = await ga4.pull_skan_schemas_to_lake(http, writer, DOCS_PROPERTY)
    props[0].skan_schemas = {}
    removed = await ga4.pull_skan_schemas_to_lake(http, writer, DOCS_PROPERTY)
    assert removed.status == "empty"
    with build(data_dir) as conn:
        versions = conn.execute(
            "SELECT schema_version, valid_from, valid_to, count(*), max(fine_value), min(bundle_id), "
            "min(project_id), min(pull_id) FROM hist.conversion_value_schemas "
            "GROUP BY ALL ORDER BY schema_version"
        ).fetchall()
    assert versions == [
        (
            1,
            first.pulled_at,
            changed.pulled_at,
            3,
            24,
            "com.example.magicweather",
            "prj-weather",
            first.pull_id,
        ),
        (
            2,
            changed.pulled_at,
            removed.pulled_at,
            3,
            32,
            "com.example.magicweather",
            "prj-weather",
            changed.pull_id,
        ),
    ]


async def test_tables_build_without_any_skan_pull(data_dir: Path) -> None:
    (data_dir / "lake").mkdir()
    with build(data_dir) as conn:
        assert conn.execute("SELECT count(*) FROM core.ad_apple_attribution_daily").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM hist.conversion_value_schemas").fetchone() == (0,)
