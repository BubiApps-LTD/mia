# SPDX-License-Identifier: AGPL-3.0-only

"""P14.19: every raw view is documented, and the documentation keeps up with the connectors.

Agents read ``raw.<source>__<stream>`` (and its ``__current`` view) when no model covers a question; until now
every such view was catalogued as 'undocumented', and the metrics hidden in ``fields_json`` had no documented
keys, types or formats. ``mia.warehouse.raw_catalog`` now documents every declared stream from its connector
declaration (caveats, replacement rule), the raw column glossary and the per-view ``json_fields``:

- every declared raw view and its ``__current`` view has a description, grain, keys, replacement rule and a
  description for every column (machine-enforced here and by ``publish_catalog``);
- every ``fields_json`` key the Play and App Store Connect fake APIs write is documented in the view's
  ``json_fields`` (the contract: a connector change that adds a key fails here until it is documented);
- ``catalog_describe`` with a project lists the keys of the newest pull the catalog does not document,
  flagged ``documented: false``.
"""

import asyncio
import json
import shutil
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

import duckdb
import pytest

from mia.connectors.app_store_connect import SALES_REPORTS, AppStoreConnectConnector
from mia.connectors.app_store_connect import fake as asc_fake
from mia.connectors.base import make_client
from mia.connectors.google_play import GooglePlayConnector
from mia.connectors.google_play import fake as play_fake
from mia.lake.writer import LakeWriter
from mia.mcp.reader import Caller, ReadService
from mia.mcp.sandbox.runner import Worker
from mia.state import open_state, state_path
from mia.state.generations import PUBLISHED_DIR, GenerationStore, generation_file
from mia.warehouse import catalog_dir, load_catalog, load_models, rebuild_warehouse
from mia.warehouse.graph import models_dir
from mia.warehouse.raw_catalog import RawDocs, complete_raw_catalog
from mia.warehouse.raw_current import current_view
from tests.unit.test_raw_catalog import _FileWorker
from tests.unit.test_warehouse_builder import Clock

NOW = datetime(2026, 1, 10, 18, tzinfo=UTC)
MAGIC_WEATHER_APP = "1584931234"
NEW_KEY = "A Column Google Added"


@pytest.fixture(scope="module")
def docs() -> RawDocs:
    return RawDocs.default()


def test_every_declared_raw_view_and_column_is_documented(docs: RawDocs) -> None:
    catalog = complete_raw_catalog(load_catalog(catalog_dir()), docs)
    assert len(docs.schemas) > 100
    for view in docs.schemas:
        names = [f"raw.{view}"]
        if docs.streams.get(view) is not None:
            names.append(f"raw.{current_view(view)}")
        for name in names:
            entry = catalog.datasets[name]
            assert entry.description, name
            assert "undocumented" not in entry.description.lower(), name
            assert entry.grain, name
            assert entry.keys, name
            assert entry.restatement_window, name
            documented = {c.name: c for c in entry.columns}
            missing = [c for c in docs.columns(view) if c not in documented]
            assert missing == [], name
            assert all(c.description for c in entry.columns), name


def test_raw_ad_and_contact_identifiers_are_classified(docs: RawDocs) -> None:
    """The glossary classifies raw identifiers like the core tables do (S-10): advertising ids and contact
    details are hashed for agents by default, app user ids are pseudonymous."""
    catalog = complete_raw_catalog(load_catalog(catalog_dir()), docs)
    appsflyer = catalog.datasets["raw.appsflyer__installs"]
    assert appsflyer.column("idfa").pii_class == "ad_id"  # type: ignore[union-attr]
    assert appsflyer.column("idfa").mcp_exposure == "hash"  # type: ignore[union-attr]
    assert appsflyer.column("ip").pii_class == "direct"  # type: ignore[union-attr]
    assert appsflyer.column("customer_user_id").pii_class == "pseudonymous_id"  # type: ignore[union-attr]
    assert catalog.datasets["raw.google_ads__change_events"].column("user_email").mcp_exposure == "hash"  # type: ignore[union-attr]


def test_replacement_rule_is_rendered_from_the_declaration(docs: RawDocs) -> None:
    catalog = complete_raw_catalog(load_catalog(catalog_dir()), docs)
    installs = catalog.datasets["raw.google_play__stats_installs"]
    assert "replace_scope [account, object_name]" in str(installs.restatement_window)
    assert installs.keys == ("account_id", "pull_id", "object_name", "line_number")
    current = catalog.datasets["raw.google_play__stats_installs__current"]
    assert current.keys == ("account_id", "object_name", "line_number")
    assert current.json_fields == installs.json_fields
    assert "superseded" not in " ".join(current.pitfalls)
    assert any("__current" in p for p in installs.pitfalls)
    ga4 = catalog.datasets["raw.ga4__events_daily"]
    assert ga4.description.startswith(" ".join(docs.streams["ga4__events_daily"].caveats.split())[:40])  # type: ignore[union-attr]
    assert "day" in str(ga4.restatement_window)


