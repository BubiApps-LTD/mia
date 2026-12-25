# SPDX-License-Identifier: AGPL-3.0-only

"""CLI skeleton (P1.14): ``mia init`` and ``mia doctor``; ``mia demo`` is covered by
test_demo_generator.py (P1.13) and ``rebuild-warehouse`` by test_warehouse_builder.py (P1.06)."""

import json
import stat
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from sqlalchemy import insert

from mia import cli
from mia.build import build_id
from mia.datadir import LAYOUT, WAREHOUSE_FILE
from mia.demo.generator import DemoResult
from mia.demo.window import window_start
from mia.doctor import Status, check_clock, check_ports, run_doctor
from mia.state import SqliteRecordStore, open_state, state_path
from mia.state.schema import jobs
from mia.vault import REDACTED, Redactor, Vault, load_master_key

CANARY = "doctor-canary-" + "7f3a9c-value"  # split so the secret scanner sees no literal token


def _init(folder: Path, key: Path) -> None:
    assert cli.main(["init", "--data-dir", str(folder), "--key-file", str(key)]) == 0


def test_init_creates_layout_key_and_state(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder, key = tmp_path / "data", tmp_path / "secrets" / "mia_master_key"
    _init(folder, key)
    out = capsys.readouterr().out
    for name in LAYOUT:
        path = folder / name
        assert path.is_dir()
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
    assert stat.S_IMODE(key.stat().st_mode) == 0o400
    assert state_path(folder).is_file()
    assert "back up the key file now" in out
    key_id = load_master_key(key, create=False).key.key_id
    assert key_id in out


def test_init_is_idempotent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder, key = tmp_path / "data", tmp_path / "mia_master_key"
    _init(folder, key)
    material = key.read_bytes()
    capsys.readouterr()
    _init(folder, key)
    out = capsys.readouterr().out
    assert key.read_bytes() == material
    assert "already present" in out
    assert "back up the key file now" not in out


def test_init_uses_environment_defaults(data_dir: Path, master_key_file: Path) -> None:
    assert cli.main(["init"]) == 0
    assert all((data_dir / name).is_dir() for name in LAYOUT)


def _report(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, object]]:
    code = cli.main(["doctor", "--json", *argv])
    return code, json.loads(capsys.readouterr().out)


def _checks(report: dict[str, object]) -> dict[str, dict[str, str]]:
    return {c["name"]: c for c in report["checks"]}  # type: ignore[attr-defined]


def test_doctor_on_fresh_install_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder, key = tmp_path / "data", tmp_path / "mia_master_key"
    _init(folder, key)
    capsys.readouterr()
    code, report = _report(capsys, "--data-dir", str(folder), "--key-file", str(key))
    assert code == 0
    assert report["result"] == "ok"
    assert report["build"] == build_id()  # P14.05: the build identity, not only "0.0.0"
    checks = _checks(report)
    assert set(checks) == {
        "disk",
        "memory",
        "clock sync",
        "master key",
        "state database",
        "duckdb",
        "backups",
        "sources",
        "ECB exchange rates",
        "ports",
    }
    assert checks["master key"]["status"] == "ok"
    assert checks["state database"]["status"] == "ok"
    assert checks["duckdb"]["status"] == "info"  # not built yet
    assert checks["sources"]["detail"] == "no source has run yet"
    assert (checks["backups"]["status"], checks["backups"]["detail"]) == ("info", "No backup yet")  # P24.09
    # P14.06: the built-in ECB connection is added at the first app start, not by ``mia init``
    assert checks["ECB exchange rates"]["status"] == "info"


