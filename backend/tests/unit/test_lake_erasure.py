# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P7.09: personal data erasure, ``mia purge --user-key`` (V-01 exception).

The ``erasure:test`` gate runs the full scenario against ``mia.lake.erasure.make_store``; these tests pin
the parts: identity links decide which ids are erased, the lake index follows erasure rewrites through
compaction and retention, the writer never ingests a suppressed id again (exact ids only, V-07), text is
scrubbed by whole ids, files a compaction replaced go too, and the command line reports counts only.
"""

import io
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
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
from mia.lake.suppression import add_suppression, erasure_lock, id_hash, load_suppression, matching_rows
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


def test_a_hash_only_erasure_keeps_unrelated_mcp_audit_arguments_valid_json(tmp_path: Path) -> None:
    """P17 review r1 (R4-3): after a restart an owed id ``alice"`` is known only by its hash. The whole-id
    scan of the raw audit text matched it across the closing quote of an unrelated value ``"alice"`` and
    left invalid JSON. The audit arguments are scrubbed inside the parsed JSON, as the proposals are."""
    from sqlalchemy import select

    from mia.lake.erasure import scrub_surfaces
    from mia.mcp.audit import AuditLog
    from mia.state import open_state, state_path
    from mia.state.schema import mcp_calls

    engine = open_state(state_path(tmp_path))
    try:
        audit = AuditLog(engine)
        audit.record(tool="project_overview", arguments={"project": "alice"}, token_id=None, duration_ms=1)
        audit.record(tool="person_lookup", arguments={"user": 'alice"'}, token_id=None, duration_ms=1)
        scrub_surfaces(tmp_path, engine, (), (), whole={id_hash('alice"')})
        with engine.connect() as conn:
            rows = [r[0] for r in conn.execute(select(mcp_calls.c.arguments).order_by(mcp_calls.c.call_id))]
        assert [json.loads(r) for r in rows] == [{"project": "alice"}, {"user": SCRUBBED}]
    finally:
        engine.dispose()


def test_an_erased_numeric_id_in_saved_proposal_evidence_is_scrubbed(tmp_path: Path) -> None:
    """P9.15: ``_cell`` keeps int and float evidence cells as JSON numbers; an erased numeric id goes too."""
    from sqlalchemy import select, update

    from mia.lake.erasure import scrub_surfaces
    from mia.state import open_state, state_path
    from mia.state.schema import action_proposals

    store = make_store(tmp_path)
    store.remember("evidence", "placeholder")
    snapshot = [
        {
            "label": "evidence",
            "sql": "SELECT 1",
            "columns": ["user_id", "other", "flag", "spend", "hashed"],
            "rows": [[48213907, 48213, True, 1.5, 77001.0], [5, 48213907.0, False, None, 9]],
        }
    ]
    engine = open_state(state_path(tmp_path))
    try:
        with engine.begin() as conn:
            conn.execute(update(action_proposals).values(evidence=json.dumps(snapshot)))
        assert scrub_surfaces(tmp_path, engine, {"48213907"}, {id_hash("77001")}) >= 1
        with engine.connect() as conn:
            ((evidence,),) = conn.execute(select(action_proposals.c.evidence)).fetchall()
        assert "48213907" not in evidence
        assert "77001" not in evidence
        assert json.loads(evidence)[0]["rows"] == [
            [SCRUBBED, 48213, True, 1.5, SCRUBBED],
            [5, SCRUBBED, False, None, 9],
        ]
        assert scrub_surfaces(tmp_path, engine, {"48213907"}, {id_hash("77001")}) == 0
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


def test_an_escaped_suppressed_id_in_a_json_payload_is_dropped_and_the_pull_commits(tmp_path: Path) -> None:
    """P17.39 (P17 review r3): JSON may spell a plain id with ``\\uXXXX`` escapes. The staged-id check
    parses the payload and sees the suppressed id, so the drop must see it too, or every retry of the pull
    raises ``SuppressedMeanwhileError`` and it never commits."""
    escaped = '{"user_id": "ali\\u0063e"}'  # "alice" as JSON text without the plain word in it
    assert json.loads(escaped) == {"user_id": "alice"}
    batch = _rows((None, [], None, escaped), (None, [], None, '{"user_id": "bob"}'))
    assert matching_rows(batch, {"alice"}) == {0}

    lake = tmp_path / "lake"
    add_suppression(tmp_path, {id_hash("alice")})
    _write(lake, Clock(datetime(2026, 2, 1, tzinfo=UTC)), batch)
    assert [r["payload"] for r in _values(lake)] == ['{"user_id": "bob"}']
    assert LakeIndex.read(lake).pulls[-1].rows == 1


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


# --- P7 review rx2: inside a personal id object only the id value is an id, never its metadata ------------


def _transaction(**values: Any) -> dict[str, Any]:
    base = {"source_date": date(2026, 1, 5), "source_tz": "UTC", "store_transaction_id": "GPA.0001",
            "export_file": "transactions_2026-01-05.csv.gz"}  # fmt: skip
    return {**base, **values}


def test_a_timestamp_beside_an_id_in_a_subscriber_attribute_is_not_an_id() -> None:
    """P7-RX-NEW-1: Bob's RevenueCat transaction carries its ``$idfv`` attribute's ``updated_at_ms``; erasing
    the user key ``1762000000000`` (another person) neither matches nor suppresses the transaction."""
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake.suppression import drop_suppressed, hashed_values

    bob = _transaction(
        rc_original_app_user_id="user-bob",
        rc_last_seen_app_user_id_alias="user-bob",
        reserved_subscriber_attributes='{"$idfv":{"value":"bob-device","updated_at_ms":1762000000000}}',
    )
    batch = pa.RecordBatch.from_pylist([bob], schema=TRANSACTIONS_SCHEMA)
    assert matching_rows(batch, {"1762000000000"}) == set()
    assert hashed_values(batch, {id_hash("1762000000000")}) == set()
    assert drop_suppressed(batch, {id_hash("1762000000000")}).num_rows == 1
    # the attribute's value is Bob's IDFV: still an id
    assert matching_rows(batch, {"bob-device"}) == {0}
    assert drop_suppressed(batch, {id_hash("bob-device")}).num_rows == 0


def test_inside_a_personal_id_object_only_the_id_value_matches() -> None:
    """The class of P7-RX-NEW-1: under a personal id key the id is the scalar itself, a list element, or
    the ``value`` (``id``, a typed ``string_value``/``int_value``) of an object; sibling metadata
    (timestamps, flags, sources, nested objects) is never an id, as text or as a JSON number."""
    batch = _attr_rows(
        {"extra_columns": '{"$idfv": {"value": "dev-1", "updated_at_ms": 123}}'},  # 0
        {"extra_columns": '{"$email": {"value": "a@b.c", "updated_at_ms": "123", "set": true, "by": "123"}}'},
        {"extra_columns": '{"user_id": 123}'},  # 2: a scalar directly under the key, as a number
        {"extra_columns": '{"aliases": ["123", "x"]}'},  # 3: an element of an id list
        {"extra_columns": '{"aliases": [{"value": "x", "updated_at_ms": 123}]}'},  # 4: metadata in a list
        {"extra_columns": '{"aliases": [{"value": 123, "updated_at_ms": 5}]}'},  # 5: an id object in a list
        {"extra_columns": '{"key": "user_id", "value": {"string_value": "123", "set_timestamp_micros": 7}}'},
        {"extra_columns": '{"key": "user_id", "value": {"string_value": "x", "set_timestamp_micros": 123}}'},
        {"extra_columns": '{"device_id": {"id": "123", "first_seen_ms": 9}}'},  # 8: an id object's ``id``
        {"extra_columns": '{"device_id": {"id": "x", "first_seen_ms": 123}}'},  # 9
        {"extra_columns": '{"$idfa": {"value": "x", "meta": {"value": "123"}}}'},  # 10: a nested sibling
        {"extra_columns": '{"$idfv": {"value": "x", "customer_user_id": "123"}}'},  # 11: an id by its name
        {"extra_columns": '{"$idfv": "{\\"value\\": \\"x\\", \\"updated_at_ms\\": 123}"}'},  # 12: JSON text
    )
    assert matching_rows(batch, {"123"}) == {2, 3, 5, 6, 8, 11}
    assert matching_rows(batch, {"dev-1"}) == {0}
    assert matching_rows(batch, {"a@b.c"}) == {1}
    assert matching_rows(batch, {"5", "7", "9"}) == set()


def test_inside_a_personal_id_struct_or_map_only_the_id_value_matches() -> None:
    """The same rule for Arrow structs and maps: a struct column named by a personal id, a map of attribute
    objects, a map of ids by platform."""
    attribute = pa.struct([pa.field("value", pa.string()), pa.field("updated_at", pa.string())])
    schema = pa.schema(
        [
            pa.field("device_id", pa.struct([pa.field("id", pa.string()), pa.field("source", pa.string())])),
            pa.field("attributes", pa.map_(pa.string(), attribute)),
            pa.field("user_ids", pa.map_(pa.string(), pa.string())),
        ]
    )
    batch = pa.RecordBatch.from_pylist(
        [
            {"device_id": {"id": "123", "source": "x"}},  # 0
            {"device_id": {"id": "x", "source": "123"}},  # 1: a sibling of the id
            {"attributes": [("$idfv", {"value": "123", "updated_at": "x"})]},  # 2
            {"attributes": [("$idfv", {"value": "x", "updated_at": "123"})]},  # 3: the attribute's metadata
            {"attributes": [("$campaign", {"value": "123", "updated_at": "x"})]},  # 4: not an id attribute
            {"user_ids": [("ios", "123")]},  # 5: a map named by a personal id: its values
            {"user_ids": [("123", "x")]},  # 6: its keys are labels
        ],
        schema=schema,
    )
    assert matching_rows(batch, {"123"}) == {0, 2, 5}


def test_ga4_export_ids_match_and_their_metadata_does_not() -> None:
    """The BigQuery GA4 export: ``user_id``, ``user_pseudo_id``, ``device.advertising_id`` and a ``user_id``
    event parameter's ``string_value`` are ids; other parameters, user properties and the app id are not."""
    from mia.connectors.bigquery_bridge.events import EXPORT_COLUMNS

    schema = pa.schema(EXPORT_COLUMNS)

    def event(**values: Any) -> dict[str, Any]:
        return {f.name: values.get(f.name) for f in schema}

    def param(key: str, text: str) -> dict[str, Any]:
        return {"key": key, "value": {"string_value": text}}

    batch = pa.RecordBatch.from_pylist(
        [
            event(user_id="123"),  # 0
            event(user_pseudo_id="123"),  # 1
            event(device={"advertising_id": "123", "category": "mobile"}),  # 2
            event(device={"category": "123"}),  # 3
            event(event_params=[param("user_id", "123")]),  # 4
            event(event_params=[param("level", "123")]),  # 5
            event(user_properties=[{"key": "plan", "value": {"string_value": "123"}}]),  # 6
            event(app_info={"id": "123"}),  # 7: the app's id, not a person's
        ],
        schema=schema,
    )
    assert matching_rows(batch, {"123"}) == {0, 1, 2, 4}


