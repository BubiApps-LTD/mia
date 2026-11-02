# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.09: personal data erasure, ``mia purge --user-key`` (V-01 exception).

The ``erasure:test`` gate runs the full scenario against ``mia.lake.erasure.make_store``; these tests pin
the parts: identity links decide which ids are erased, the lake index follows erasure rewrites through
compaction and retention, the writer never ingests a suppressed id again (exact ids only, V-07), text is
scrubbed by whole ids, files a compaction replaced go too, and the command line reports counts only.
"""

import io
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mia.cli import main
from mia.lake import LakeIndex, LakeWriter, PullMeta
from mia.lake.compaction import Compactor, apply_retention
from mia.lake.erasure import SCRUBBED, erase_lake, linked_ids, make_store, scrub_text
from mia.lake.suppression import add_suppression, id_hash, load_suppression, matching_rows
from tests.gates.test_erasure import ALICE, ALICE_DEVICE_ONLY, BOB


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


_FIELDS: "list[pa.Field[Any]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("user_id", pa.string()),
    pa.field("aliases", pa.list_(pa.string())),
    pa.field("device", pa.struct([pa.field("idfv", pa.string())])),
    pa.field("payload", pa.string()),
]
SCHEMA = pa.schema(_FIELDS)


def _rows(*specs: tuple[str | None, list[str], str | None, str]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(
        [
            {"source_date": date(2026, 1, 5), "user_id": u, "aliases": a, "device": {"idfv": d}, "payload": p}
            for u, a, d, p in specs
        ],
        schema=SCHEMA,
    )


def _write(lake: Path, clock: Clock, batch: pa.RecordBatch, account: str = "acc") -> None:
    meta = PullMeta(source="demo", stream="events", account_id=account)
    LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, [batch])


def _values(lake: Path) -> list[dict[str, Any]]:
    return [r for f in LakeIndex.read(lake).live_files() for r in pq.read_table(f.absolute(lake)).to_pylist()]


def test_rows_match_exact_ids_at_any_depth_never_similar_ones() -> None:
    batch = _rows(
        ("u-1", [], None, "a"),
        (None, ["x", "u-1"], None, "b"),  # in a list
        (None, [], "u-1", "c"),  # in a struct
        (None, [], None, '{"app_user_id": "u-1"}'),  # inside a raw JSON payload
        ("U-1", ["u-10"], "u-1 ", "u-1x"),  # look-alikes: another case, longer, padded
    )
    assert matching_rows(batch, {"u-1"}) == {0, 1, 2, 3}


def test_the_writer_never_ingests_a_suppressed_id_again(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(tmp_path, {id_hash("u-1")})
    batch = _rows(("u-1", [], None, "gone"), (None, [], "u-1", "gone too"), ("U-1", [], None, "kept"))
    _write(lake, clock, batch)
    assert [r["payload"] for r in _values(lake)] == ["kept"]
    record = LakeIndex.read(lake).pulls[-1]
    assert record.rows == 1
    # the content hash is that of the delivered batches: the same delivery again is ``unchanged``
    _write(lake, clock, batch)
    assert LakeIndex.read(lake).pulls[-1].status == "unchanged"
    assert load_suppression(tmp_path) == {id_hash("u-1")}


def test_the_index_follows_an_erasure_through_compaction_and_retention(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    _write(lake, clock, _rows(("u-1", [], None, "purchase-1"), ("u-2", [], None, "p2")))
    _write(lake, clock, _rows(("u-3", [], None, "p3")), account="acc")
    first = LakeIndex.read(lake).pulls[0]
    # compaction merges both pulls of the closed month into one file, keeping the replaced files on disk
    Compactor(lake, clock=Clock(datetime(2026, 4, 1, tzinfo=UTC))).compact()
    replaced = [lake / p for p in LakeIndex.read(lake).superseded()]
    assert all(p.exists() for p in replaced)

    erased = erase_lake(lake, {"u-1"}, setting="test", always_record=True, clock=clock)
    assert erased.record is not None
    assert erased.record.rows == 1
    assert len(erased.record.rewrites) == 1
    # the replaced pull file that still held u-1 is deleted; the other replaced file stays for release
    assert erased.record.deleted == (first.files[0].path,)
    assert {p.relative_to(lake).as_posix() for p in replaced if p.exists()} == {
        p.relative_to(lake).as_posix() for p in replaced
    } - {first.files[0].path}
    assert {"purchase-1", "u-1"} <= erased.texts  # the ids and the values only erased rows held
    index = LakeIndex.read(lake)
    assert sorted(r["payload"] for r in _values(lake)) == ["p2", "p3"]
    assert first.pull_id in index.lost_rows()
    assert index.live_compactions()[0].file.path.split("/")[-1].startswith("erase=")
    assert all(
        p.suffix != ".parquet" or "u-1" not in str(pq.read_table(p).to_pylist()) for p in lake.rglob("*")
    )

    # a later compaction and retention work on the erasure file like on any other file
    _write(lake, clock, _rows(("u-4", [], None, "p4")))
    Compactor(lake, clock=Clock(datetime(2026, 4, 2, tzinfo=UTC))).compact()
    assert sorted(r["payload"] for r in _values(lake)) == ["p2", "p3", "p4"]
    apply_retention(
        lake, [("demo", "events")], 1, setting="test", clock=lambda: datetime(2026, 6, 1, tzinfo=UTC)
    )
    assert _values(lake) == []


def test_text_is_scrubbed_by_whole_ids_and_suppressed_words() -> None:
    text = "pull ok for dev-1, user user-alice2 and DEV-1; later dev-9."
    clean = scrub_text(text, {"dev-1"}, {id_hash("dev-9")})
    assert clean == f"pull ok for {SCRUBBED}, user user-alice2 and DEV-1; later {SCRUBBED}"


def test_saved_proposal_evidence_and_rationale_are_scrubbed_as_valid_json(tmp_path: Path) -> None:
    """P9 review r1: the saved write proposals are an erasure surface (V-01 exception)."""
    from sqlalchemy import select

    from mia.lake.erasure import scrub_surfaces
    from mia.state import open_state, state_path
    from mia.state.schema import action_proposals

    store = make_store(tmp_path)
    store.remember("evidence", "device dev-alice-phone and dev-bob")
    engine = open_state(state_path(tmp_path))
    try:
        assert scrub_surfaces(tmp_path, engine, {"dev-alice-phone"}, ()) >= 1
        with engine.connect() as conn:
            ((rationale, evidence),) = conn.execute(
                select(action_proposals.c.rationale, action_proposals.c.evidence)
            ).fetchall()
        assert rationale == f"why: device {SCRUBBED} and dev-bob"
        assert json.loads(evidence)[0]["rows"] == [[f"device {SCRUBBED} and dev-bob"]]
        assert scrub_surfaces(tmp_path, engine, {"dev-alice-phone"}, ()) == 0
    finally:
        engine.dispose()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    store = make_store(tmp_path)
    store.link("user-alice", "dev-alice-tablet")
    store.ingest([ALICE, ALICE_DEVICE_ONLY, BOB])
    return tmp_path


def test_identity_links_decide_which_ids_are_erased(tmp_path: Path, folder: Path) -> None:
    warehouse = folder / "mia.duckdb"
    # the AppsFlyer row pairs user-alice with its device; the RevenueCat attribute with the tablet
    assert linked_ids(warehouse, {"user-alice"}) == {"user-alice", "dev-alice-phone", "dev-alice-tablet"}
    assert linked_ids(warehouse, {"user-bob"}) == {"user-bob", "dev-bob"}
    unlinked = make_store(tmp_path / "other")
    unlinked.ingest([ALICE, ALICE_DEVICE_ONLY])
    # without a source-reported link the tablet is somebody else (no co-location or similarity, V-07)
    assert linked_ids(tmp_path / "other" / "mia.duckdb", {"user-alice"}) == {"user-alice", "dev-alice-phone"}


def test_mia_purge_reports_counts_only_and_logs_one_erasure(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("user-alice\n"))
    assert main(["purge", "--data-dir", str(folder), "--user-key", "-"]) == 0
    out = capsys.readouterr().out
    assert "alice" not in out
    assert "ids erased (the user key and its linked ids): 3" in out
    assert "lake rows erased: 3" in out
    with duckdb.connect(str(folder / "mia.duckdb"), read_only=True) as conn:
        log = conn.execute(
            "SELECT reason, setting, months_kept, source, months, row_count FROM meta.retention_log"
        ).fetchall()
        installs = conn.execute("SELECT customer_user_id, appsflyer_id FROM core.mmp_installs").fetchall()
    assert log == [("erasure", "mia purge --user-key", None, None, ["2026-01"], 3)]
    assert installs == [("user-bob", "dev-bob")]
    # one generation is left, built after the erasure
    assert len(list((folder / "published").iterdir())) == 1
    assert "alice" not in json.dumps(sorted(load_suppression(folder)))

    # a key nobody has is still logged, with nothing erased
    assert main(["purge", "--data-dir", str(folder), "--user-key", "user-nobody"]) == 0
    with duckdb.connect(str(folder / "mia.duckdb"), read_only=True) as conn:
        rows = conn.execute("SELECT row_count FROM meta.retention_log ORDER BY deleted_at").fetchall()
    assert rows == [(3,), (0,)]


# --- P7 review rx: personal id fields only, JSON payloads, anchor expansion, a stopped service -----------

_ATTR_FIELDS: "list[pa.Field[Any]]" = [
    pa.field("source_date", pa.date32(), nullable=False),
    pa.field("user_id", pa.string()),
    pa.field("campaign_id", pa.string()),
    pa.field("country", pa.string()),
    pa.field("name", pa.string()),
    pa.field("value", pa.string()),
    pa.field("params", pa.list_(pa.struct([pa.field("key", pa.string()), pa.field("value", pa.string())]))),
    pa.field("extra_columns", pa.string()),
]
ATTR_SCHEMA = pa.schema(_ATTR_FIELDS)


def _attr_rows(*rows: dict[str, Any]) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(
        [{"source_date": date(2026, 1, 5), **r} for r in rows], schema=ATTR_SCHEMA
    )


def test_only_personal_id_fields_match_never_an_equal_value_elsewhere() -> None:
    """P7-RX-1: an id equal to a campaign id, a country or a custom attribute is not that person's row."""
    batch = _attr_rows(
        {"user_id": "123"},  # 0: the person's own id column
        {"campaign_id": "123", "country": "123"},  # 1: other columns with the same value
        {"name": "$idfv", "value": "123"},  # 2: an id attribute (a name/value pair)
        {"name": "$campaign", "value": "123"},  # 3: a non-id attribute with the same value
        {"params": [{"key": "user_id", "value": "123"}]},  # 4: an id parameter
        {"params": [{"key": "level", "value": "123"}]},  # 5: a non-id parameter
        {"extra_columns": '{"Customer User ID": 123}'},  # 6: an id key in a raw JSON payload, as a number
        {"extra_columns": '{"campaign_id": "123", "note": ["123"]}'},  # 7: non-id keys of a payload
        {"extra_columns": '{"$idfv": {"value": "123"}}'},  # 8: a RevenueCat attribute object
    )
    assert matching_rows(batch, {"123"}) == {0, 2, 4, 6, 8}


