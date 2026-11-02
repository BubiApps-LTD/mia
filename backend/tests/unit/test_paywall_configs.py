# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.14 (owner decision KR4): Superwall and Adapty paywall configuration.

- Both connectors declare ``paywall_configs`` (daily full snapshot kept in full: ``append``) with the columns
  P7.05 declared; ``mia.warehouse.config_streams`` no longer stands in for either.
- Superwall has a public configuration API (REST API V2): ``pull_paywall_configs_to_lake`` reads every live
  campaign (placements, audiences, variants) and paywall of each application, one row per placement by
  variant (a holdout without a paywall, a paywall the list leaves out read by id) and one row per paywall no
  campaign shows; archived campaigns are not read; paged to the end; without ``campaigns:read`` or
  ``paywalls:read`` the pull is an optional ``PermissionMissing`` and writes nothing.
- Adapty's public server-side API lists paywalls but has no placement or A/B test endpoint: one row per
  paywall that is not deleted, with remote configs, placement/experiment/variant NULL; without the secret
  key or with a 403 the pull is optional and writes nothing.
- An unchanged snapshot writes nothing (V-08). Empty to filled: ``hist.paywall_config`` carries both
  providers' rows with the project from the ``superwall_app`` / ``adapty_app`` binding, and a change opens a
  new version that closes the old one.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia.connectors.adapty import AdaptyConnector
from mia.connectors.adapty.connector import RAW_SCHEMAS as ADAPTY_RAW
from mia.connectors.adapty.fake import DOCS_APP as ADAPTY_APP
from mia.connectors.adapty.fake import FakeAdaptyServerApi, docs_paywalls, world
from mia.connectors.adapty.fake import docs_credential as adapty_credential
from mia.connectors.adapty.paywalls import PAYWALL_CONFIGS_SCHEMA as ADAPTY_SCHEMA
from mia.connectors.adapty.paywalls import PERMISSION_SERVER
from mia.connectors.base import BadResponse, PermissionMissing, make_client
from mia.connectors.base.spec import Cursor, ReplacementMode
from mia.connectors.superwall import SuperwallConnector
from mia.connectors.superwall.connector import DOCS_APP as SW_APP
from mia.connectors.superwall.connector import RAW_SCHEMAS as SUPERWALL_RAW
from mia.connectors.superwall.fake import FakeSuperwallApi, FakeSuperwallRestApi, docs_credential
from mia.connectors.superwall.paywalls import PAYWALL_CONFIGS_SCHEMA as SUPERWALL_SCHEMA
from mia.connectors.superwall.paywalls import SCOPE_CAMPAIGNS, SCOPE_PAYWALLS, parse_paywall
from mia.lake.writer import LakeWriter
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.config_streams import PENDING_RAW_SCHEMAS
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas, rebuild_warehouse

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
SNAPSHOT = ProjectSnapshot(
    projects=(Project("prj-weather", "MagicWeather", (), None, None, datetime(2026, 1, 1, tzinfo=UTC)),),
    connections=(
        Connection("conn-sw", "superwall", "project", None, "Superwall", "active", None),
        Connection("conn-ad", "adapty", "project", None, "Adapty", "active", None),
    ),
    bindings=(
        Binding("prj-weather", "conn-sw", "superwall", "superwall_app", SW_APP, "manual"),
        Binding("prj-weather", "conn-ad", "adapty", "adapty_app", ADAPTY_APP, "manual"),
    ),
)
COLUMNS = [
    "app_id", "placement_id", "paywall_id", "paywall_name", "paywall_revision", "experiment_id", "variant_id",
    "product_ids_json", "config_json",
]  # fmt: skip


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def superwall(**rest: Any) -> tuple[SuperwallConnector, FakeSuperwallRestApi, Any]:
    fake = FakeSuperwallApi(rest=FakeSuperwallRestApi(**rest))
    connector = SuperwallConnector(docs_credential(), transport=fake, now=lambda: NOW)
    return connector, fake.rest, make_client(connector.egress_domains, fake)


def adapty(server: FakeAdaptyServerApi | None = None, **credential: str) -> tuple[AdaptyConnector, Any]:
    transport = world(server=server or FakeAdaptyServerApi())
    connector = AdaptyConnector(credential or adapty_credential(), transport=transport, now=lambda: NOW)
    return connector, make_client(connector.egress_domains, transport)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


