# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.13 (owner decision KR4): RevenueCat offerings.

- The connector declares ``offerings`` (daily full snapshot kept in full: ``append``) with the columns P7.05
  declared; ``mia.warehouse.config_streams`` no longer stands in for it.
- ``pull_offerings_to_lake`` lists every offering, its packages and their products with the project
  configuration read permissions of the v2 key: one row per offering, package and product, an offering
  without packages and a package without products kept with NULLs, metadata as canonical JSON; one pull per
  project; an unchanged snapshot writes nothing (V-08); without the permission the pull is an optional
  ``PermissionMissing`` naming it and writes nothing.
- Empty to filled: ``hist.offerings`` carries the rows (project from the ``rc_project`` binding) after the
  pull, and a changed offering opens a new version that closes the old one.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia.connectors.base import BadResponse, PermissionMissing, make_client
from mia.connectors.base.spec import Cursor, ReplacementMode
from mia.connectors.revenuecat import RevenueCatConnector
from mia.connectors.revenuecat.connector import RAW_SCHEMAS
from mia.connectors.revenuecat.fake import FakeRevenueCatApi, docs_credential, docs_sample
from mia.connectors.revenuecat.offerings import (
    OFFERINGS_SCHEMA,
    PERMISSION_OFFERINGS,
    PERMISSION_PACKAGES,
    attached_product_id,
    parse_offering,
    parse_package,
)
from mia.lake.writer import LakeWriter
from mia.state.projects import Binding, Connection, Project, ProjectSnapshot
from mia.warehouse.catalog import catalog_dir, load_catalog
from mia.warehouse.config_streams import PENDING_RAW_SCHEMAS
from mia.warehouse.graph import load_models, models_dir
from mia.warehouse.raw import declared_raw_schemas, rebuild_warehouse

NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
KEY_ONLY = {"secret_key": docs_credential()["secret_key"]}
RC_PROJECT = "proj1ab2c3d4"
SNAPSHOT = ProjectSnapshot(
    projects=(Project("prj-weather", "MagicWeather", (), None, None, datetime(2026, 1, 1, tzinfo=UTC)),),
    connections=(Connection("conn-rc", "revenuecat", "project", None, "RevenueCat", "active", None),),
    bindings=(Binding("prj-weather", "conn-rc", "revenuecat", "rc_project", RC_PROJECT, "manual"),),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        self.now += timedelta(hours=1)
        return self.now


def setup(**fake: Any) -> tuple[RevenueCatConnector, FakeRevenueCatApi, Any]:
    api = FakeRevenueCatApi(**fake)
    connector = RevenueCatConnector(KEY_ONLY, transport=api, now=lambda: NOW)
    return connector, api, make_client(connector.egress_domains, api)


def build(data_dir: Path) -> duckdb.DuckDBPyConnection:
    target = data_dir / "mia.duckdb"
    rebuild_warehouse(
        data_dir / "lake", target, load_models(models_dir()), load_catalog(catalog_dir()), SNAPSHOT
    )
    return duckdb.connect(str(target), read_only=True)


# --- declaration -------------------------------------------------------------------------------------------


def test_offerings_stream_is_declared_by_the_connector() -> None:
    spec = RevenueCatConnector().spec
    stream = spec.stream("offerings")
    assert stream.cursor is Cursor.FULL_SNAPSHOT
    assert stream.replacement.mode is ReplacementMode.APPEND
    assert stream.schedule.every.total_seconds() == 86400
    assert PERMISSION_OFFERINGS in stream.caveats
    assert PERMISSION_PACKAGES in stream.caveats
    assert RAW_SCHEMAS["offerings"] == OFFERINGS_SCHEMA
    assert "revenuecat__offerings" not in PENDING_RAW_SCHEMAS
    assert declared_raw_schemas()["revenuecat__offerings"] == OFFERINGS_SCHEMA
    assert OFFERINGS_SCHEMA.names == [
        "offering_id", "offering_lookup_key", "offering_display_name", "is_current", "package_id",
        "package_lookup_key", "package_position", "product_id", "metadata_json", "targeting_json",
    ]  # fmt: skip
    assert "offerings, packages" in " ".join(s.text for s in spec.auth.steps)


# --- the pull ----------------------------------------------------------------------------------------------


async def test_offerings_list_every_package_and_product(tmp_path: Path) -> None:
    connector, api, client = setup()
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    record = await connector.pull_offerings_to_lake(client, writer, RC_PROJECT)
    assert (record.status, record.rows, record.account_id, record.stream) == (
        "written", 7, RC_PROJECT, "offerings"
    )  # fmt: skip
    rows = await connector.offerings(client, RC_PROJECT)
    n = None
    meta = '{"cta":{"color":"#FFAA00"},"title":"Go Premium"}'
    assert [
        (r["offering_id"], r["offering_lookup_key"], r["is_current"], r["package_id"],
         r["package_lookup_key"], r["package_position"], r["product_id"], r["metadata_json"],
         r["targeting_json"])
        for r in rows
    ] == [
        ("ofrnge1a2b3c4d5", "default", True, "pkge1a2b3c4d5", "$rc_monthly", 1, "prod1a2b3c4d5e", meta, n),
        ("ofrnge1a2b3c4d5", "default", True, "pkge6f7g8h9i0", "$rc_annual", 2, "prod6f7g8h9i0j", meta, n),
        ("ofrnge1a2b3c4d5", "default", True, "pkgek1l2m3n4o", "$rc_lifetime", 3, "prodk1l2m3n4o5", meta, n),
        ("ofrngf6g7h8i9j0", "winter_sale", False, "pkgep1q2r3s4t", "$rc_annual", 1, "prod1a2b3c4d5e", n, n),
        ("ofrngf6g7h8i9j0", "winter_sale", False, "pkgep1q2r3s4t", "$rc_annual", 1, "prod6f7g8h9i0j", n, n),
        ("ofrngf6g7h8i9j0", "winter_sale", False, "pkgeu5v6w7x8y", "$rc_custom_gift", n, n, n, n),
        ("ofrngz9y8x7w6v", "holdout", False, n, n, n, n, "{}", n),
    ]  # fmt: skip
    # the offerings, packages and package products endpoints of API v2, paged (page size 2) to the end
    paths = {u.split("?", 1)[0].split(f"/projects/{RC_PROJECT}", 1)[1] for u in api.seen if RC_PROJECT in u}
    assert {"/offerings", "/offerings/ofrnge1a2b3c4d5/packages", "/packages/pkgep1q2r3s4t/products"} <= paths
    assert any("starting_after=pkge6f7g8h9i0" in u for u in api.seen)
    assert all(u.startswith("https://api.revenuecat.com/v2/") for u in api.seen)
    # the same snapshot again writes nothing (V-08)
    again = await connector.pull_offerings_to_lake(client, writer, RC_PROJECT)
    assert again.status == "unchanged"


@pytest.mark.parametrize(
    ("forbidden", "permission"),
    [(PERMISSION_OFFERINGS, PERMISSION_OFFERINGS), (PERMISSION_PACKAGES, PERMISSION_PACKAGES)],
)
async def test_offerings_without_the_permission_write_nothing(
    tmp_path: Path, forbidden: str, permission: str
) -> None:
    connector, _, client = setup(forbidden=frozenset({forbidden}))
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    with pytest.raises(PermissionMissing) as caught:
        await connector.pull_offerings_to_lake(client, writer, RC_PROJECT)
    assert caught.value.permission == permission
    assert caught.value.optional  # only this stream stops; the connection is not held
    assert not list((tmp_path / "lake").rglob("*.parquet"))


def test_unreadable_offering_answers_are_bad_responses() -> None:
    with pytest.raises(BadResponse, match="id is missing"):
        parse_offering({"object": "offering", "lookup_key": "default"})
    with pytest.raises(BadResponse, match="is_current is not a boolean"):
        parse_offering({"object": "offering", "id": "o", "is_current": "yes"})
    with pytest.raises(BadResponse, match="metadata is not an object"):
        parse_offering({"object": "offering", "id": "o", "metadata": "[]"})
    with pytest.raises(BadResponse, match="expected package items"):
        parse_package({"object": "offering", "id": "o"})
    with pytest.raises(BadResponse, match="position is not an integer"):
        parse_package({"object": "package", "id": "p", "position": "1"})
    assert attached_product_id(
        {"product": {"object": "product", "id": "prod1"}, "eligibility_criteria": "all"}
    )
    assert attached_product_id({"object": "product", "id": "prod2"}) == "prod2"
    targeted = parse_offering({"object": "offering", "id": "o", "targeting": {"country": ["US"]}})
    assert json.loads(str(targeted["targeting_json"])) == {"country": ["US"]}


async def test_connection_test_reports_whether_offerings_are_readable() -> None:
    connector, _, _ = setup()
    message = (await connector.test_connection(KEY_ONLY)).message
    assert message.endswith("Offerings are readable.")
    narrow, _, _ = setup(forbidden=frozenset({PERMISSION_PACKAGES}))
    message = (await narrow.test_connection(KEY_ONLY)).message
    assert message.endswith(f"Offerings are not readable (optional; needs {PERMISSION_PACKAGES}).")


# --- empty to filled ---------------------------------------------------------------------------------------


async def test_hist_offerings_fill_and_version_a_change(tmp_path: Path) -> None:
    (tmp_path / "lake").mkdir()
    with build(tmp_path) as conn:
        assert conn.execute("SELECT count(*) FROM hist.offerings").fetchone() == (0,)

    projects = docs_sample()
    connector, _, client = setup(projects=projects)
    writer = LakeWriter(tmp_path / "lake", clock=Clock())
    first = await connector.pull_offerings_to_lake(client, writer, RC_PROJECT)
    with build(tmp_path) as conn:
        assert conn.execute("SELECT count(*) FROM hist.offerings").fetchone() == (7,)
        assert conn.execute(
            "SELECT provider, account_id, offering_lookup_key, package_lookup_key, package_position, "
            "product_id, metadata_json, project_id, pull_id, valid_from = pulled_at "
            "FROM hist.offerings WHERE offering_id = 'ofrnge1a2b3c4d5' ORDER BY package_position"
        ).fetchall() == [
            ("revenuecat", RC_PROJECT, "default", "$rc_monthly", 1, "prod1a2b3c4d5e",
             '{"cta":{"color":"#FFAA00"},"title":"Go Premium"}', "prj-weather", first.pull_id, True),
            ("revenuecat", RC_PROJECT, "default", "$rc_annual", 2, "prod6f7g8h9i0j",
             '{"cta":{"color":"#FFAA00"},"title":"Go Premium"}', "prj-weather", first.pull_id, True),
            ("revenuecat", RC_PROJECT, "default", "$rc_lifetime", 3, "prodk1l2m3n4o5",
             '{"cta":{"color":"#FFAA00"},"title":"Go Premium"}', "prj-weather", first.pull_id, True),
        ]  # fmt: skip

    # the winter sale becomes the current offering; the next snapshot closes its old versions
    sale = projects[0].offerings[1]
    sale["is_current"] = True
    projects[0].offerings[0]["is_current"] = False
    second = await connector.pull_offerings_to_lake(client, writer, RC_PROJECT)
    assert second.status == "written"
    with build(tmp_path) as conn:
        versions = conn.execute(
            "SELECT is_current, valid_from, valid_to FROM hist.offerings "
            "WHERE package_id = 'pkgeu5v6w7x8y' ORDER BY valid_from"
        ).fetchall()
        assert [v[0] for v in versions] == [False, True]
        assert versions[0][1] == first.pulled_at
        assert versions[0][2] == versions[1][1] == second.pulled_at
        assert conn.execute(
            "SELECT count(*) FROM hist.offerings WHERE valid_to = 'infinity'::TIMESTAMPTZ"
        ).fetchone() == (7,)
        # the holdout offering did not change: one version, still open
        assert conn.execute(
            "SELECT count(*), max(valid_from) FROM hist.offerings WHERE offering_lookup_key = 'holdout'"
        ).fetchone() == (1, first.pulled_at)