def test_integer_ids_in_the_ga4_export_match_and_integer_metadata_does_not() -> None:
    """P7.17: an id sent as a number (a ``user_id`` event parameter's or user property's ``int_value``, an
    integer id column) matches as its decimal text; integer metadata beside it (``set_timestamp_micros``,
    ``event_timestamp``, another parameter's ``int_value``) never does."""
    from mia.connectors.bigquery_bridge.events import EXPORT_COLUMNS
    from mia.lake.suppression import drop_suppressed, hashed_values

    schema = pa.schema(EXPORT_COLUMNS)

    def event(**values: Any) -> dict[str, Any]:
        return {f.name: values.get(f.name) for f in schema}

    def number(key: str, value: int, **extra: int) -> dict[str, Any]:
        return {"key": key, "value": {"int_value": value, **extra}}

    batch = pa.RecordBatch.from_pylist(
        [
            event(event_params=[number("user_id", 123)]),  # 0
            event(event_params=[number("level", 123)]),  # 1: not an id parameter
            event(user_properties=[number("customer_user_id", 123, set_timestamp_micros=7)]),  # 2
            event(user_properties=[number("customer_user_id", 7, set_timestamp_micros=123)]),  # 3: metadata
            event(user_properties=[number("plan", 123)]),  # 4
            event(event_timestamp=123, event_bundle_sequence_id=123),  # 5: integer columns, not ids
        ],
        schema=schema,
    )
    assert matching_rows(batch, {"123"}) == {0, 2}
    assert matching_rows(batch, {"7"}) == {3}
    assert hashed_values(batch, {id_hash("123")}) == {"123"}
    assert drop_suppressed(batch, {id_hash("123")}).num_rows == 4

    # an integer id column (a numeric user id) matches the same way; its integer siblings do not
    ids = pa.RecordBatch.from_pylist(
        [{"user_id": 42, "level": 9}, {"user_id": 9, "level": 42}, {"user_id": None, "level": 42}],
        schema=pa.schema([pa.field("user_id", pa.int64()), pa.field("level", pa.uint32())]),
    )
    assert matching_rows(ids, {"42"}) == {0}
    assert hashed_values(ids, {id_hash("42"), id_hash("9")}) == {"42", "9"}


def _erase_beside(lake: Path, clock: Clock, wait: threading.Event) -> threading.Thread:
    """``person_purge`` in another thread: under the erasure lock it reads the identity links the lake
    holds (here: the aliases a row of u-1 reports), adds the ids to the list and then erases the lake."""

    def run() -> None:
        with erasure_lock(lake.parent):
            wait.set()
            rows = _values(lake)
            ids = {"u-1"} | {a for r in rows if r["user_id"] == "u-1" for a in r["aliases"]}
            add_suppression(lake.parent, {id_hash(i) for i in ids}, held=True)
        erase_lake(lake, ids, setting="test", always_record=True, clock=clock)

    return threading.Thread(target=run, daemon=True)