# --- declaration -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("connector", "raw"), [(SuperwallConnector, SUPERWALL_RAW), (AdaptyConnector, ADAPTY_RAW)]
)
def test_paywall_configs_stream_is_declared_by_both_connectors(connector: Any, raw: Any) -> None:
    stream = connector().spec.stream("paywall_configs")
    assert stream.cursor is Cursor.FULL_SNAPSHOT
    assert stream.replacement.mode is ReplacementMode.APPEND
    assert stream.schedule.every.total_seconds() == 86400
    assert raw["paywall_configs"].names == COLUMNS
    assert declared_raw_schemas()[f"{connector().id}__paywall_configs"] == raw["paywall_configs"]
    assert f"{connector().id}__paywall_configs" not in PENDING_RAW_SCHEMAS
    assert SUPERWALL_SCHEMA == ADAPTY_SCHEMA
    assert PENDING_RAW_SCHEMAS == {}


def test_declarations_name_the_permissions() -> None:
    sw = SuperwallConnector().spec
    assert SCOPE_CAMPAIGNS in sw.stream("paywall_configs").caveats
    assert SCOPE_PAYWALLS in sw.stream("paywall_configs").caveats
    assert "campaigns:read and paywalls:read" in " ".join(s.text for s in sw.auth.steps)
    ad = AdaptyConnector().spec
    assert "api.adapty.io" in ad.egress_domains
    assert "no placement or A/B test endpoint" in ad.stream("paywall_configs").caveats


# --- Superwall ---------------------------------------------------------------------------------------------


async def test_superwall_reads_campaign_placements_variants_and_paywalls(tmp_path: Path) -> None:
    connector, rest, client = superwall()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    (record,) = await connector.pull_paywall_configs_to_lake(client, writer)
    assert (record.status, record.rows, record.account_id, record.stream) == (
        "written", 8, SW_APP, "paywall_configs"
    )  # fmt: skip
    rows = await connector.paywall_configs(client, SW_APP)
    n = None
    onb = '["weekly_pro","annual_pro"]'
    assert [
        (r["placement_id"], r["experiment_id"], r["variant_id"], r["paywall_id"], r["paywall_name"],
         r["paywall_revision"], r["product_ids_json"])
        for r in rows
    ] == [
        (n, n, n, "pw_draft", "Draft Paywall", "0", "[]"),  # shown by no live campaign
        ("launch", "cmp_sale", "var_s", "pw_sale", "Sale Paywall", "1", '["annual_pro"]'),
        ("onboarding_done", "cmp_onb", "var_a", "pw_onb", "Onboarding Paywall", "3", onb),
        ("onboarding_done", "cmp_onb", "var_b", "pw_tpl", "Template Paywall", "5", '["annual_pro"]'),
        ("onboarding_done", "cmp_onb", "var_h", n, n, n, n),  # the holdout shows no paywall
        ("settings_opened", "cmp_onb", "var_a", "pw_onb", "Onboarding Paywall", "3", onb),
        ("settings_opened", "cmp_onb", "var_b", "pw_tpl", "Template Paywall", "5", '["annual_pro"]'),
        ("settings_opened", "cmp_onb", "var_h", n, n, n, n),
    ]  # fmt: skip
    assert {r["app_id"] for r in rows} == {SW_APP}
    sale = json.loads(rows[1]["config_json"])
    assert sale["variant"] == {"type": "treatment", "percentage": 100}
    assert sale["audience"]["expression"] == "user.country == 'US'"
    assert sale["placement"] == {"id": "pl_launch", "enabled": True, "delivery_mode": None}
    assert sale["paywall"]["status"] == "active"
    assert "paywall_url" not in sale["paywall"]  # links and previews are not configuration
    assert rows[1]["config_json"] == json.dumps(sale, sort_keys=True, separators=(",", ":"))
    # archived campaigns and paywalls are not asked; the lists are paged (limit capped at 2) to the end
    assert all(
        "archived=false" in u
        for u in rest.seen
        if "/v2/campaigns" in u or u.split("?")[0].endswith("/v2/paywalls")
    )
    assert not any(r["experiment_id"] == "cmp_old" or r["paywall_id"] == "pw_old" for r in rows)
    assert any("starting_after=pw_sale" in u for u in rest.seen)
    assert any(u.startswith("https://api.superwall.com/v2/paywalls/pw_tpl") for u in rest.seen)
    # the same snapshot again writes nothing (V-08), also when every list is read one item a page
    (again,) = await connector.pull_paywall_configs_to_lake(client, writer)
    assert again.status == "unchanged"
    rest.max_limit = 1
    assert await connector.paywall_configs(client, SW_APP) == rows
    assert any("starting_after=cmp_onb" in u for u in rest.seen)