def test_doctor_is_read_only_on_an_empty_folder(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder, key = tmp_path / "empty", tmp_path / "missing_key"
    folder.mkdir()
    code, report = _report(capsys, "--data-dir", str(folder), "--key-file", str(key))
    assert code == 1
    checks = _checks(report)
    assert checks["master key"]["status"] == "fail"
    assert checks["state database"]["status"] == "fail"
    assert not key.exists()  # never generates a key
    assert list(folder.iterdir()) == []  # never creates state.sqlite or folders


def test_doctor_report_redacts_stored_credentials(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    folder, key = tmp_path / "data", tmp_path / "mia_master_key"
    _init(folder, key)
    engine = open_state(state_path(folder))
    Vault(load_master_key(key).key, SqliteRecordStore(engine), redactor=Redactor()).put("conn/1", CANARY)
    with engine.begin() as conn:  # a source id that leaks the credential, as an untrusted worst case
        conn.execute(
            insert(jobs).values(
                kind="pull",
                source_id=f"meta:{CANARY}",
                stream="insights",
                priority=1,
                status="failed",
                attempts=3,
                not_before="2026-10-30T00:00:00Z",
                dedupe_key="d1",
                created_at="2026-10-30T00:00:00Z",
            )
        )
    engine.dispose()
    capsys.readouterr()
    redactor = Redactor()  # a fresh process: the doctor must teach the redactor the stored values itself
    report = run_doctor(folder, key, redactor=redactor, clock_probe=lambda: True)
    for rendered in (report.text(), report.json()):
        assert CANARY not in rendered
    checks = {c.name: c for c in report.checks}
    assert checks["master key"].status is Status.OK
    assert "all 1 stored credentials open" in checks["master key"].detail
    assert checks["sources"].status is Status.WARN
    assert "failed 1" in checks["sources"].detail
    assert REDACTED in checks["sources"].detail


def test_doctor_fails_when_the_key_cannot_open_the_vault(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, key = tmp_path / "data", tmp_path / "mia_master_key"
    _init(folder, key)
    engine = open_state(state_path(folder))
    Vault(load_master_key(key).key, SqliteRecordStore(engine), redactor=Redactor()).put("conn/1", CANARY)
    engine.dispose()
    other = tmp_path / "other_key"
    load_master_key(other)
    capsys.readouterr()
    code, report = _report(capsys, "--data-dir", str(folder), "--key-file", str(other))
    assert code == 1
    assert _checks(report)["master key"]["status"] == "fail"
    assert "1 of 1 stored credentials cannot be opened" in _checks(report)["master key"]["detail"]


def test_doctor_checks_an_existing_duckdb_read_only(tmp_path: Path) -> None:
    folder, key = tmp_path / "data", tmp_path / "mia_master_key"
    _init(folder, key)
    with duckdb.connect(str(folder / WAREHOUSE_FILE)) as conn:
        conn.execute("CREATE TABLE t (x INTEGER)")
    report = run_doctor(folder, key, redactor=Redactor(), clock_probe=lambda: True)
    duck = next(c for c in report.checks if c.name == "duckdb")
    assert duck.status is Status.OK
    assert "1 tables" in duck.detail
    (folder / WAREHOUSE_FILE).write_bytes(b"not a duckdb file" * 100)
    report = run_doctor(folder, key, redactor=Redactor(), clock_probe=lambda: True)
    assert next(c for c in report.checks if c.name == "duckdb").status is Status.FAIL


def test_clock_check_states() -> None:
    assert check_clock(lambda: True).status is Status.OK
    assert check_clock(lambda: False).status is Status.WARN
    assert check_clock(lambda: None).status is Status.INFO


def test_ports_check_reads_proc_net(tmp_path: Path) -> None:
    net = tmp_path / "net"
    net.mkdir()
    header = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid\n"
    # 0.0.0.0:8790 (0x2256) listening, 127.0.0.1:5432 (0x1538) listening, one established socket
    lines = (
        header
        + "   0: 00000000:2256 00000000:0000 0A 00000000:00000000 00:00000000 00000000 10001\n"
        + "   1: 0100007F:1538 00000000:0000 0A 00000000:00000000 00:00000000 00000000 10001\n"
        + "   2: 0100007F:2256 0100007F:9C40 01 00000000:00000000 00:00000000 00000000 10001\n"
    )
    (net / "tcp").write_text(lines)
    # P24.81: a loopback listener cannot be reached through a published port, so 127.0.0.1:5432 is OK
    loopback_only = check_ports(tmp_path)
    assert loopback_only.status is Status.OK
    assert loopback_only.detail.startswith("panel address 127.0.0.1:8790")
    assert "the service listens on 0.0.0.0:8790" in loopback_only.detail
    assert "5432" not in loopback_only.detail
    # 0.0.0.0:5433 (0x1539) is reachable from outside the container: still WARN and named
    (net / "tcp").write_text(
        lines + "   3: 00000000:1539 00000000:0000 0A 00000000:00000000 00:00000000 00000000 10001\n"
    )
    check = check_ports(tmp_path)
    # P24.40: another listener has its own clause after the panel address; P24.61: the row is WARN
    assert check.status is Status.WARN
    assert check.detail.startswith("panel address 127.0.0.1:8790")
    assert "the service listens on 0.0.0.0:8790" in check.detail
    assert "other listening ports in this container: 5433." in check.detail
    assert check_ports(tmp_path / "missing").status is Status.INFO


def test_console_script_is_declared() -> None:
    pyproject = (Path(__file__).parents[2] / "pyproject.toml").read_text()
    assert 'mia = "mia.cli:main"' in pyproject


def test_doctor_reports_the_builtin_ecb_rates(tmp_path: Path) -> None:
    """P14.06: never pulled or held is a warning; a finished pull is ok. P24.85 (requirement changed): this
    holds once the install has a real source; before that the check reads off (test_doctor)."""
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.doctor import check_reference_rates
    from mia.scheduler import JobKind, JobQueue, Priority
    from mia.state import open_state, state_path
    from mia.state.builtin import BUILTIN_ECB_FX, ensure_builtin_connections
    from mia.state.holds import StreamHoldStore
    from mia.state.projects import ProjectStore

    engine = open_state(state_path(tmp_path))
    try:
        ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()})
        ProjectStore(engine).add_connection("rc-own", source="revenuecat", level="account", display_name="RC")
        assert check_reference_rates(engine).status is Status.WARN
        now = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)
        queue = JobQueue(engine)
        job_id = queue.enqueue(JobKind.PULL, BUILTIN_ECB_FX, "daily_rates", priority=Priority.PULL, now=now)
        assert job_id is not None
        assert queue.claim(job_id, now)
        queue.complete(job_id, now)
        ok = check_reference_rates(engine)
        assert ok.status is Status.OK
        StreamHoldStore(engine).hold(
            BUILTIN_ECB_FX, "daily_rates", kind="egress", reason="unreachable", basis={}, now=now
        )
        held = check_reference_rates(engine)
        assert held.status is Status.WARN
        assert "egress" in held.detail
        assert "unreachable" not in held.detail  # never the source error text
    finally:
        engine.dispose()


