# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.07: the catalog loader (blueprint §8.8/§8.10, S-10).

``warehouse/catalog`` loads into ``meta.datasets``/``meta.columns`` with ``additivity``, ``pii_class`` and
``mcp_exposure`` (closed value sets, S-10 exposure defaults, unknown keys rejected). Publishing refuses a
warehouse with an undocumented table or column, a documented column the table lacks or a type that differs
from the declared one, and leaves the previous ``meta`` tables in place. Lake → core → catalog runs end to
end through ``rebuild_warehouse`` and ``mia rebuild-warehouse``, and the result is deterministic.
"""

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

import duckdb
import pytest

from mia import cli
from mia.lake import LakeWriter
from mia.warehouse import (
    CatalogError,
    build_graph,
    catalog_dir,
    load_catalog,
    load_models,
    parse_model,
    publish_catalog,
    rebuild_warehouse,
    undocumented,
)
from mia.warehouse import catalog as catalog_module
from mia.warehouse.builder import WarehouseBuilder
from mia.warehouse.graph import models_dir
from mia.warehouse.raw_catalog import load_glossary
from tests.unit.test_warehouse_builder import D1, D2, LAKE_MODEL, Clock, pull

REPO = Path(__file__).resolve().parents[3]

DAYS_CATALOG = """table: core.days
description: Campaign days, newest source revision.
grain: one row per campaign day, newest source revision
keys: [source_date, key]
sources: [ads/days]
join_recipes: ["core.days.key = link.keys.key"]
pitfalls: [Days restate for 28 days.]
restatement_window: 28 days
columns:
  - {name: source_date, description: Source-local day., type: DATE}
  - name: key
    description: Campaign id as the source reports it.
    pii_class: pseudonymous_id
    source_field: campaign_id
  - name: value
    description: Reported value.
    additivity: "overlaps_with:core.other"
    example: 10
"""


def write_catalog(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def with_meta(root: Path, files: dict[str, str]) -> Path:
    """A catalog folder holding the repository's meta catalog plus ``files``."""
    meta = {
        f"meta/{p.name}": p.read_text(encoding="utf-8")
        for p in sorted((catalog_dir() / "meta").glob("*.yaml"))
    }
    return write_catalog(root, {**meta, **files})


def days_db() -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(":memory:")
    conn.execute("CREATE SCHEMA raw")
    conn.execute(
        "CREATE TABLE raw.ads__days (source_date DATE, key VARCHAR, value VARCHAR, source_revision VARCHAR,"
        " pulled_at TIMESTAMPTZ)"
    )
    WarehouseBuilder(build_graph([parse_model("core.days", LAKE_MODEL)])).build(conn)
    return conn


def rows(conn: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[object, ...]]:
    return conn.execute(sql).fetchall()


# --- loading ----------------------------------------------------------------------------------------------


def test_repository_catalog_loads_and_documents_the_meta_tables() -> None:
    assert catalog_dir() == REPO / "warehouse" / "catalog"
    catalog = load_catalog(catalog_dir())
    assert {"meta.datasets", "meta.columns"} <= set(catalog.datasets)
    columns = catalog["meta.columns"]
    assert {"additivity", "pii_class", "mcp_exposure"} <= {c.name for c in columns.columns}
    assert columns.keys == ("dataset", "column_name")


def test_every_core_table_has_a_short_plain_title() -> None:
    """P24.53 (GROWTH-10): the approval trail names a table by its catalog title, so every core table has a
    non-empty title of at most 60 characters; a catalog file without one still loads (title None)."""
    catalog = load_catalog(catalog_dir())
    core = [d for d in catalog.datasets.values() if d.layer == "core"]
    assert core
    for dataset in core:
        assert dataset.title, f"{dataset.name} has no title"
        assert len(dataset.title) <= 60, f"{dataset.name}: title longer than 60 characters"
    assert catalog["core.ad_perf_campaign_country_daily"].title == "Ad delivery by campaign and country"


def test_a_title_is_optional_and_trimmed(tmp_path: Path) -> None:
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "days.yaml").write_text(DAYS_CATALOG, encoding="utf-8")
    assert load_catalog(tmp_path)["core.days"].title is None
    titled = "title: '  Campaign days '\n" + DAYS_CATALOG
    (tmp_path / "core" / "days.yaml").write_text(titled, encoding="utf-8")
    assert load_catalog(tmp_path)["core.days"].title == "Campaign days"


def test_value_sets_match_catalog_check() -> None:
    spec = importlib.util.spec_from_file_location("catalog_check", REPO / "infra/scripts/catalog_check.py")
    assert spec is not None
    assert spec.loader is not None
    sys.path.insert(0, str(REPO / "infra/scripts"))
    try:
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
    finally:
        sys.path.remove(str(REPO / "infra/scripts"))
    assert gate.ADDITIVITY == catalog_module.ADDITIVITY
    assert gate.OVERLAPS_PREFIX == catalog_module.OVERLAPS_PREFIX
    assert gate.PII_CLASSES == catalog_module.PII_CLASSES
    assert gate.MCP_EXPOSURES == catalog_module.MCP_EXPOSURES
    assert gate.TABLE_KEYS == catalog_module.TABLE_KEYS
    assert gate.COLUMN_KEYS == catalog_module.COLUMN_KEYS