@pytest.mark.parametrize("scope", [SCOPE_CAMPAIGNS, SCOPE_PAYWALLS])
async def test_superwall_without_a_scope_writes_nothing(tmp_path: Path, scope: str) -> None:
    connector, _, client = superwall(forbidden=frozenset({scope}))
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    with pytest.raises(PermissionMissing) as caught:
        await connector.pull_paywall_configs_to_lake(client, writer)
    assert caught.value.permission == f"organization API key with the {scope} scope"
    assert caught.value.optional  # only this stream stops; the connection is not held
    assert not list((tmp_path / "lake").rglob("*.parquet"))
    message = (await connector.test_connection(docs_credential())).message
    assert message.endswith(
        f"Paywall configuration is not readable (optional; needs an {caught.value.permission})."
    )


async def test_superwall_connection_test_notes_readable_configuration() -> None:
    connector, _, _ = superwall()
    message = (await connector.test_connection(docs_credential())).message
    assert message.endswith("Paywall configuration (campaigns and paywalls) is readable.")


def test_unreadable_superwall_answers_are_bad_responses() -> None:
    with pytest.raises(BadResponse, match="id is missing"):
        parse_paywall({"object": "paywall", "name": "x"})
    with pytest.raises(BadResponse, match="expected paywall items"):
        parse_paywall({"object": "campaign", "id": "c"})
    with pytest.raises(BadResponse, match="version is not a number"):
        parse_paywall({"object": "paywall", "id": "p", "version": "3"})
    with pytest.raises(BadResponse, match="identifier is missing"):
        parse_paywall({"object": "paywall", "id": "p", "products": [{"store": "app-store"}]})


# --- Adapty ------------------------------------------------------------------------------------------------


async def test_adapty_reads_every_paywall_with_its_remote_configs(tmp_path: Path) -> None:
    server = FakeAdaptyServerApi()
    connector, client = adapty(server)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    record = await connector.pull_paywall_configs_to_lake(client, writer)
    assert (record.status, record.rows, record.account_id, record.stream) == (
        "written", 3, ADAPTY_APP, "paywall_configs"
    )  # fmt: skip
    rows = await connector.paywall_configs(client)
    assert [(r["paywall_id"], r["paywall_name"]) for r in rows] == [
        ("pw-0001", "Premium Subscription"),
        ("pw-0002", "Onboarding"),
        (
            "pw-0003",
            "Black Friday",
        ),  # archived stays: its state is in config_json; deleted pw-0004 is left out
    ]
    for r in rows:
        keys = (r["app_id"], r["placement_id"], r["experiment_id"], r["variant_id"], r["paywall_revision"])
        assert keys == (ADAPTY_APP, None, None, None, None)
    first = json.loads(rows[0]["config_json"])
    assert first["remote_configs"] == [{"locale": "en", "data": '{"title":"Go Premium"}'}]
    assert first["state"] == "live"
    assert first["products"][0]["offer"]["title"] == "Free Trial"
    assert "main_screenshot" not in first
    assert "updated_at" not in first
    assert json.loads(rows[0]["product_ids_json"]) == [
        p["product_id"] for p in docs_paywalls()[0]["products"]
    ]
    assert json.loads(rows[2]["config_json"])["state"] == "archived"
    # the list is paged (page size capped at 3) and each live paywall is read by id with the secret key
    assert any("page%5Bnumber%5D=2" in u for u in server.seen)
    assert any(
        u.startswith("https://api.adapty.io/api/v2/server-side-api/paywalls/pw-0001/") for u in server.seen
    )
    assert not any("pw-0004/" in u for u in server.seen)
    again = await connector.pull_paywall_configs_to_lake(client, writer)
    assert again.status == "unchanged"