def test_a_pull_running_during_an_erasure_never_brings_the_person_back(tmp_path: Path) -> None:
    # P17 review r1: the pull read the suppression list before the erasure added the person, and its scan of
    # the lake ran before the pull committed. P17 review r2: the erasure waits for the running pull, so its
    # scan sees the pull's rows and the list the pull reads is the erasure's.
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    entered = threading.Event()
    eraser = _erase_beside(lake, clock, entered)

    def delivery() -> Any:
        yield _rows(("u-1", [], None, "erased"), ("u-2", [], None, "kept"))
        eraser.start()  # person_purge confirmed while the pull runs
        assert not entered.wait(0.5), "the erasure scanned the lake while a pull was still running"

    meta = PullMeta(source="demo", stream="events", account_id="acc")
    LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, delivery())
    eraser.join(30)
    assert not eraser.is_alive()
    assert [r["payload"] for r in _values(lake)] == ["kept"]


def test_an_alias_first_reported_by_a_running_pull_is_erased_too(tmp_path: Path) -> None:
    # P17 review r2: the running pull is the first to report that alias-1 is u-1's alias, and it delivers an
    # event that carries alias-1 alone. The erasure's identity step must see that link: dropping only the
    # rows of u-1 would keep the alias's event and lose the link that finds it.
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    entered = threading.Event()
    eraser = _erase_beside(lake, clock, entered)

    def delivery() -> Any:
        yield _rows(("u-1", ["alias-1"], None, "link"), ("alias-1", [], None, "alias event"))
        eraser.start()
        entered.wait(0.5)
        yield _rows(("u-2", [], None, "kept"))

    meta = PullMeta(source="demo", stream="events", account_id="acc")
    LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, delivery())
    eraser.join(30)
    assert not eraser.is_alive()
    assert [r["payload"] for r in _values(lake)] == ["kept"]
    assert load_suppression(tmp_path) == {id_hash("u-1"), id_hash("alias-1")}
    # a re-pull of the same window does not bring the alias's event back
    LakeWriter(lake, clock=clock).write_pull(
        meta, SCHEMA, [_rows(("alias-1", [], None, "alias event"), ("u-2", [], None, "kept"))]
    )
    assert sorted(r["payload"] for r in _values(lake)) == ["kept", "kept"]


# --- P17 review R0-2: a link a pull is the first to report after the erasure ------------------------------
#
# A connector downloads and parses a whole file before it calls write_pull. When the erasure's link scan
# ran before that (an offline ``mia purge`` before the pull, or an erasure confirmed while the file
# downloaded), the scan saw u-1 only. The writer drops the link row (it carries u-1) and must put the
# source-reported link's other ids on the list too, or a row that carries such an id alone survives.

_T0 = datetime(2026, 1, 5, 10, tzinfo=UTC)
_ZERO_IDFA = "00000000-0000-0000-0000-000000000000"


def _default(field: "pa.Field[Any]") -> Any:
    kind = field.type
    if pa.types.is_date(kind):
        return date(2026, 1, 5)
    if pa.types.is_timestamp(kind):
        return _T0
    if pa.types.is_integer(kind) or pa.types.is_decimal(kind):
        return 0
    if pa.types.is_boolean(kind):
        return False
    return "UTC" if field.name == "source_tz" else "x"


def _raw_batch(schema: pa.Schema, *rows: dict[str, Any]) -> pa.RecordBatch:
    """Rows of a connector's raw schema: the given values, a default in every other required column."""
    filled = [{f.name: r.get(f.name, None if f.nullable else _default(f)) for f in schema} for r in rows]
    return pa.RecordBatch.from_pylist(filled, schema=schema)


def _raw_write(
    lake: Path, clock: Clock, source: str, stream: str, schema: pa.Schema, *rows: dict[str, Any]
) -> None:
    meta = PullMeta(source=source, stream=stream, account_id="acc-1")
    LakeWriter(lake, clock=clock).write_pull(meta, schema, [_raw_batch(schema, *rows)])


def _kept(lake: Path, column: str) -> list[Any]:
    return sorted(r[column] for r in _values(lake) if r.get(column) is not None)


def test_an_alias_a_pull_is_the_first_to_report_after_the_erasure_is_erased_too(tmp_path: Path) -> None:
    # the referee's scenario: the erasure of u-1 ran while the webhook file downloaded (its link scan saw no
    # link to alias-1); the parsed file then reports the link and an event that carries alias-1 alone
    from mia.connectors.revenuecat.webhook import WEBHOOK_SCHEMA

    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    old = {"event_id": "ev-old", "app_user_id": "u-1", "original_app_user_id": "u-1", "aliases": ["u-1"]}
    _raw_write(lake, clock, "revenuecat", "webhook_events", WEBHOOK_SCHEMA, old)
    with erasure_lock(tmp_path):
        ids = {"u-1"}  # the link scan: the lake does not hold the u-1 -> alias-1 link yet
        add_suppression(tmp_path, {id_hash(i) for i in ids}, held=True)
    erase_lake(lake, ids, setting="test", always_record=True, clock=clock)
    _raw_write(
        lake, clock, "revenuecat", "webhook_events", WEBHOOK_SCHEMA,
        {"event_id": "ev-link", "app_user_id": "alias-1", "original_app_user_id": "u-1",
         "aliases": ["u-1", "alias-1"]},
        {"event_id": "ev-alias", "app_user_id": "alias-1", "aliases": ["alias-1"]},
        {"event_id": "ev-other", "app_user_id": "u-2", "original_app_user_id": "u-2", "aliases": ["u-2"]},
    )  # fmt: skip
    assert _kept(lake, "event_id") == ["ev-other"]
    assert load_suppression(tmp_path) == {id_hash("u-1"), id_hash("alias-1")}
    # a later pull that carries the alias alone drops it too
    _raw_write(lake, clock, "revenuecat", "webhook_events", WEBHOOK_SCHEMA,
               {"event_id": "ev-later", "app_user_id": "alias-1", "aliases": ["alias-1"]})  # fmt: skip
    assert _kept(lake, "event_id") == ["ev-other"]


def test_a_transfer_to_another_person_is_never_followed(tmp_path: Path) -> None:
    # a TRANSFER event carries u-1 and the other customer it moved purchases to: the event goes, the other
    # customer is another person and keeps every row (the link scan does not follow transfers either)
    from mia.connectors.revenuecat.webhook import WEBHOOK_SCHEMA

    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(tmp_path, {id_hash("u-1")})
    _raw_write(
        lake, clock, "revenuecat", "webhook_events", WEBHOOK_SCHEMA,
        {"event_id": "ev-transfer", "event_type": "TRANSFER", "transferred_from": ["u-1"],
         "transferred_to": ["other-9"]},
        {"event_id": "ev-other", "app_user_id": "other-9", "original_app_user_id": "other-9",
         "aliases": ["other-9"]},
    )  # fmt: skip
    assert _kept(lake, "event_id") == ["ev-other"]
    assert load_suppression(tmp_path) == {id_hash("u-1")}