def _catalog_check_module() -> Any:
    spec = importlib.util.spec_from_file_location("catalog_check", REPO / "infra/scripts/catalog_check.py")
    assert spec is not None
    assert spec.loader is not None
    sys.path.insert(0, str(REPO / "infra/scripts"))
    try:
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
    finally:
        sys.path.remove(str(REPO / "infra/scripts"))
    return gate


def test_catalog_sources_name_declared_streams() -> None:
    """Every ``<source>/<stream>`` catalog source is a stream a shipped connector (or the demo) declares, or
    one of MIA's own inputs the reader treats as state (P14.17): a source no connector pulls made provenance
    say 'no pull yet' for a table built on every generation (``connectors/capabilities``)."""
    from mia.connectors.pulls import shipped_connectors
    from mia.mcp.reader import DEMO_PREFIX, STATE_SOURCES
    from mia.warehouse.raw import declared_raw_schemas

    declared = {(c.spec.id, s.name) for c in shipped_connectors().values() for s in c.spec.streams}
    demo = {tuple(v.split("__", 1)) for v in declared_raw_schemas()}
    # P14.23: a demo-only stream is named demo/<source>/<stream>, so no agent reads it as a connected source
    undeclared = sorted(
        f"{d.path}: {item}"
        for d in load_catalog(catalog_dir()).datasets.values()
        for item in d.sources
        if "/" in item
        and not item.startswith(STATE_SOURCES)
        and not (
            item.startswith(DEMO_PREFIX) and tuple(item[len(DEMO_PREFIX) :].split("/", 1)) in demo - declared
        )
        and tuple(item.split("/", 1)) not in declared
    )
    assert undeclared == []
    gate = _catalog_check_module()
    assert set(gate.INTERNAL_SOURCES) == {p for p in STATE_SOURCES if p.endswith("/")}
    assert gate.DEMO_PREFIX == DEMO_PREFIX
    assert {tuple(s.split("/", 1)) for s in gate.DEMO_STREAMS} <= demo - declared
    assert gate.source_problems(str(REPO)) == []
    assert gate.source_problems(str(REPO), extra_sources={"meta.capabilities": ["connectors2/x"]}) != []


def test_catalog_sources_are_declared_streams() -> None:
    """P14.23: the demo feed's streams are no connector's; without the demo/ prefix catalog:check refuses
    them, and provenance still reads a demo/ entry as that stream's pulls."""
    from mia.mcp.reader import Dataset

    gate = _catalog_check_module()
    bare = gate.source_problems(str(REPO), extra_sources={"core.x": ["app_store_connect/installs_daily"]})
    assert [p for p in bare if "app_store_connect/installs_daily" in p] != []
    assert (
        gate.source_problems(str(REPO), extra_sources={"core.x": ["demo/app_store_connect/installs_daily"]})
        == []
    )
    assert gate.source_problems(str(REPO), extra_sources={"core.x": ["demo/app_store_connect/sales"]}) != []
    sources = ("demo/google_play/installs_daily", "ecb_fx/daily_rates")
    entry = Dataset("core.x", "core", "", None, (), sources, (), (), None)
    assert entry.streams == (("google_play", "installs_daily"), ("ecb_fx", "daily_rates"))


def test_load_reads_attributes_and_s10_exposure_defaults(tmp_path: Path) -> None:
    ids = """description: Identifiers.
grain: one row per user
keys: user_key
columns:
  user_key: {description: Provider user id., pii_class: pseudonymous_id}
  idfa: {description: Advertising id., pii_class: ad_id}
  email: {description: Email address., pii_class: direct}
  amm_row: {description: Restricted row-level field., pii_class: none, mcp_exposure: hide}
  spend: {description: Spend., additivity: sum_safe, vendor_computed: true}
"""
    root = write_catalog(tmp_path, {"core/days.yaml": DAYS_CATALOG, "link.users.yaml": ids})
    catalog = load_catalog(root)
    assert list(catalog.datasets) == ["core.days", "link.users"]
    days = catalog["core.days"]
    assert (days.layer, days.keys, days.sources, days.restatement_window, days.path) == (
        "core",
        ("source_date", "key"),
        ("ads/days",),
        "28 days",
        "core/days.yaml",
    )
    key = days.column("key")
    assert key is not None
    assert (key.pii_class, key.mcp_exposure, key.source_field) == (
        "pseudonymous_id",
        "show",
        "campaign_id",
    )
    value = days.column("value")
    assert value is not None
    assert (value.additivity, value.example, value.pii_class) == (
        "overlaps_with:core.other",
        "10",
        "none",
    )
    users = catalog["link.users"]
    assert users.keys == ("user_key",)
    exposure = {c.name: (c.pii_class, c.mcp_exposure) for c in users.columns}
    assert exposure == {
        "user_key": ("pseudonymous_id", "show"),
        "idfa": ("ad_id", "hash"),
        "email": ("direct", "hash"),
        "amm_row": ("none", "hide"),
        "spend": ("none", "show"),
    }
    spend = users.column("spend")
    assert spend is not None
    assert spend.vendor_computed
    assert spend.additivity == "sum_safe"
    assert load_catalog(tmp_path / "missing").datasets == {}