def test_a_suppressed_id_inside_a_json_payload_is_recognised(tmp_path: Path) -> None:
    """P7-RX-2: the writer and ``recover_ids`` find a suppressed id inside a JSON string value."""
    from mia.lake.erasure import recover_ids
    from mia.lake.suppression import drop_suppressed

    batch = _attr_rows(
        {"extra_columns": '{"external_user_id": "alice"}'},
        {"extra_columns": '{"note": "alice"}'},  # not an id field: kept
        {"campaign_id": "alice"},  # not an id field: kept
        {"user_id": "bob"},
    )
    hashes = {id_hash("alice")}
    assert drop_suppressed(batch, hashes).to_pylist() == batch.to_pylist()[1:]

    lake = tmp_path / "lake"
    meta = PullMeta(source="demo", stream="attrs", account_id="acc")
    LakeWriter(lake, clock=Clock(datetime(2026, 2, 1, tzinfo=UTC))).write_pull(meta, ATTR_SCHEMA, [batch])
    assert recover_ids(lake, hashes) == {"alice"}


def _af_rows(*rows: dict[str, Any]) -> list[dict[str, Any]]:
    from mia.connectors.appsflyer.reports import RAW_SCHEMA

    t0 = datetime(2026, 1, 5, 10, tzinfo=UTC)
    base = {"source_date": date(2026, 1, 5), "source_tz": "UTC", "app_id": "id1500000001",
            "report": "installs_report", "install_time": t0, "event_time": t0, "platform": "ios"}  # fmt: skip
    return [{f.name: {**base, **r}.get(f.name) for f in RAW_SCHEMA} for r in rows]