def test_export_aliases_and_record_identity_links_are_followed(tmp_path: Path) -> None:
    # RevenueCat's export reports u-1's last seen alias (and that alias's own alias, a chain the link scan
    # follows too); AppsFlyer reports u-1 as the customer user id of an install with its AppsFlyer ID and
    # IDFV. The all-zero IDFA (no tracking consent) is no identity: it links nobody, and another install
    # that carries it stays.
    from mia.connectors.appsflyer.reports import RAW_SCHEMA
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA

    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(tmp_path, {id_hash("u-1")})
    _raw_write(
        lake, clock, "revenuecat", "transactions", TRANSACTIONS_SCHEMA,
        {"store_transaction_id": "tx-link", "rc_original_app_user_id": "u-1",
         "rc_last_seen_app_user_id_alias": "alias-2"},
        {"store_transaction_id": "tx-chain", "rc_original_app_user_id": "alias-2",
         "rc_last_seen_app_user_id_alias": "alias-3"},
        {"store_transaction_id": "tx-alias", "rc_original_app_user_id": "alias-3",
         "rc_last_seen_app_user_id_alias": "alias-3"},
        {"store_transaction_id": "tx-other", "rc_original_app_user_id": "u-2",
         "rc_last_seen_app_user_id_alias": "u-2"},
    )  # fmt: skip
    assert _kept(lake, "store_transaction_id") == ["tx-other"]
    af = {"app_id": "id1500000001", "report": "installs_report", "install_time": _T0, "event_time": _T0}
    _raw_write(
        lake, clock, "appsflyer", "installs", RAW_SCHEMA,
        {**af, "appsflyer_id": "af-1", "customer_user_id": "u-1", "idfa": _ZERO_IDFA, "idfv": "idfv-1"},
        {**af, "appsflyer_id": "af-1", "event_time": _T0 + timedelta(hours=1)},
        {**af, "appsflyer_id": "af-other", "idfa": _ZERO_IDFA},
    )  # fmt: skip
    assert _kept(lake, "appsflyer_id") == ["af-other"]
    assert load_suppression(tmp_path) == {id_hash(i) for i in ("u-1", "alias-2", "alias-3", "af-1", "idfv-1")}


def test_an_id_attribute_is_followed_and_any_other_attribute_is_not(tmp_path: Path) -> None:
    from mia.connectors.revenuecat.connector import SCHEMAS

    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    schema = SCHEMAS["customer_attributes"]
    add_suppression(tmp_path, {id_hash("u-1")})
    _raw_write(
        lake, clock, "revenuecat", "customer_attributes", schema,
        {"customer_id": "u-1", "name": "$idfv", "value": "idfv-9"},
        {"customer_id": "u-1", "name": "$campaign", "value": "campaign-7"},
        {"customer_id": "u-5", "name": "$campaign", "value": "idfv-9"},  # not an id field: never matches
        {"customer_id": "u-6", "name": "$campaign", "value": "campaign-7"},
    )  # fmt: skip
    assert _kept(lake, "customer_id") == ["u-5", "u-6"]
    assert load_suppression(tmp_path) == {id_hash("u-1"), id_hash("idfv-9")}


def test_a_link_the_lake_already_held_is_followed_when_a_later_pull_links_its_id(tmp_path: Path) -> None:
    # P17 review round 1 (P17F-r0-1): after u-1 was erased, export file 1 links alias-b to alias-c (stored:
    # neither is on the list), file 2 links u-1 to alias-b (alias-b goes on the list) and file 3 carries a
    # transaction of alias-c alone. The source has reported the whole chain u-1 -> alias-b -> alias-c, so
    # alias-c is the erased person's id too and file 3's transaction is never ingested. An AppsFlyer install
    # the lake held for alias-c brings its IDFV along (link.user_identity, another stream).
    # P17 review r2 (P17F-r1-P17-01, -04): the rows the lake already held of the chain (file 1's link, the
    # install) are erased too, from the lake and the published warehouse, and the lake is read for the chain
    # by the in-service erasure job off the event loop (``erase_pending_in_service``, run by the publisher's
    # worker thread), never by the pull's synchronous write_pull.
    from mia.connectors.appsflyer.reports import RAW_SCHEMA
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake.erasure import erase_pending_in_service
    from mia.lake.suppression import load_pending
    from mia.state import open_state, state_path

    store = make_store(tmp_path)  # a data folder whose project binds the AppsFlyer app and RevenueCat project
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))

    def write(source: str, stream: str, schema: pa.Schema, *rows: dict[str, Any]) -> None:
        account = "id1500000001" if source == "appsflyer" else "proj-erasure"
        meta = PullMeta(source=source, stream=stream, account_id=account)
        LakeWriter(lake, clock=clock).write_pull(meta, schema, [_raw_batch(schema, *rows)])

    add_suppression(tmp_path, {id_hash("u-1")})
    af = {"app_id": "id1500000001", "report": "installs_report", "install_time": _T0, "event_time": _T0}
    write(
        "appsflyer", "installs", RAW_SCHEMA,
        {**af, "appsflyer_id": "af-c", "customer_user_id": "alias-c", "idfv": "idfv-c"},
        {**af, "appsflyer_id": "af-other", "customer_user_id": "u-2"},
    )  # fmt: skip
    tx = "revenuecat", "transactions", TRANSACTIONS_SCHEMA
    write(*tx, {"store_transaction_id": "tx-1", "rc_original_app_user_id": "alias-b",
                "rc_last_seen_app_user_id_alias": "alias-c"})  # fmt: skip
    write(*tx, {"store_transaction_id": "tx-2", "rc_original_app_user_id": "u-1",
                "rc_last_seen_app_user_id_alias": "alias-b"})  # fmt: skip
    assert load_suppression(tmp_path) == {id_hash("u-1"), id_hash("alias-b")}
    assert load_pending(tmp_path) == {id_hash("alias-b")}  # owed: the rows the lake held before the link
    store._build()  # the published warehouse serves the earlier pulls' rows of the chain until the job ran
    assert [line for line in store.surfaces()["core"] if "alias-c" in line]

    forgot: list[bool] = []
    engine = open_state(state_path(tmp_path))
    try:
        report = erase_pending_in_service(tmp_path, engine, lock=None, forget=lambda: forgot.append(True))
        assert report is not None
        assert report.rows == 2  # file 1's link and alias-c's install
        assert erase_pending_in_service(tmp_path, engine, lock=None, forget=lambda: None) is None
    finally:
        engine.dispose()
    assert forgot == [True]
    assert load_pending(tmp_path) == frozenset()
    assert load_suppression(tmp_path) == {id_hash(i) for i in ("u-1", "alias-b", "alias-c", "af-c", "idfv-c")}
    assert _kept(lake, "store_transaction_id") == []
    assert _kept(lake, "appsflyer_id") == ["af-other"]
    surfaces = store.surfaces()
    for erased in ("alias-b", "alias-c", "af-c", "idfv-c"):
        assert not [line for line in surfaces["lake"] + surfaces["core"] if erased in line], erased

    write(*tx, {"store_transaction_id": "tx-3", "rc_original_app_user_id": "alias-c",
                "rc_last_seen_app_user_id_alias": "alias-c"},
          {"store_transaction_id": "tx-4", "rc_original_app_user_id": "u-2",
           "rc_last_seen_app_user_id_alias": "u-2"})  # fmt: skip
    assert _kept(lake, "store_transaction_id") == ["tx-4"]
    write("appsflyer", "installs", RAW_SCHEMA, {**af, "appsflyer_id": "af-x", "idfv": "idfv-c"})
    assert "af-x" not in _kept(lake, "appsflyer_id")