@pytest.mark.parametrize(
    ("change", "needle"),
    [
        (('additivity: "overlaps_with:core.other"', "additivity: summable"), "additivity `summable`"),
        (('additivity: "overlaps_with:core.other"', 'additivity: "overlaps_with:"'), "overlaps_with:`"),
        (("pii_class: pseudonymous_id", "pii_class: email"), "pii_class `email`"),
        (("pii_class: pseudonymous_id", "pii-class: direct"), "unknown key `pii-class`"),
        (("pii_class: pseudonymous_id", "mcp_exposure: mask"), "mcp_exposure `mask`"),
        (("example: 10", 'vendor_computed: "yes"'), "`vendor_computed` must be"),
        (("restatement_window: 28 days", "caveat: x"), "unknown key `caveat`"),
        (("keys: [source_date, key]", "keys: [source_date, ad_id]"), "key `ad_id` is not a documented"),
        (("description: Campaign days, newest source revision.\n", ""), "has no `description`"),
        (("description: Reported value.", "unit: x"), "core.days.value has no description"),
        (("table: core.days", "table: staging.days"), "table `staging.days` is not <layer>.<table>"),
        (
            ("  - {name: source_date", "  - {name: key, description: dup}\n  - {name: source_date"),
            "column key is documented twice",
        ),
    ],
)
def test_load_rejects_invalid_files(tmp_path: Path, change: tuple[str, str], needle: str) -> None:
    old, new = change
    assert old in DAYS_CATALOG
    root = write_catalog(tmp_path, {"core/days.yaml": DAYS_CATALOG.replace(old, new)})
    with pytest.raises(CatalogError) as exc:
        load_catalog(root)
    assert any(needle in p for p in exc.value.problems), exc.value.problems


def test_column_aliases_load_and_are_checked(tmp_path: Path) -> None:
    """A column may declare ``aliases`` (P15.17): the other names agents write for it. An alias that is a
    real column of the same table, that two columns share, or that is not a lower-case identifier is
    refused."""
    aliased = DAYS_CATALOG.replace(
        "description: Source-local day., type: DATE}",
        "description: Source-local day., type: DATE, aliases: [day, report_date]}",
    )
    root = write_catalog(tmp_path / "ok", {"core/days.yaml": aliased})
    column = load_catalog(root)["core.days"].column("source_date")
    assert column is not None
    assert column.aliases == ("day", "report_date")
    plain = load_catalog(write_catalog(tmp_path / "plain", {"core/days.yaml": DAYS_CATALOG}))["core.days"]
    assert all(c.aliases == () for c in plain.columns)

    for text, needle in (
        (
            aliased.replace("[day, report_date]", "[day, value]"),
            "alias `value` of core.days.source_date is a column",
        ),
        (
            aliased.replace(
                "    source_field: campaign_id", "    source_field: campaign_id\n    aliases: [day]"
            ),
            "alias `day` of core.days is declared by more than one column",
        ),
        (
            aliased.replace("[day, report_date]", "[Report Date]"),
            "aliases must be a list of lower-case identifiers",
        ),
        (aliased.replace("[day, report_date]", "day"), "aliases must be a list of lower-case identifiers"),
    ):
        bad = write_catalog(tmp_path / str(abs(hash(text))), {"core/days.yaml": text})
        with pytest.raises(CatalogError) as exc:
            load_catalog(bad)
        assert any(needle in p for p in exc.value.problems), exc.value.problems


def test_load_reports_every_problem_and_duplicates(tmp_path: Path) -> None:
    root = write_catalog(
        tmp_path,
        {
            "core/days.yaml": DAYS_CATALOG,
            "core.days.yml": DAYS_CATALOG,
            "core/bad.yaml": "- a list\n",
            "core/broken.yaml": "table: [unclosed\n",
        },
    )
    with pytest.raises(CatalogError) as exc:
        load_catalog(root)
    problems = exc.value.problems
    assert any("table core.days is already documented in" in p for p in problems), problems
    assert any("core/bad.yaml: a catalog file must be a mapping" in p for p in problems), problems
    assert any("core/broken.yaml: invalid YAML" in p for p in problems), problems