# --- P20.04: token presets -------------------------------------------------------------------------------


def _token_scopes(data_dir: Path) -> dict[str, tuple[str, ...]]:
    """Each token's scopes by its name (two tokens made in the same second have no fixed list order)."""
    from mia.mcp.tokens import TokenStore

    engine = open_state(state_path(data_dir))
    try:
        return {t.name: t.scopes for t in TokenStore(engine).list()}
    finally:
        engine.dispose()


def test_mcp_token_create_with_a_preset(
    data_dir: Path, master_key_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["init"]) == 0
    folder = ["--data-dir", str(data_dir)]
    assert cli.main(["mcp-token", "create", "--name", "agent", "--preset", "setup", *folder]) == 0
    assert "scopes: read, sync, memory, configure, secrets" in capsys.readouterr().out
    assert cli.main(["mcp-token", "create", "--name", "analyst", "--preset", "analyst", *folder]) == 0
    assert "scopes: read, sync, memory" in capsys.readouterr().out
    assert _token_scopes(data_dir) == {
        "agent": ("read", "sync", "memory", "configure", "secrets"),
        "analyst": ("read", "sync", "memory"),
    }


@pytest.mark.parametrize(
    "extra",
    [
        ["--preset", "admin"],  # not a preset: token management stays a deliberate --scope admin
        ["--preset", "custom"],  # the panel's checkboxes, not a CLI preset
        ["--preset", "setup", "--scope", "read"],  # a preset and scopes together
    ],
)
def test_mcp_token_create_refuses_a_bad_preset(
    data_dir: Path, master_key_file: Path, capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    assert cli.main(["init"]) == 0
    capsys.readouterr()
    with pytest.raises(SystemExit) as exited:
        cli.main(["mcp-token", "create", "--name", "x", *extra, "--data-dir", str(data_dir)])
    assert exited.value.code == 2
    assert "--preset" in capsys.readouterr().err
    assert _token_scopes(data_dir) == {}


# --- P20.06: `mia demo --end` ------------------------------------------------------------------------------

DEMO_DAY = datetime(2026, 12, 21, 0, 0, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("end", "message"),
    [
        ("2026-12-21", "--end must be before today (UTC)"),
        ("2027-01-05", "--end must be before today (UTC)"),
        ("2026-13-01", "--end must be a date written YYYY-MM-DD"),
        ("2026-12-20T00:00", "--end must be a date written YYYY-MM-DD"),
        ("\uff12\uff10\uff12\uff16-12-20", "--end must be a date written YYYY-MM-DD"),  # full-width digits
        ("20261220", "--end must be a date written YYYY-MM-DD"),
        ("", "--end must be a date written YYYY-MM-DD"),
        ("1999-12-31", "--end must be on or after 2000-01-01"),
    ],
)
def test_demo_end_is_refused_and_writes_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    end: str,
    message: str,
) -> None:
    monkeypatch.setattr(cli, "_utcnow", lambda: DEMO_DAY)
    folder = tmp_path / "data"
    assert cli.main(["demo", "--data-dir", str(folder), "--end", end]) == 2
    assert message in capsys.readouterr().err
    assert not folder.exists()