def test_nothing_a_pull_staged_before_it_linked_an_id_is_committed(tmp_path: Path) -> None:
    # P17 review r2 (P17F-r1-P17-01): batch 1 carries alias-c alone (a month earlier), batch 2 links alias-b
    # to alias-c and batch 3 links the erased u-1 to alias-b, so the writer puts alias-b and alias-c on the
    # list at batch 3. Batches 1 and 2 were staged before: the pull never commits them. Root-cause round
    # (P17F-r1-P17-04): it discards what it staged instead of reading it back on the event loop; the ids
    # stay on the list and owed, and the job's retry drops their rows as they are delivered.
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake.suppression import PullLockBusyError, load_pending

    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(tmp_path, {id_hash("u-1")})
    rows = (
        {"store_transaction_id": "tx-0", "rc_original_app_user_id": "alias-c",
         "rc_last_seen_app_user_id_alias": "alias-c", "source_date": date(2025, 12, 20)},
        {"store_transaction_id": "tx-1", "rc_original_app_user_id": "alias-b",
         "rc_last_seen_app_user_id_alias": "alias-c"},
        {"store_transaction_id": "tx-2", "rc_original_app_user_id": "u-1",
         "rc_last_seen_app_user_id_alias": "alias-b"},
        {"store_transaction_id": "tx-4", "rc_original_app_user_id": "u-2",
         "rc_last_seen_app_user_id_alias": "u-2", "source_date": date(2026, 1, 7)},
    )  # fmt: skip
    meta = PullMeta(source="revenuecat", stream="transactions", account_id="acc-1")
    with pytest.raises(PullLockBusyError):
        LakeWriter(lake, clock=clock).write_pull(
            meta, TRANSACTIONS_SCHEMA, [_raw_batch(TRANSACTIONS_SCHEMA, r) for r in rows]
        )
    assert LakeIndex.read(lake).pulls == ()
    assert not list(lake.rglob("*.parquet"))
    assert load_suppression(tmp_path) == {id_hash(i) for i in ("u-1", "alias-b", "alias-c")}
    assert load_pending(tmp_path) == {id_hash(i) for i in ("alias-b", "alias-c")}
    record = LakeWriter(lake, clock=clock).write_pull(
        meta, TRANSACTIONS_SCHEMA, [_raw_batch(TRANSACTIONS_SCHEMA, r) for r in rows]
    )
    assert _kept(lake, "store_transaction_id") == ["tx-4"]
    assert record.rows == 1
    assert [(f.month, f.rows) for f in record.files] == [("2026-01", 1)]  # December's part held only tx-0
    assert (record.data_start, record.data_end) == (date(2026, 1, 7), date(2026, 1, 7))
    assert load_suppression(tmp_path) == {id_hash(i) for i in ("u-1", "alias-b", "alias-c")}


def test_an_id_a_pull_beside_it_put_on_the_list_is_not_committed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P17 review r2: a pull running beside this one finds alias-9 linked to the erased u-1 and puts it on
    # the list after this pull staged a row of alias-9: this pull does not commit that row.
    # P17F-r1-P17-04 (root-cause round): write_pull runs on the event loop, so it never reads its staged
    # Parquet back to filter it: it discards what it staged and raises a transient error (the job is
    # retried, as for a busy list); the retry drops the row as it is delivered.
    from mia.lake.suppression import PullLockBusyError, extend_suppression

    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(tmp_path, {id_hash("u-1")})

    def delivery() -> Any:
        yield _rows(("alias-9", [], None, "staged"), ("u-2", [], None, "kept"))
        extend_suppression(tmp_path, {id_hash("alias-9")})
        yield _rows(("u-3", [], None, "kept too"))

    def read_back(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the pull read a Parquet file back on the event loop")

    meta = PullMeta(source="demo", stream="events", account_id="acc")
    monkeypatch.setattr(pq, "read_table", read_back)
    monkeypatch.setattr(pq, "read_schema", read_back)
    with pytest.raises(PullLockBusyError):
        LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, delivery())
    monkeypatch.undo()
    assert not list(lake.rglob("*.parquet"))
    assert not list(lake.rglob(".*.tmp"))
    assert LakeIndex.read(lake).pulls == ()

    record = LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, delivery())  # the job's retry
    assert sorted(r["payload"] for r in _values(lake)) == ["kept", "kept too"]
    assert record.rows == 2


def test_the_stored_rows_a_pull_hands_back_are_the_rows_it_committed(tmp_path: Path) -> None:
    # P17 review r2 integration: ``stored`` (what source_query_ga4 answers with, P17F-r1-P17-02) is filled
    # as batches are staged. A row of an id the list gained after it was staged is never handed back: here
    # once for an id a pull beside it put on the list and once for an id this pull linked later in its own
    # delivery. Root-cause round: such an attempt commits nothing and hands back nothing (transient error);
    # the retry hands back exactly what it committed.
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake.suppression import PullLockBusyError, extend_suppression

    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(tmp_path, {id_hash("u-1")})

    def delivery() -> Any:
        yield _rows(("alias-9", [], None, "staged"), ("u-2", [], None, "kept"))
        extend_suppression(tmp_path, {id_hash("alias-9")})
        yield _rows(("u-3", [], None, "kept too"))

    stored: list[pa.RecordBatch] = []
    meta = PullMeta(source="demo", stream="events", account_id="acc")
    with pytest.raises(PullLockBusyError):
        LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, delivery(), stored=stored)
    assert stored == []
    record = LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, delivery(), stored=stored)
    assert [v for b in stored for v in b.column("payload").to_pylist()] == ["kept", "kept too"]
    assert sum(b.num_rows for b in stored) == record.rows == 2

    rows = (
        {"store_transaction_id": "tx-1", "rc_original_app_user_id": "alias-b",
         "rc_last_seen_app_user_id_alias": "alias-c"},
        {"store_transaction_id": "tx-2", "rc_original_app_user_id": "u-1",
         "rc_last_seen_app_user_id_alias": "alias-b"},
        {"store_transaction_id": "tx-4", "rc_original_app_user_id": "u-2",
         "rc_last_seen_app_user_id_alias": "u-2"},
    )  # fmt: skip
    meta = PullMeta(source="revenuecat", stream="transactions", account_id="acc-1")
    for attempt in range(2):
        stored = []
        try:
            record = LakeWriter(lake, clock=clock).write_pull(
                meta, TRANSACTIONS_SCHEMA, [_raw_batch(TRANSACTIONS_SCHEMA, r) for r in rows], stored=stored
            )
        except PullLockBusyError:
            assert attempt == 0
            assert stored == []
            continue
        break
    assert [v for b in stored for v in b.column("store_transaction_id").to_pylist()] == ["tx-4"]
    assert record.rows == 1