def test_a_changed_file_is_read_again_and_a_failure_is_not_kept(tmp_path: Path) -> None:
    """Parsed entries are reused by content, never by path or file time: a rebuild sees every edit."""
    root = write_catalog(
        tmp_path, {"core/days.yaml": DAYS_CATALOG, "raw/_columns/common.yaml": "columns: {}\n"}
    )
    path, glossary = root / "core/days.yaml", root / "raw/_columns/common.yaml"
    stat = path.stat()
    first = load_catalog(root)
    assert load_catalog(root)["core.days"] is first["core.days"]  # unchanged: not parsed again

    def edit(file: Path, text: str) -> None:
        file.write_text(text, encoding="utf-8")
        os.utime(file, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # the same file time

    edit(path, DAYS_CATALOG.replace("28 days.", "35 days."))  # the same size too
    assert load_catalog(root)["core.days"].pitfalls == ("Days restate for 35 days.",)
    edit(path, "table: [unclosed\n")
    for _ in range(2):
        with pytest.raises(CatalogError, match="invalid YAML"):
            load_catalog(root)
    edit(path, DAYS_CATALOG)
    assert load_catalog(root) == first

    assert load_glossary(root) == {"common": {}}
    edit(glossary, "columns: {key: The key.}\n")
    loaded = load_glossary(root)
    assert loaded["common"]["key"].description == "The key."
    loaded["common"].clear()  # a caller's change stays its own
    assert load_glossary(root)["common"]["key"].description == "The key."
    edit(glossary, "columns: [key]\n")
    for _ in range(2):
        with pytest.raises(CatalogError, match="one `columns:` mapping"):
            load_glossary(root)


# --- publishing -------------------------------------------------------------------------------------------


def test_the_bulk_insert_stores_what_one_insert_per_row_stores() -> None:
    conn = duckdb.connect(":memory:")
    ddl = (
        "(name VARCHAR NOT NULL, n INTEGER, ok BOOLEAN, unit VARCHAR, never VARCHAR, tags VARCHAR[] NOT NULL)"
    )
    conn.execute(f"CREATE TABLE bulk {ddl}")
    conn.execute(f"CREATE TABLE single {ddl}")
    values: list[tuple[Any, ...]] = [
        ('it\'s "quoted"; --', 1, True, None, None, []),
        ("", None, False, "", None, ["a", "b,c", "[d]"]),
        ("\u015fu \u0131\u015f\n2", 2, None, "NULL", None, ["", "it's"]),
        ("10", 3, True, "1.50", None, ["10"]),
    ]
    catalog_module._insert_rows(conn, "bulk", values)
    conn.executemany("INSERT INTO single VALUES (?, ?, ?, ?, ?, ?)", values)
    assert rows(conn, "SELECT * FROM bulk") == rows(conn, "SELECT * FROM single") == values
    catalog_module._insert_rows(conn, "bulk", [])
    with pytest.raises(duckdb.ConstraintException):
        catalog_module._insert_rows(conn, "bulk", [("a", 1, True, None, None, None)])
    assert rows(conn, "SELECT count(*) FROM bulk") == [(4,)]


def test_publish_writes_meta_datasets_and_columns(tmp_path: Path) -> None:
    catalog = load_catalog(with_meta(tmp_path, {"core/days.yaml": DAYS_CATALOG}))
    conn = days_db()
    publish_catalog(conn, catalog)
    assert rows(
        conn,
        "SELECT dataset, layer, keys, sources, join_recipes, pitfalls, restatement_window,"
        " catalog_file FROM meta.datasets"
        " WHERE dataset NOT IN ('meta.pulls', 'meta.retention_log', 'meta.ga4_report_defs',"
        " 'meta.capabilities') AND layer <> 'raw'"
        " ORDER BY dataset",
    ) == [
        (
            "core.days",
            "core",
            ["source_date", "key"],
            ["ads/days"],
            ["core.days.key = link.keys.key"],
            ["Days restate for 28 days."],
            "28 days",
            "core/days.yaml",
        ),
        (
            "meta.columns",
            "meta",
            ["dataset", "column_name"],
            ["warehouse/catalog"],
            ["meta.columns.dataset = meta.datasets.dataset"],
            [],
            None,
            "meta/columns.yaml",
        ),
        ("meta.datasets", "meta", ["dataset"], ["warehouse/catalog"], [], [], None, "meta/datasets.yaml"),
    ]
    assert rows(
        conn,
        "SELECT column_name, ordinal, data_type, unit, example, vendor_computed, source_field, additivity,"
        " pii_class, mcp_exposure FROM meta.columns WHERE dataset = 'core.days' ORDER BY ordinal",
    ) == [
        ("source_date", 1, "DATE", None, None, False, None, None, "none", "show"),
        ("key", 2, "VARCHAR", None, None, False, "campaign_id", None, "pseudonymous_id", "show"),
        ("value", 3, "VARCHAR", None, "10", False, None, "overlaps_with:core.other", "none", "show"),
    ]
    # meta.columns documents itself with the types the warehouse actually has
    assert rows(
        conn,
        "SELECT column_name, data_type FROM meta.columns WHERE dataset = 'meta.columns'"
        " AND column_name IN ('ordinal', 'vendor_computed') ORDER BY ordinal",
    ) == [("ordinal", "INTEGER"), ("vendor_computed", "BOOLEAN")]
    total = sum(len(d.columns) for d in catalog.datasets.values())
    assert rows(conn, "SELECT count(*) FROM meta.columns WHERE dataset NOT LIKE 'raw.%'") == [(total,)]
    # P14.19: the raw view is documented too; a stream no connector declares says so
    [(description,)] = rows(conn, "SELECT description FROM meta.datasets WHERE dataset = 'raw.ads__days'")
    assert "no shipped connector declares" in str(description)
    # the file catalog alone does not cover raw views; publish_catalog completes it from the declarations
    assert undocumented(conn, catalog) == ["table raw.ads__days is not documented in warehouse/catalog"]


def test_publish_is_deterministic(tmp_path: Path) -> None:
    catalog = load_catalog(with_meta(tmp_path, {"core/days.yaml": DAYS_CATALOG}))
    first, second = days_db(), days_db()
    publish_catalog(first, catalog)
    publish_catalog(second, catalog)
    publish_catalog(second, catalog)  # republishing replaces, never appends
    for name in ("meta.datasets", "meta.columns"):
        query = f"SELECT * FROM {name} ORDER BY ALL"  # noqa: S608
        assert rows(first, query) == rows(second, query)


@pytest.mark.parametrize(
    ("sql", "needle"),
    [
        ("CREATE TABLE core.extra (a INT)", "table core.extra is not documented in warehouse/catalog"),
        ("CREATE SCHEMA link; CREATE VIEW link.v AS SELECT 1 AS a", "table link.v is not documented"),
        (
            "ALTER TABLE core.days ADD COLUMN spend INT",
            "column core.days.spend is not documented in core/days.yaml",
        ),
        (
            "ALTER TABLE core.days DROP COLUMN value",
            "column core.days.value is documented in core/days.yaml but",
        ),
        ("ALTER TABLE core.days ALTER source_date TYPE VARCHAR", "core.days.source_date is VARCHAR but"),
    ],
)
def test_publish_refuses_an_undocumented_table_or_column(tmp_path: Path, sql: str, needle: str) -> None:
    catalog = load_catalog(with_meta(tmp_path, {"core/days.yaml": DAYS_CATALOG}))
    conn = days_db()
    publish_catalog(conn, catalog)
    before = rows(conn, "SELECT * FROM meta.columns ORDER BY ALL")
    conn.execute(sql)
    with pytest.raises(CatalogError) as exc:
        publish_catalog(conn, catalog)
    assert any(needle in p for p in exc.value.problems), exc.value.problems
    assert rows(conn, "SELECT * FROM meta.columns ORDER BY ALL") == before  # rolled back


def test_publish_refuses_a_catalog_without_the_meta_tables(tmp_path: Path) -> None:
    catalog = load_catalog(write_catalog(tmp_path, {"core/days.yaml": DAYS_CATALOG}))
    with pytest.raises(CatalogError) as exc:
        publish_catalog(days_db(), catalog)
    assert "table meta.columns is not documented in warehouse/catalog" in exc.value.problems


def test_documented_but_not_yet_built_tables_take_the_declared_type(tmp_path: Path) -> None:
    waiting = DAYS_CATALOG.replace("table: core.days", "table: core.later")
    catalog = load_catalog(with_meta(tmp_path, {"core/days.yaml": DAYS_CATALOG, "core/later.yaml": waiting}))
    conn = days_db()
    publish_catalog(conn, catalog)
    assert rows(
        conn, "SELECT column_name, data_type FROM meta.columns WHERE dataset = 'core.later' ORDER BY ordinal"
    ) == [("source_date", "DATE"), ("key", None), ("value", None)]


# --- lake → core → catalog --------------------------------------------------------------------------------


def test_rebuild_flows_lake_to_core_to_catalog(tmp_path: Path) -> None:
    lake, target, sql = tmp_path / "lake", tmp_path / "mia.duckdb", tmp_path / "sql"
    (sql / "core").mkdir(parents=True)
    (sql / "core" / "days.sql").write_text(LAKE_MODEL)
    # core.mia_actions (P9.16), core.ga4_agent_report_defs (P14.24) and hist.live_entity_reads (P9.18) are
    # published on every rebuild, so the catalog documents them too
    mia_actions = (catalog_dir() / "core" / "mia_actions.yaml").read_text(encoding="utf-8")
    agent_defs = (catalog_dir() / "core" / "ga4_agent_report_defs.yaml").read_text(encoding="utf-8")
    live_reads = (catalog_dir() / "hist" / "live_entity_reads.yaml").read_text(encoding="utf-8")
    files = {
        "core/days.yaml": DAYS_CATALOG,
        "core/mia_actions.yaml": mia_actions,
        "core/ga4_agent_report_defs.yaml": agent_defs,
        "hist/live_entity_reads.yaml": live_reads,
    }
    catalog = load_catalog(with_meta(tmp_path / "catalog", files))
    writer = LakeWriter(lake, clock=Clock())
    pull(writer, [(D1, "c1", "10"), (D2, "c1", "20")], "r1")

    rebuild_warehouse(lake, target, load_models(sql), catalog)
    with duckdb.connect(str(target), read_only=True) as conn:
        assert rows(conn, "SELECT count(*) FROM core.days") == [(2,)]
        assert rows(conn, "SELECT dataset FROM meta.datasets WHERE layer <> 'raw' ORDER BY dataset") == [
            ("core.days",),
            ("core.ga4_agent_report_defs",),
            ("core.mia_actions",),
            ("hist.live_entity_reads",),
            ("meta.capabilities",),
            ("meta.columns",),
            ("meta.datasets",),
            ("meta.ga4_report_defs",),
            ("meta.pulls",),
            ("meta.retention_log",),
        ]
        assert rows(conn, "SELECT status, row_count, file_count FROM meta.pulls") == [("written", 2, 1)]
        # P14.19: every raw view of the warehouse is documented, the shipped raw files included
        raw = {r[0] for r in rows(conn, "SELECT dataset FROM meta.datasets WHERE layer = 'raw'")}
        assert {"raw.ads__days", "raw.published_pulls", "raw.google_play__stats_installs"} <= raw
        first = rows(conn, "SELECT * FROM meta.columns ORDER BY ALL")

    rebuild_warehouse(lake, target, load_models(sql), catalog)  # rebuild from raw: same catalog tables
    with duckdb.connect(str(target), read_only=True) as conn:
        assert rows(conn, "SELECT * FROM meta.columns ORDER BY ALL") == first

    # a model column the catalog does not document fails the rebuild and keeps the previous warehouse
    (sql / "core" / "days.sql").write_text(
        LAKE_MODEL.replace("SELECT source_date, key, value", "SELECT source_date, key, value, 1 AS extra")
    )
    with pytest.raises(CatalogError, match=r"core\.days\.extra is not documented"):
        rebuild_warehouse(lake, target, load_models(sql), catalog)
    with duckdb.connect(str(target), read_only=True) as conn:
        assert rows(conn, "SELECT * FROM meta.columns ORDER BY ALL") == first
    assert sorted(p.name for p in tmp_path.iterdir()) == ["catalog", "lake", "mia.duckdb", "sql"]


def test_cli_rebuild_warehouse_publishes_the_catalog(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    writer = LakeWriter(data_dir / "lake", clock=Clock())
    pull(writer, [(D1, "c1", "10")], "r1")
    assert cli.main(["rebuild-warehouse", "--data-dir", str(data_dir)]) == 0
    capsys.readouterr()
    with duckdb.connect(str(data_dir / "mia.duckdb"), read_only=True) as conn:
        datasets = {str(r[0]) for r in rows(conn, "SELECT dataset FROM meta.datasets")}
        files = set(load_catalog(catalog_dir()).datasets)
        # P14.19: the raw views beyond the catalog files are documented from the connector declarations
        assert {d for d in datasets if not d.startswith("raw.")} == {
            d for d in files if not d.startswith("raw.")
        }
        assert files <= datasets
        assert rows(
            conn, "SELECT count(*) FROM meta.columns WHERE mcp_exposure NOT IN ('show', 'hash', 'hide')"
        ) == [(0,)]


def test_cli_rebuild_warehouse_reports_a_broken_catalog(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = write_catalog(
        tmp_path / "catalog",
        {"core/days.yaml": DAYS_CATALOG.replace("pii_class: pseudonymous_id", "pii_class: secret")},
    )
    monkeypatch.setattr(cli, "catalog_dir", lambda: broken)
    assert cli.main(["rebuild-warehouse", "--data-dir", str(data_dir)]) == 1
    assert "pii_class `secret`" in capsys.readouterr().err
    assert not (data_dir / "mia.duckdb").exists()


def test_empty_install_builds_every_cataloged_model(tmp_path: Path) -> None:
    """P14.06: on an empty install every shipped model builds (no raw stream a model reads is undeclared),
    so every cataloged table is in the generation; core.fx_rates is empty until the first ECB pull."""
    from mia.state.projects import ProjectSnapshot
    from mia.warehouse.graph import models_dir

    lake = tmp_path / "lake"
    lake.mkdir()
    target = tmp_path / "mia.duckdb"
    graph, catalog = load_models(models_dir()), load_catalog(catalog_dir())
    result = rebuild_warehouse(lake, target, graph, catalog, ProjectSnapshot())
    assert result.report.waiting == ()
    with duckdb.connect(str(target), read_only=True) as conn:
        documented = {r[0] for r in conn.execute("SELECT dataset FROM meta.datasets").fetchall()}
        built = {
            f"{s}.{t}"
            for s, t in conn.execute(
                "SELECT DISTINCT schema_name, table_name FROM duckdb_columns()"
            ).fetchall()
        }
        assert documented - built == set()  # in_generation is true for every cataloged table
        assert conn.execute("SELECT count(*) FROM core.fx_rates").fetchone() == (0,)


def test_publish_refuses_an_undocumented_raw_column() -> None:
    """P14.19: a declared raw view is held to the catalog like a model table, so a column the catalog lacks
    (here a surprise column next to the Play bucket columns) fails publish_catalog."""
    from mia.warehouse.catalog import Catalog

    catalog = load_catalog(catalog_dir())
    raw_only = Catalog({k: v for k, v in catalog.datasets.items() if k.startswith("raw.")})
    with duckdb.connect() as conn:
        conn.execute("CREATE SCHEMA raw")
        conn.execute(
            "CREATE VIEW raw.google_play__stats_installs AS SELECT 'stats/installs/x.csv' AS object_name,"
            " 2 AS line_number, '{}' AS fields_json, 1 AS surprise"
        )
        with pytest.raises(CatalogError) as refused:
            publish_catalog(conn, raw_only)
    problems = " ".join(refused.value.problems)
    assert "raw.google_play__stats_installs.surprise is not documented" in problems
    assert "raw.google_play__stats_installs.object_name" not in problems


def test_pitfalls_carry_columns_or_always_tags(tmp_path: Path) -> None:
    """P14.22: a pitfall is a text or {text, columns} / {text, always}; tags survive by text."""
    tagged = DAYS_CATALOG.replace(
        "pitfalls: [Days restate for 28 days.]",
        "pitfalls:\n  - Days restate for 28 days.\n  - {text: Values overlap., columns: [value]}\n"
        "  - {text: Rows are campaigns., always: true}",
    )
    days = load_catalog(write_catalog(tmp_path / "ok", {"core/days.yaml": tagged}))["core.days"]
    assert days.pitfalls == ("Days restate for 28 days.", "Values overlap.", "Rows are campaigns.")
    assert days.tags_of("Days restate for 28 days.") == ()
    assert days.tags_of("Values overlap.") == ("value",)
    assert days.tags_of("Rows are campaigns.") == ("*",)
    for bad, problem in (
        ("{text: X., columns: [valu]}", "column `valu` is not a documented column"),
        ("{text: X.}", "exactly one of `columns` or `always: true`"),
        ("{text: X., always: true, columns: [value]}", "exactly one of"),
        ("{text: X., always: yes please}", "always must be true or false"),
        ("{txt: X., always: true}", "unknown key `txt`"),
    ):
        broken = DAYS_CATALOG.replace("[Days restate for 28 days.]", f"[{bad}]")
        with pytest.raises(CatalogError, match=problem):
            load_catalog(write_catalog(tmp_path / str(abs(hash(bad))), {"core/days.yaml": broken}))


def test_every_shipped_pitfall_is_tagged_with_its_columns_or_always() -> None:
    """P14.22 check: sql_query's text footer quotes only `always` pitfalls and those tagged with a referenced
    column, so an untagged pitfall would never reach an agent as text. Every pitfall of the shipped catalog,
    the generated raw and ``__current`` entries included, is tagged, and a column tag names a column the
    table really has (or a documented ``fields_json`` key)."""
    from mia.warehouse.raw_catalog import RawDocs, complete_raw_catalog

    catalog = complete_raw_catalog(load_catalog(catalog_dir()), RawDocs.default())
    layers = {name.partition(".")[0] for name in catalog.datasets}
    assert {"core", "hist", "link", "meta", "raw"} <= layers
    untagged, unknown = [], []
    for name, dataset in catalog.datasets.items():
        columns = {c.name for c in dataset.columns} | {f"fields_json.{j.key}" for j in dataset.json_fields}
        for pitfall in dataset.pitfalls:
            tags = dataset.tags_of(pitfall)
            if not tags:
                untagged.append(f"{name}: {pitfall[:60]}")
            unknown += [f"{name}.{t}" for t in tags if t != "*" and t not in columns]
    assert untagged == [], f"{len(untagged)} untagged pitfalls, e.g. {untagged[:5]}"
    assert unknown == []


# --- P14.23: store install pitfalls match the data the connectors build ------------------------------------


async def test_store_install_pitfalls_match_the_built_data(data_dir: Path) -> None:
    """ZZ is Google Play's unknown-country code: App Store Analytics Reports drop lines below Apple's
    threshold and never fold them into ZZ, so no store_installs_daily pitfall may attribute ZZ to App Store
    Connect. The App Store rows set first_time_installs only on First-time download lines, the demo-only
    streams are marked demo/, and vendor_charts tells an agent to select measures by measure_name (P14.23)."""
    import tests.scenarios.test_scn_connect_source_fixture as scn
    from mia.connectors.app_store_connect import AppStoreConnectConnector
    from mia.connectors.app_store_connect import fake as asc_fake
    from mia.connectors.base import make_client
    from mia.connectors.google_play import GooglePlayConnector
    from mia.connectors.google_play import fake as play_fake
    from mia.state.projects import ProjectSnapshot
    from tests._versions_oracle import rebuild_checked

    writer = LakeWriter(data_dir / "lake", clock=scn.Clock())
    key = asc_fake.docs_key()
    asc_api = asc_fake.FakeAppStoreConnectApi(team=asc_fake.docs_sample(), public_key=key.public_key())
    asc = AppStoreConnectConnector(asc_fake.docs_credential(key), transport=asc_api, now=lambda: scn.ASC_NOW)
    await asc.pull_analytics_to_lake(make_client(asc.egress_domains, asc_api), writer, scn.MAGIC_WEATHER)
    play_key = play_fake.docs_key()
    developer = play_fake.docs_sample()
    developer.put(  # Play's country file carries its unknown-country line as ZZ
        f"stats/installs/installs_{scn.SKY_PKG}_202601_country.csv",
        play_fake.utf16(play_fake.csv_text(play_fake.INSTALLS_COLUMNS, [
            play_fake.installs_line("2026-01-05", scn.SKY_PKG, "GB", "3", "3"),
            play_fake.installs_line("2026-01-05", scn.SKY_PKG, "ZZ", "2", "2"),
        ])),
    )  # fmt: skip
    play_api = play_fake.FakeGooglePlayApi(developer=developer, public_key=play_key.public_key())
    play = GooglePlayConnector(play_fake.docs_credential(play_key), now=lambda: scn.PLAY_NOW)
    await play.pull_bucket_to_lake(make_client(play.egress_domains, play_api), writer)
    snapshot = ProjectSnapshot(
        projects=scn.RC_SNAPSHOT.projects,
        connections=scn.ASC_SNAPSHOT.connections + scn.PLAY_SNAPSHOT.connections,
        bindings=scn.ASC_SNAPSHOT.bindings + scn.PLAY_SNAPSHOT.bindings,
    )
    target = data_dir / "mia.duckdb"
    catalog = load_catalog(catalog_dir())
    rebuild_checked(data_dir / "lake", target, load_models(models_dir()), catalog, snapshot)
    with duckdb.connect(str(target), read_only=True) as conn:
        assert rows(conn, "SELECT source, count(*) FROM core.store_installs_daily GROUP BY 1 ORDER BY 1") == [
            ("app_store_connect", 5),
            ("google_play", 5),
        ]
        assert rows(conn, "SELECT DISTINCT source FROM core.store_installs_daily WHERE country = 'ZZ'") == [
            ("google_play",)
        ]
        # App Store rows: each count is set only on its own download type's lines
        assert rows(
            conn,
            "SELECT download_type, count(first_time_installs), count(redownloads) "
            "FROM core.store_installs_daily"
            " WHERE source = 'app_store_connect' GROUP BY 1 ORDER BY 1",
        ) == [("First-time download", 4, 0), ("Redownload", 0, 1)]
    for table in ("core.store_installs_daily", "hist.store_installs_daily_versions"):
        pitfalls = catalog[table].pitfalls
        zz = [p for p in pitfalls if "ZZ" in p]
        assert zz, table
        assert all("Google Play" in p and "folds" not in p for p in zz), zz
        assert any("First-time download" in p and "Redownload" in p for p in pitfalls), table
        assert any("core.store_sales" in p for p in pitfalls), table
        assert any("line_number" in p and "demo" in p for p in pitfalls), table
        assert all("day file" not in p for p in pitfalls), table
        assert all(not s.startswith(("app_store_connect/installs_daily", "google_play/installs_daily"))
                   for s in catalog[table].sources), table  # fmt: skip
    for table in ("core.vendor_charts", "hist.vendor_charts_versions"):
        assert any("measure_name" in p and "measure_index" in p for p in catalog[table].pitfalls), table


def test_ga4_source_tz_explains_the_inverted_etc_gmt_sign() -> None:
    """P14.23: GA4 states the property's zone verbatim (V-03), e.g. Etc/GMT-3, which is UTC+03:00 under the
    POSIX sign rule; the catalog says so, so an agent never reads it as UTC-3."""
    from mia.warehouse.raw_catalog import PROVENANCE

    catalog = load_catalog(catalog_dir())
    for table in ("core.ga4_report_rows", "hist.ga4_report_rows_versions"):
        assert any("Etc/GMT" in p and "UTC+" in p for p in catalog[table].pitfalls), table
        (tz,) = [c for c in catalog[table].columns if c.name == "source_tz"]
        assert "Etc/GMT-3" in tz.description, table
        assert "UTC+03:00" in tz.description, table
    assert "UTC+03:00" in PROVENANCE["source_tz"]


# --- P15.14: an open validity end is 'infinity', never NULL -------------------------------------------------


def test_every_validity_interval_documents_its_open_end() -> None:
    """P15.14 regression: agents filtered `valid_to IS NULL` for the current version and concluded that
    hist.product_prices had no open row (the open end is 'infinity'), and on a fact versions table the same
    filter selects versions that never won. sql_query's footer quotes the pitfalls tagged with a referenced
    column (ADR-0042), so every table with a valid_to column carries a pitfall tagged `valid_to` (or always)
    stating the convention, and its valid_to description says so too. A new hist table cannot ship without
    it."""
    catalog = load_catalog(catalog_dir())
    with_interval = {n: d for n, d in catalog.datasets.items() if d.column("valid_to") is not None}
    assert {"hist.product_prices", "hist.offerings", "hist.store_sales_versions"} <= set(with_interval)
    missing, undescribed, versions_missing = [], [], []
    for name, dataset in sorted(with_interval.items()):
        tagged = [p for p in dataset.pitfalls if {"valid_to", "*"} & set(dataset.tags_of(p))]
        stated = [p for p in tagged if "valid_to = 'infinity'" in p and "never NULL" in p]
        if not stated:
            missing.append(name)
        never_won = "valid_to IS NULL selects versions that never won"
        if name.endswith("_versions") and not any(never_won in p for p in stated):
            versions_missing.append(name)
        description = dataset.column("valid_to").description  # type: ignore[union-attr]
        if "'infinity'" not in description or "never NULL" not in description:
            undescribed.append(name)
    assert missing == [], f"tables without the open-end pitfall: {missing}"
    assert versions_missing == [], f"versions tables without the never-won warning: {versions_missing}"
    assert undescribed == [], f"valid_to descriptions without the convention: {undescribed}"