def _raw_pull(folder: Path, clock: Clock, source: str, stream: str, account: str, rows: list[Any]) -> None:
    from mia.connectors.appsflyer.reports import RAW_SCHEMA
    from mia.connectors.revenuecat.connector import SCHEMAS

    schema = RAW_SCHEMA if source == "appsflyer" else SCHEMAS[stream]
    meta = PullMeta(source=source, stream=stream, account_id=account, api_version="v1",
                    window_start=date(2026, 1, 5), window_end=date(2026, 1, 5))  # fmt: skip
    batch = pa.RecordBatch.from_pylist(rows, schema=schema)
    LakeWriter(folder / "lake", clock=clock).write_pull(meta, schema, [batch])


def _lake_text(folder: Path) -> str:
    return json.dumps(_values(folder / "lake"), default=str)


def test_a_purge_keeps_other_peoples_rows_that_share_a_non_personal_value(tmp_path: Path) -> None:
    """P7-RX-1 end to end: Bob's install whose campaign equals Alice's user key survives her purge and
    a re-pull of it is not dropped by the suppression list."""
    from mia.lake.erasure import purge_user
    from mia.lake.suppression import drop_suppressed
    from tests.gates.test_erasure import Record

    store = make_store(tmp_path)
    store.ingest([Record("123", "dev-alice", "ALICE-1"), Record("user-bob", "dev-bob", "123")])
    purge_user(tmp_path, "123")
    rows = [(r["customer_user_id"], r["campaign"]) for r in _values(tmp_path / "lake")]
    assert rows == [("user-bob", "123")]
    with duckdb.connect(str(tmp_path / "mia.duckdb"), read_only=True) as conn:
        installs = conn.execute("SELECT customer_user_id, campaign FROM core.mmp_installs").fetchall()
    assert installs == [("user-bob", "123")]

    from mia.connectors.appsflyer.reports import RAW_SCHEMA

    again = pa.RecordBatch.from_pylist(
        _af_rows({"appsflyer_id": "dev-bob", "customer_user_id": "user-bob", "campaign": "123"}),
        schema=RAW_SCHEMA,
    )
    assert drop_suppressed(again, load_suppression(tmp_path)).num_rows == 1