def test_a_link_an_earlier_batch_of_the_same_pull_reported_is_followed(tmp_path: Path) -> None:
    # the same chain inside one pull: batch 1 links alias-b to alias-c, batch 2 links u-1 to alias-b, batch
    # 3 carries alias-c alone. Batch 1 was staged before the pull learned alias-b and alias-c: that attempt
    # commits nothing (transient error, root-cause round) and the retry drops the chain as delivered
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake.suppression import PullLockBusyError

    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(tmp_path, {id_hash("u-1")})
    rows = (
        {"store_transaction_id": "tx-1", "rc_original_app_user_id": "alias-b",
         "rc_last_seen_app_user_id_alias": "alias-c"},
        {"store_transaction_id": "tx-2", "rc_original_app_user_id": "u-1",
         "rc_last_seen_app_user_id_alias": "alias-b"},
        {"store_transaction_id": "tx-3", "rc_original_app_user_id": "alias-c",
         "rc_last_seen_app_user_id_alias": "alias-c"},
    )  # fmt: skip
    meta = PullMeta(source="revenuecat", stream="transactions", account_id="acc-1")
    with pytest.raises(PullLockBusyError):
        LakeWriter(lake, clock=clock).write_pull(
            meta, TRANSACTIONS_SCHEMA, [_raw_batch(TRANSACTIONS_SCHEMA, r) for r in rows]
        )
    LakeWriter(lake, clock=clock).write_pull(
        meta, TRANSACTIONS_SCHEMA, [_raw_batch(TRANSACTIONS_SCHEMA, r) for r in rows]
    )
    assert "tx-3" not in _kept(lake, "store_transaction_id")
    assert load_suppression(tmp_path) == {id_hash(i) for i in ("u-1", "alias-b", "alias-c")}


def test_every_identity_link_column_is_a_raw_column_of_its_stream() -> None:
    # the writer's link table follows link.user_alias and link.user_identity; a renamed raw column would
    # silently stop the expansion
    from mia.connectors.registry import raw_schemas
    from mia.lake.suppression import IDENTITY_LINKS

    schemas = raw_schemas()
    for (source, stream), link in IDENTITY_LINKS.items():
        schema = schemas[f"{source}__{stream}"]
        for column in (*link.columns, *link.attribute_columns):
            kind = schema.field(column).type
            assert pa.types.is_string(kind) or (
                pa.types.is_list(kind) and pa.types.is_string(kind.value_type)
            ), (source, stream, column)


# --- P17 review r2, root-cause round: the writer's link path is durable, atomic and loop-cheap -------------


class _Killed(BaseException):
    """The service process killed at a given point (SIGKILL): nothing after it runs."""


_TX_LINK = {"store_transaction_id": "tx-link", "rc_original_app_user_id": "u-1",
            "rc_last_seen_app_user_id_alias": "alias-b"}  # fmt: skip


def test_an_id_a_pull_puts_on_the_list_is_owed_before_it_is_suppressed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P17F-r2-suppression-without-pending: the service is killed after the pull put alias-b on the list and
    # before it recorded the erasure owed for alias-b's earlier rows. A retry of the same link then finds
    # both ids suppressed and learns nothing new, so nothing would ever erase those rows. Every id a pull
    # puts on the list is owed first: at any kill point the list holds no id beyond the erasure's own that
    # is not owed, and a retry after the kill owes it again.
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake import suppression
    from mia.lake.suppression import PENDING_FILE, load_pending

    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(tmp_path, {id_hash("u-1")})
    real = suppression._merge_file

    def killed(data_dir: Path, name: str, hashes: Any, **kwargs: Any) -> frozenset[str]:
        if name == PENDING_FILE and hashes:
            raise _Killed
        return real(data_dir, name, hashes, **kwargs)

    monkeypatch.setattr(suppression, "_merge_file", killed)
    with pytest.raises(_Killed):
        _raw_write(lake, clock, "revenuecat", "transactions", TRANSACTIONS_SCHEMA, _TX_LINK)
    monkeypatch.undo()
    suppression._PENDING_IDS.clear()  # the restarted service
    assert load_suppression(tmp_path) - {id_hash("u-1")} <= load_pending(tmp_path)

    _raw_write(lake, clock, "revenuecat", "transactions", TRANSACTIONS_SCHEMA, _TX_LINK)  # the retry
    assert load_suppression(tmp_path) == {id_hash("u-1"), id_hash("alias-b")}
    assert load_pending(tmp_path) == {id_hash("alias-b")}


def test_an_owed_erasure_interrupted_after_the_lake_step_finishes_after_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P17F-r2-erasure-restart: the owed erasure removed alias-b's rows from the lake and the service was
    # killed before it republished and scrubbed. After the restart the plain id is gone from memory and no
    # lake row yields its hash. The job must still republish without the older generations and scrub the
    # saved evidence before it settles the owed id.
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake import erasure, suppression
    from mia.lake.erasure import erase_pending_in_service
    from mia.lake.suppression import load_pending
    from mia.state import open_state, state_path

    store = make_store(tmp_path)
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))

    def write(*rows: dict[str, Any]) -> None:
        meta = PullMeta(source="revenuecat", stream="transactions", account_id="proj-erasure")
        LakeWriter(lake, clock=clock).write_pull(
            meta, TRANSACTIONS_SCHEMA, [_raw_batch(TRANSACTIONS_SCHEMA, *rows)]
        )

    add_suppression(tmp_path, {id_hash("u-1")})
    write({"store_transaction_id": "tx-b", "rc_original_app_user_id": "alias-b",
           "rc_last_seen_app_user_id_alias": "alias-b"})  # fmt: skip
    store._build()
    store.remember("evidence", "spend of alias-b looks high")
    write(_TX_LINK)
    assert load_pending(tmp_path) == {id_hash("alias-b")}

    def killed(*_args: Any) -> None:
        raise _Killed

    engine = open_state(state_path(tmp_path))
    try:
        monkeypatch.setattr(erasure, "_republish", killed)
        with pytest.raises(_Killed):
            erase_pending_in_service(tmp_path, engine, lock=None, forget=lambda: None)
        monkeypatch.undo()
        suppression._PENDING_IDS.clear()  # the restarted service
        assert _kept(lake, "store_transaction_id") == []  # the lake step ran
        erase_pending_in_service(tmp_path, engine, lock=None, forget=lambda: None)
    finally:
        engine.dispose()
    assert load_pending(tmp_path) == frozenset()
    surfaces = store.surfaces()
    for place in ("lake", "core", "evidence"):
        assert not [line for line in surfaces[place] if "alias-b" in line], place


def test_a_restore_erases_the_rows_of_an_owed_id_the_restored_list_lacks(tmp_path: Path) -> None:
    # P17.34 (P17 review r3): the backup captured pending.json after a pull owed alias-b's erasure and before
    # it put alias-b on the list (``owe_erasure`` runs first). Restored into a fresh folder, the list holds
    # only u-1, whose rows are gone, and the plain alias-b is in no process's memory. The re-erasure must
    # still find alias-b by its owed hash in the lake and erase its older rows before it settles the debt.
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake import suppression
    from mia.lake.erasure import reapply_suppression
    from mia.lake.suppression import add_pending, load_pending

    make_store(tmp_path)
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    _raw_write(lake, clock, "revenuecat", "transactions", TRANSACTIONS_SCHEMA,
               {"store_transaction_id": "tx-b", "rc_original_app_user_id": "alias-b",
                "rc_last_seen_app_user_id_alias": "alias-b"})  # fmt: skip
    _raw_write(lake, clock, "revenuecat", "transactions", TRANSACTIONS_SCHEMA,
               {"store_transaction_id": "tx-c", "rc_original_app_user_id": "u-3"})  # fmt: skip
    # the restored erasure folder: the backup's list and the backup's owed hashes, nothing in memory
    add_suppression(tmp_path, {id_hash("u-1")})
    add_pending(tmp_path, {id_hash("alias-b")})
    suppression._PENDING_IDS.clear()

    report = reapply_suppression(tmp_path)

    assert report is not None
    assert report.rows == 1
    assert _kept(lake, "store_transaction_id") == ["tx-c"]
    assert load_pending(tmp_path) == frozenset()
    assert id_hash("alias-b") in load_suppression(tmp_path)