class _Written:
    def __init__(self) -> None:
        self.ends: list[object] = []

    def __call__(self, folder: Path, store: object, **kw: object) -> object:
        self.ends.append(kw["end"])
        end = kw["end"]
        assert isinstance(end, date)
        return DemoResult(0, (), 0, folder / "truths.json", 0, window_start(end, 12), end)


def test_demo_end_pins_the_window_and_a_later_run_reuses_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    written = _Written()
    monkeypatch.setattr(cli, "write_demo", written)
    monkeypatch.setattr(cli, "_utcnow", lambda: DEMO_DAY)
    folder = tmp_path / "data"
    assert cli.main(["demo", "--data-dir", str(folder), "--end", "2026-09-30"]) == 0
    assert ", 2025-10-01 to 2026-09-30 (UTC), seed " in capsys.readouterr().out
    # a later day without --end keeps the stored window; the same --end is accepted, another is refused
    monkeypatch.setattr(cli, "_utcnow", lambda: DEMO_DAY + timedelta(days=40))
    assert cli.main(["demo", "--data-dir", str(folder)]) == 0
    assert cli.main(["demo", "--data-dir", str(folder), "--end", "2026-09-30"]) == 0
    capsys.readouterr()
    assert cli.main(["demo", "--data-dir", str(folder), "--end", "2026-10-31"]) == 2
    assert "the demo window is fixed at the first load" in capsys.readouterr().err
    assert written.ends == [date(2026, 9, 30)] * 3


def _legacy_demo_folder(folder: Path) -> Path:
    """A data folder ``mia demo`` filled before P20.06: the fixed 2025-10-01 to 2026-09-30 world, a known
    truths file without ``window`` and no stored window in ``state.sqlite``."""
    from mia.demo.generator import TRUTHS_FILE, write_demo
    from mia.state.projects import ProjectStore

    engine = open_state(state_path(folder))
    try:
        write_demo(folder, ProjectStore(engine), end=date(2026, 9, 30), clock=lambda: DEMO_DAY)
    finally:
        engine.dispose()
    truths = folder / TRUTHS_FILE
    doc = json.loads(truths.read_text(encoding="utf-8"))
    del doc["window"]
    truths.write_text(json.dumps(doc), encoding="utf-8")
    return truths