def test_the_other_ids_of_a_record_found_through_a_linked_id_are_erased(tmp_path: Path) -> None:
    """P7-RX-3: RevenueCat reports alice with her AppsFlyer ID; AppsFlyer reports that ID with an IDFV and
    no customer user id. The IDFV is Alice's too: a row identified only by it is erased and suppressed."""
    from mia.lake.erasure import purge_user

    make_store(tmp_path)
    clock = Clock(datetime(2026, 1, 9, tzinfo=UTC))
    attribute = {"customer_id": "user-alice", "name": "$appsflyerId", "value": "af-alice",
                 "updated_at": datetime(2026, 1, 5, 10, tzinfo=UTC)}  # fmt: skip
    _raw_pull(tmp_path, clock, "revenuecat", "customer_attributes", "proj-erasure", [attribute])
    installs = _af_rows(
        {"appsflyer_id": "af-alice", "idfv": "idfv-alice", "campaign": "ALICE-AF"},
        {"idfv": "idfv-alice", "campaign": "ALICE-IDFV-ONLY"},  # identified only by the IDFV
        {"appsflyer_id": "af-bob", "customer_user_id": "user-bob", "idfv": "idfv-bob", "campaign": "BOB"},
    )
    _raw_pull(tmp_path, clock, "appsflyer", "installs", "id1500000001", installs)
    assert main(["rebuild-warehouse", "--data-dir", str(tmp_path)]) == 0
    assert linked_ids(tmp_path / "mia.duckdb", {"user-alice"}) == {"user-alice", "af-alice", "idfv-alice"}

    report = purge_user(tmp_path, "user-alice")
    assert report.ids == 3
    text = _lake_text(tmp_path)
    assert "alice" not in text.lower()
    assert "BOB" in text
    assert id_hash("idfv-alice") in load_suppression(tmp_path)


def test_a_purge_refuses_while_the_service_runs(folder: Path) -> None:
    """P7-RX-4: the MCP result pages and the log buffer of a running service are not on disk; a purge
    (and a restore, which erases again) refuses before anything changes while the service runs."""
    from fastapi.testclient import TestClient

    from mia.app import create_app
    from mia.backup import BackupError, create_backup, restore_backup
    from mia.lake.barrier import ServiceRunningError
    from mia.lake.erasure import purge_user, reapply_suppression

    archive = create_backup(folder, folder / "backups" / "before.tar").path
    before = _lake_text(folder)
    with TestClient(create_app(data_dir=folder)):
        with pytest.raises(ServiceRunningError, match="stop the MIA service"):
            purge_user(folder, "user-alice")
        assert load_suppression(folder) == frozenset()  # refused before anything changed
        with pytest.raises(BackupError, match="stop the MIA service"):
            restore_backup(folder, archive)
        add_suppression(folder, {id_hash("user-alice")})
        with pytest.raises(ServiceRunningError, match="stop the MIA service"):
            reapply_suppression(folder)
    assert _lake_text(folder) == before
    assert purge_user(folder, "user-alice").rows == 3  # the service is stopped: the purge runs
    restore_backup(folder, archive)  # the service is stopped: the restore runs and erases her again
    files = [pq.read_table(p).to_pylist() for p in (folder / "lake").rglob("*.parquet")]
    assert "alice" not in json.dumps(files, default=str)