def test_a_restore_with_only_an_owed_erasure_still_runs_it(tmp_path: Path) -> None:
    # P17.34: an owed hash with no list at all (a list file lost or not yet written) is still erased: the
    # re-erasure runs for the owed ids alone instead of returning before it looks at them.
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake import suppression
    from mia.lake.erasure import reapply_suppression
    from mia.lake.suppression import add_pending, load_pending

    make_store(tmp_path)
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    _raw_write(lake, clock, "revenuecat", "transactions", TRANSACTIONS_SCHEMA,
               {"store_transaction_id": "tx-b", "rc_original_app_user_id": "alias-b"})  # fmt: skip
    add_pending(tmp_path, {id_hash("alias-b")})
    suppression._PENDING_IDS.clear()

    assert reapply_suppression(tmp_path) is not None
    assert _kept(lake, "store_transaction_id") == []
    assert load_pending(tmp_path) == frozenset()


@pytest.mark.parametrize(
    "evidence",
    [
        "see https://x.test/u/alias-b/spend",
        "customer=user:alias-b dropped",
        "the owner (user:alias-b, alias b)",
    ],
)
def test_a_restarted_owed_erasure_scrubs_an_id_the_word_hash_misses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, evidence: str
) -> None:
    # P17.35: as above, the service is killed after the owed erasure's lake step, so after the restart the
    # plain id is gone and only its hash is owed. The evidence holds the id inside a longer word
    # (".../alias-b/...", "user:alias-b"), where the per-word hash scrub never sees it whole. The restarted
    # job must still scrub every place the id would have been scrubbed by its plain text before it settles.
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake import erasure, suppression
    from mia.lake.erasure import erase_pending_in_service
    from mia.lake.suppression import load_pending
    from mia.state import open_state, state_path

    store = make_store(tmp_path)
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))

    def write(*rows: dict[str, Any]) -> None:
        meta = PullMeta(source="revenuecat", stream="transactions", account_id="proj-erasure")
        LakeWriter(lake, clock=clock).write_pull(
            meta, TRANSACTIONS_SCHEMA, [_raw_batch(TRANSACTIONS_SCHEMA, *rows)]
        )

    add_suppression(tmp_path, {id_hash("u-1")})
    write({"store_transaction_id": "tx-b", "rc_original_app_user_id": "alias-b",
           "rc_last_seen_app_user_id_alias": "alias-b"})  # fmt: skip
    store._build()
    store.remember("evidence", evidence)
    store.remember("logs", evidence)
    write(_TX_LINK)
    assert load_pending(tmp_path) == {id_hash("alias-b")}

    def killed(*_args: Any) -> None:
        raise _Killed

    engine = open_state(state_path(tmp_path))
    try:
        monkeypatch.setattr(erasure, "_republish", killed)
        with pytest.raises(_Killed):
            erase_pending_in_service(tmp_path, engine, lock=None, forget=lambda: None)
        monkeypatch.undo()
        suppression._PENDING_IDS.clear()  # the restarted service
        erase_pending_in_service(tmp_path, engine, lock=None, forget=lambda: None)
    finally:
        engine.dispose()
    assert load_pending(tmp_path) == frozenset()
    surfaces = store.surfaces()
    for place in ("lake", "core", "evidence", "logs"):
        assert not [line for line in surfaces[place] if "alias-b" in line], place
    if "alias b" in evidence:  # another word, not the id: kept
        assert any("alias b" in line for line in surfaces["logs"])


def test_a_restarted_owed_erasure_scrubs_every_transitively_linked_id_in_the_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P17.42 (P17 phase review): pending.json holds only alias-b; the lake links alias-b to alias-c, so the
    # killed run put alias-c on the list and erased its rows too. After the restart neither plain id is
    # known and no lake row yields alias-c's hash, so only a whole-id scan by hash can find it inside a URL
    # in the saved evidence. Every id the list holds that this run does not know is scanned whole.
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake import erasure, suppression
    from mia.lake.erasure import erase_pending_in_service
    from mia.lake.suppression import load_pending
    from mia.state import open_state, state_path

    store = make_store(tmp_path)
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))

    def write(*rows: dict[str, Any]) -> None:
        meta = PullMeta(source="revenuecat", stream="transactions", account_id="proj-erasure")
        LakeWriter(lake, clock=clock).write_pull(
            meta, TRANSACTIONS_SCHEMA, [_raw_batch(TRANSACTIONS_SCHEMA, *rows)]
        )

    add_suppression(tmp_path, {id_hash("u-1")})
    write({"store_transaction_id": "tx-b", "rc_original_app_user_id": "alias-b",
           "rc_last_seen_app_user_id_alias": "alias-c"},
          {"store_transaction_id": "tx-u", "rc_original_app_user_id": "u-3"})  # fmt: skip
    store._build()
    evidence = "see https://example.test/users/alias-c/view and user:alias-c; u-3 kept"
    store.remember("evidence", evidence)
    store.remember("logs", evidence)
    write(_TX_LINK)
    assert load_pending(tmp_path) == {id_hash("alias-b")}

    def killed(*_args: Any) -> None:
        raise _Killed

    engine = open_state(state_path(tmp_path))
    try:
        monkeypatch.setattr(erasure, "_republish", killed)
        with pytest.raises(_Killed):
            erase_pending_in_service(tmp_path, engine, lock=None, forget=lambda: None)
        monkeypatch.undo()
        suppression._PENDING_IDS.clear()  # the restarted service
        assert id_hash("alias-c") in load_suppression(tmp_path)
        assert _kept(lake, "store_transaction_id") == ["tx-u"]  # the lake step ran
        erase_pending_in_service(tmp_path, engine, lock=None, forget=lambda: None)
    finally:
        engine.dispose()
    assert load_pending(tmp_path) == frozenset()
    surfaces = store.surfaces()
    for place in ("lake", "core", "evidence", "logs"):
        assert not [line for line in surfaces[place] if "alias-c" in line], place
    assert any("u-3 kept" in line for line in surfaces["logs"])  # another person's id: kept


def test_a_hash_scrub_of_whole_ids_matches_the_plain_scrub() -> None:
    # P17.35: the scrub of an id known only by its hash replaces it exactly where the plain id would be
    # replaced (not inside a longer id), whatever the separators around or inside it
    texts = (
        "alias-b's spend",
        "x=user:alias-b;",
        "(alias-b)",
        "alias-bb alias-b2 xalias-b",
        "Jane Doe paid",
        "\u00e7 /alias-b.",
        "alias-b",
        "",
    )
    for text in texts:
        for value in ("alias-b", "Jane Doe"):
            assert scrub_text(text, (), whole={id_hash(value)}) == scrub_text(text, {value}), (text, value)