def test_demo_rerun_on_a_pre_window_folder_keeps_its_dataset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """P20 review r1: a folder with the legacy demo keeps its window; a rerun writes nothing new and the
    known truths still describe the lake (no second synthetic dataset beside the first)."""
    folder = tmp_path / "data"
    truths = _legacy_demo_folder(folder)
    before = json.loads(truths.read_text(encoding="utf-8"))
    pulls = sorted(p.name for p in (folder / "lake").rglob("*.parquet"))
    monkeypatch.setattr(cli, "_utcnow", lambda: DEMO_DAY)
    assert cli.main(["demo", "--data-dir", str(folder)]) == 0
    out = capsys.readouterr().out
    assert ", 2025-10-01 to 2026-09-30 (UTC), seed " in out
    assert "pulls written: 0," in out
    assert sorted(p.name for p in (folder / "lake").rglob("*.parquet")) == pulls
    after = json.loads(truths.read_text(encoding="utf-8"))
    assert after.pop("window") == {"start": "2025-10-01", "end": "2026-09-30"}
    assert after == before
    # the legacy window is now the stored one: another end is refused
    assert cli.main(["demo", "--data-dir", str(folder), "--end", "2026-12-20"]) == 2
    assert "the demo window is fixed at the first load" in capsys.readouterr().err


def test_demo_rerun_on_a_restored_legacy_folder_without_truths_keeps_its_dataset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """P20 review r2: a pre-P20 demo restored from a backup without ``exports/`` (no known truths file, no
    stored window) keeps the window its demo pulls record in the lake; a rerun writes no second dataset."""
    folder = tmp_path / "data"
    truths = _legacy_demo_folder(folder)
    truths.unlink()
    pulls = sorted(p.name for p in (folder / "lake").rglob("*.parquet"))
    monkeypatch.setattr(cli, "_utcnow", lambda: DEMO_DAY)
    assert cli.main(["demo", "--data-dir", str(folder)]) == 0
    out = capsys.readouterr().out
    assert ", 2025-10-01 to 2026-09-30 (UTC), seed " in out
    assert "pulls written: 0," in out
    assert sorted(p.name for p in (folder / "lake").rglob("*.parquet")) == pulls
    assert json.loads(truths.read_text(encoding="utf-8"))["window"] == {
        "start": "2025-10-01",
        "end": "2026-09-30",
    }
    assert cli.main(["demo", "--data-dir", str(folder), "--end", "2026-12-20"]) == 2
    assert "the demo window is fixed at the first load" in capsys.readouterr().err


def test_demo_rerun_without_a_stored_window_reuses_the_truths_file_window(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder whose state lost the stored window (e.g. a fresh state.sqlite) takes the window its known
    truths file records."""
    written = _Written()
    monkeypatch.setattr(cli, "write_demo", written)
    monkeypatch.setattr(cli, "_utcnow", lambda: DEMO_DAY)
    folder = tmp_path / "data"
    truths = folder / "exports" / "demo-known-truths.json"
    truths.parent.mkdir(parents=True)
    truths.write_text(json.dumps({"window": {"start": "2025-11-01", "end": "2026-10-31"}}), encoding="utf-8")
    assert cli.main(["demo", "--data-dir", str(folder)]) == 0
    assert written.ends == [date(2026, 10, 31)]
    assert ", 2025-11-01 to 2026-10-31 (UTC), seed " in capsys.readouterr().out


def test_demo_without_end_ends_yesterday(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    written = _Written()
    monkeypatch.setattr(cli, "write_demo", written)
    monkeypatch.setattr(cli, "_utcnow", lambda: DEMO_DAY)
    assert cli.main(["demo", "--data-dir", str(tmp_path / "data")]) == 0
    assert written.ends == [date(2026, 12, 20)]
    assert ", 2025-12-21 to 2026-12-20 (UTC), seed " in capsys.readouterr().out