async def _play_lake(lake: Path, extra_key: bool = False) -> None:
    key = play_fake.docs_key()
    developer = play_fake.docs_sample()
    if extra_key:
        line = play_fake.installs_line("2026-01-07", play_fake.MAGIC_WEATHER, "US", "3", "3")
        columns = [*play_fake.INSTALLS_COLUMNS, NEW_KEY]
        developer.put(
            f"stats/installs/installs_{play_fake.MAGIC_WEATHER}_202601_country.csv",
            play_fake.utf16(play_fake.csv_text(columns, [{**line, NEW_KEY: "x"}])),
        )
    api = play_fake.FakeGooglePlayApi(developer=developer, public_key=key.public_key())
    connector = GooglePlayConnector(play_fake.docs_credential(key), now=lambda: NOW)
    await connector.pull_bucket_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(lake, clock=Clock())
    )


async def _asc_lake(lake: Path) -> None:
    key = asc_fake.docs_key()
    api = asc_fake.FakeAppStoreConnectApi(team=asc_fake.docs_sample(), public_key=key.public_key())
    connector = AppStoreConnectConnector(asc_fake.docs_credential(key), now=lambda: NOW)
    client, writer = make_client(connector.egress_domains, api), LakeWriter(lake, clock=Clock())
    await connector.pull_reports_to_lake(client, writer, date(2026, 1, 5), date(2026, 1, 7), SALES_REPORTS)
    await connector.pull_finance_to_lake(client, writer, date(2025, 12, 1), date(2025, 12, 31))
    await connector.pull_analytics_to_lake(client, writer, MAGIC_WEATHER_APP)


def _keys_per_stream(lake: Path) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    with duckdb.connect() as conn:
        for path in sorted(lake.rglob("*.parquet")):
            rows = conn.execute(
                "SELECT DISTINCT source, stream, fields_json FROM read_parquet(?)", [str(path)]
            ).fetchall()
            for source, stream, fields in rows:
                out.setdefault(f"{source}__{stream}", set()).update(json.loads(fields))
    return out


def test_every_fake_report_key_is_documented(tmp_path: Path, docs: RawDocs) -> None:
    """The contract: every fields_json key the Play and App Store Connect fake APIs write is in the view's
    json_fields, with a type and a description."""
    asyncio.run(_play_lake(tmp_path / "play"))
    asyncio.run(_asc_lake(tmp_path / "asc"))
    seen = {**_keys_per_stream(tmp_path / "play"), **_keys_per_stream(tmp_path / "asc")}
    assert {
        "google_play__stats_installs",
        "google_play__sales_reports",
        "google_play__bucket_reviews",
    } <= set(seen)
    assert {
        "app_store_connect__sales_summary_daily",
        "app_store_connect__finance_monthly",
        "app_store_connect__analytics_downloads_daily",
        "app_store_connect__analytics_engagement_daily",
        "app_store_connect__subscription_event_daily",
    } <= set(seen)
    catalog = complete_raw_catalog(load_catalog(catalog_dir()), docs)
    undocumented = {}
    for view, keys in sorted(seen.items()):
        documented = {f.key: f for f in catalog.datasets[f"raw.{view}"].json_fields}
        assert all(f.type and f.description for f in documented.values()), view
        if keys - set(documented):
            undocumented[view] = sorted(keys - set(documented))
    assert undocumented == {}


def test_catalog_describe_lists_undocumented_json_keys(tmp_path: Path) -> None:
    asyncio.run(_play_lake(tmp_path / "lake", extra_key=True))
    engine = open_state(state_path(tmp_path))
    try:
        target = tmp_path / "mia.duckdb"
        rebuild_warehouse(tmp_path / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()))
        published = tmp_path / PUBLISHED_DIR / generation_file(1)
        published.parent.mkdir(exist_ok=True)
        shutil.copyfile(target, published)
        GenerationStore(engine).record_and_switch(1, published.stat().st_size)
        worker = _FileWorker(published)
        reader = ReadService(lambda: engine, lambda: cast("Worker", worker))
        caller = Caller("tok_all", ("read",), None)

        described: dict[str, Any] = reader.catalog_describe(
            caller, "raw.google_play__stats_installs", project="portfolio"
        )
        fields = {f["key"]: f for f in described["json_fields"]}
        assert fields[NEW_KEY]["documented"] is False
        assert fields[NEW_KEY]["json_path"] == f'$."{NEW_KEY}"'
        assert fields["Daily User Installs"]["documented"] is True
        assert fields["Daily User Installs"]["type"] == "BIGINT"
        # without a project only the documented keys (no data is read)
        plain = reader.catalog_describe(caller, "raw.google_play__stats_installs")
        assert NEW_KEY not in {f["key"] for f in plain["json_fields"]}
        # meta.columns carries the documented keys for agents that read the catalog with SQL
        with duckdb.connect(str(published), read_only=True) as conn:
            row = conn.execute(
                "SELECT data_type, value_format FROM meta.columns"
                " WHERE dataset = 'raw.google_play__earnings_reports'"
                " AND json_path = '$.\"Transaction Date\"'"
            ).fetchone()
        assert row is not None
        assert row[0] == "DATE"
        assert "MMM d, yyyy" in str(row[1])
    finally:
        engine.dispose()