def test_an_owed_id_a_pull_commits_before_the_erasure_lock_is_recovered_and_erased(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P17.36 (P17 review r3): after a restart alias-b is owed (pending) but not on the list yet (the service
    # was killed between ``owe_erasure`` and ``extend_suppression``) and the lake holds no row of it. A
    # scheduled pull commits alias-b's first standalone row after the restart recovery looked for it in the
    # lake and before the erasure lock was taken. The recovery runs under the lock, so it finds that row
    # and the owed erasure removes it; every later pull drops alias-b.
    from mia.connectors.revenuecat.export import TRANSACTIONS_SCHEMA
    from mia.lake import erasure, suppression
    from mia.lake.erasure import erase_pending_in_service
    from mia.lake.suppression import add_pending, load_pending
    from mia.state import open_state, state_path

    make_store(tmp_path)
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(tmp_path, {id_hash("u-1")})
    add_pending(tmp_path, {id_hash("alias-b")})
    suppression._PENDING_IDS.clear()  # the restarted service knows alias-b by its hash only
    real_lock = suppression.erasure_lock
    pulled: list[bool] = []

    @contextmanager
    def lock_after_a_pull(data_dir: Path) -> Iterator[None]:
        if not pulled:  # the scheduled pull lands just before the erasure takes its lock
            pulled.append(True)
            meta = PullMeta(source="revenuecat", stream="transactions", account_id="proj-erasure")
            LakeWriter(lake, clock=clock).write_pull(
                meta, TRANSACTIONS_SCHEMA, [_raw_batch(TRANSACTIONS_SCHEMA, {
                    "store_transaction_id": "tx-b", "rc_original_app_user_id": "alias-b",
                    "rc_last_seen_app_user_id_alias": "alias-b"})],
            )  # fmt: skip
        with real_lock(data_dir):
            yield

    monkeypatch.setattr(erasure, "erasure_lock", lock_after_a_pull)
    engine = open_state(state_path(tmp_path))
    try:
        assert erase_pending_in_service(tmp_path, engine, lock=None, forget=lambda: None) is not None
    finally:
        engine.dispose()
    assert pulled
    assert "tx-b" not in _kept(lake, "store_transaction_id")
    assert id_hash("alias-b") in load_suppression(tmp_path)
    assert load_pending(tmp_path) == frozenset()


def test_a_sweep_never_removes_the_files_of_a_running_pull(tmp_path: Path) -> None:
    # P17F-r2-erasure-sweep: the owed erasure sweeps the lake for crash leftovers after it let go of the
    # erasure lock; a pull that started meanwhile has staged a temporary part. The sweep waits for every
    # running pull, so it never unlinks that part and the pull commits.
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    staged, go = threading.Event(), threading.Event()
    failures: list[BaseException] = []

    def delivery() -> Any:
        yield _rows(("u-2", [], None, "first"))
        staged.set()
        go.wait(10)
        yield _rows(("u-3", [], None, "second"))

    def pull() -> None:
        meta = PullMeta(source="demo", stream="events", account_id="acc")
        try:
            LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, delivery())
        except BaseException as exc:
            failures.append(exc)

    puller = threading.Thread(target=pull, daemon=True)
    puller.start()
    assert staged.wait(10)
    assert list(lake.rglob(".*.tmp"))
    sweeper = threading.Thread(target=LakeWriter(lake).sweep, daemon=True)
    sweeper.start()
    sweeper.join(0.5)
    go.set()
    puller.join(30)
    sweeper.join(30)
    assert not puller.is_alive()
    assert not sweeper.is_alive()
    assert failures == []
    assert sorted(r["payload"] for r in _values(lake)) == ["first", "second"]


def test_the_list_cannot_grow_between_a_pulls_last_check_and_its_manifest_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P17F-r1-P17-01: a pull beside this one links alias-9 to the erased u-1 and extends the list after
    # this pull's last check of the list and before its manifest commit. The commit must never make a row
    # visible whose id is on the list at that moment.
    from mia.lake import writer as writer_module
    from mia.lake.suppression import extend_suppression

    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    add_suppression(tmp_path, {id_hash("u-1")})
    real = writer_module._commit
    at_commit: list[frozenset[str]] = []
    beside: list[threading.Thread] = []

    def commit(tmp: Path, final: Path) -> None:
        if final.name.startswith("pull=") and final.suffix == ".json":
            other = threading.Thread(
                target=extend_suppression, args=(tmp_path, {id_hash("alias-9")}), daemon=True
            )
            other.start()
            other.join(0.5)
            beside.append(other)
            at_commit.append(load_suppression(tmp_path))
        real(tmp, final)

    monkeypatch.setattr(writer_module, "_commit", commit)
    meta = PullMeta(source="demo", stream="events", account_id="acc")
    LakeWriter(lake, clock=clock).write_pull(
        meta, SCHEMA, [_rows(("alias-9", [], None, "staged"), ("u-2", [], None, "kept"))]
    )
    monkeypatch.undo()
    for other in beside:
        other.join(30)
    committed = [r["user_id"] for r in _values(lake)]
    assert at_commit
    assert not ("alias-9" in committed and id_hash("alias-9") in at_commit[0])
    assert id_hash("alias-9") in load_suppression(tmp_path)  # the pull beside it still extends the list


def test_a_pull_that_dropped_rows_never_points_at_a_file_that_still_holds_them(tmp_path: Path) -> None:
    # P17F-r1-P17-02: an earlier pull of the window holds b-1 and c-1; b-1 went on the list (a link another
    # pull reported) before the owed erasure rewrote that file. The same delivery again drops b-1: the pull
    # holds only c-1, so it is not "unchanged" against the file that still holds b-1, and what it hands back
    # is what its pull id resolves to. A later identical delivery is unchanged against it (V-08).
    lake = tmp_path / "lake"
    clock = Clock(datetime(2026, 2, 1, tzinfo=UTC))
    day = date(2026, 1, 5)
    meta = PullMeta(source="demo", stream="events", account_id="acc", window_start=day, window_end=day)
    delivery = _rows(("b-1", [], None, "b"), ("c-1", [], None, "c"))
    LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, [delivery])
    add_suppression(tmp_path, {id_hash("b-1")})

    stored: list[pa.RecordBatch] = []
    again = LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, [delivery], stored=stored)
    pulls = {p.pull_id: p for p in LakeIndex.read(lake).pulls}
    holder = pulls[again.same_as] if again.status == "unchanged" and again.same_as else again
    held = [r["user_id"] for f in holder.files for r in pq.read_table(f.absolute(lake)).to_pylist()]
    assert held == ["c-1"]
    assert [v for b in stored for v in b.column("user_id").to_pylist()] == ["c-1"]

    third = LakeWriter(lake, clock=clock).write_pull(meta, SCHEMA, [delivery])
    assert (third.status, third.same_as) == ("unchanged", again.pull_id)