async def test_adapty_without_key_or_permission_writes_nothing(tmp_path: Path) -> None:
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    keyless = {k: v for k, v in adapty_credential().items() if k != "secret_key"}
    connector, client = adapty(None, **keyless)
    with pytest.raises(PermissionMissing) as caught:
        await connector.pull_paywall_configs_to_lake(client, writer)
    assert (caught.value.permission, caught.value.optional) == (PERMISSION_SERVER, True)
    connector, client = adapty(FakeAdaptyServerApi(forbidden=True))
    with pytest.raises(PermissionMissing) as caught:
        await connector.pull_paywall_configs_to_lake(client, writer)
    assert (caught.value.permission, caught.value.optional) == (PERMISSION_SERVER, True)
    assert not list((tmp_path / "lake").rglob("*.parquet"))
    message = (await connector.test_connection(adapty_credential())).message
    assert message.endswith(f"Paywall configuration is not readable (optional; needs {PERMISSION_SERVER}).")
    connector, _ = adapty()
    message = (await connector.test_connection(adapty_credential())).message
    assert message.endswith("Paywall configuration is readable.")


# --- empty to filled ---------------------------------------------------------------------------------------


async def test_hist_paywall_config_fills_and_versions_a_change(tmp_path: Path) -> None:
    (tmp_path / "lake").mkdir()
    with build(tmp_path) as conn:
        assert conn.execute("SELECT count(*) FROM hist.paywall_config").fetchone() == (0,)

    sw, rest, sw_client = superwall()
    ad, ad_client = adapty()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    (first,) = await sw.pull_paywall_configs_to_lake(sw_client, writer)
    adapty_pull = await ad.pull_paywall_configs_to_lake(ad_client, writer)
    with build(tmp_path) as conn:
        assert conn.execute(
            "SELECT provider, count(*) FROM hist.paywall_config GROUP BY provider ORDER BY provider"
        ).fetchall() == [("adapty", 3), ("superwall", 8)]
        assert conn.execute("SELECT DISTINCT project_id FROM hist.paywall_config").fetchall() == [
            ("prj-weather",)
        ]
        assert conn.execute(
            "SELECT account_id, paywall_name, paywall_revision, product_ids_json, pull_id, "
            "valid_from = pulled_at "
            "FROM hist.paywall_config WHERE provider = 'superwall' AND placement_id = 'launch'"
        ).fetchall() == [(SW_APP, "Sale Paywall", "1", '["annual_pro"]', first.pull_id, True)]
        assert conn.execute(
            "SELECT pull_id FROM hist.paywall_config WHERE provider = 'adapty' AND paywall_id = 'pw-0001'"
        ).fetchall() == [(adapty_pull.pull_id,)]

    # the onboarding test moves traffic to the template paywall; the next snapshot closes the old versions
    audience = rest.campaigns[SW_APP][0]["audiences"][0]
    audience["variants"][0]["percentage"] = 30
    audience["variants"][1]["percentage"] = 60
    (second,) = await sw.pull_paywall_configs_to_lake(sw_client, writer)
    assert second.status == "written"
    with build(tmp_path) as conn:
        versions = conn.execute(
            "SELECT json_extract(config_json, '$.variant.percentage')::INTEGER, valid_from, valid_to "
            "FROM hist.paywall_config WHERE placement_id = 'onboarding_done' AND variant_id = 'var_b' "
            "ORDER BY valid_from"
        ).fetchall()
        assert [v[0] for v in versions] == [40, 60]
        assert versions[0][1] == first.pulled_at
        assert versions[0][2] == versions[1][1] == second.pulled_at
        # the sale campaign did not change: one version, still open
        assert conn.execute(
            "SELECT count(*), max(valid_from) FROM hist.paywall_config WHERE placement_id = 'launch'"
        ).fetchone() == (1, first.pulled_at)
        assert conn.execute(
            "SELECT count(*) FROM hist.paywall_config WHERE valid_to = 'infinity'::TIMESTAMPTZ"
        ).fetchone() == (11,)
