# SPDX-License-Identifier: AGPL-3.0-only

"""P14.16: ``mia doctor``'s sources check reads the current health of each stream (the shared status
helper of ``sync_status`` and the overviews), not every failed job ever.

A failure followed by a successful pull is history (an info count, labelled lifetime), never a warning; a
pull that stopped only because nothing was bound is a binding wait (P11.51/P11.61), not a failed feed; a
held stream and a stream whose newest pull failed warn, naming the stream.
"""

import json
import stat
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia import __version__
from mia.connectors.base.scope import NothingBound, PullScope
from mia.doctor import Status, check_ports, check_sources, run_doctor
from mia.scheduler import JobKind, JobQueue, Priority
from mia.state import open_state
from mia.state.holds import StreamHoldStore, current_basis
from mia.state.projects import ProjectStore

T0 = datetime(2026, 11, 26, 22, 50, tzinfo=UTC)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    engine = open_state(tmp_path / "state.sqlite")
    projects = ProjectStore(engine)
    projects.create_project("Project A", project_id="prj-a")
    projects.add_connection(
        "conn-play", source="google_play", level="project", display_name="Play", owner_project_id="prj-a"
    )
    projects.add_connection("ga4-unbound", source="ga4", level="account", display_name="GA4")
    try:
        yield engine
    finally:
        engine.dispose()


def _pull(engine: Engine, source_id: str, stream: str, at: datetime, error: str | None = None) -> None:
    queue = JobQueue(engine)
    job = queue.enqueue(JobKind.PULL, source_id, stream, priority=Priority.PULL, now=at)
    assert job is not None
    assert queue.claim(job, at)
    if error is None:
        queue.complete(job, at)
    else:
        queue.fail(job, at, error)


def _nothing_bound() -> str:
    try:
        PullScope().require("ga4_property", "GA4 property")
    except NothingBound as exc:
        return f"stopped: {exc}"
    raise AssertionError("an empty scope binds nothing")


def test_sources_reflect_current_health_not_lifetime(engine: Engine) -> None:
    for n in range(10):
        _pull(engine, "conn-play", "vitals_daily", T0 + timedelta(minutes=n), "HTTP 400")
    _pull(engine, "conn-play", "vitals_daily", T0 + timedelta(hours=1))
    for n in range(12):
        _pull(engine, "ga4-unbound", "events_daily", T0 + timedelta(minutes=n), _nothing_bound())
    check = check_sources(engine)
    assert check.status is Status.OK, check.detail
    assert "lifetime" in check.detail  # the history stays visible as an info count
    assert "failed 12" not in check.detail
    assert "ga4-unbound" in check.detail
    assert "waiting for a binding" in check.detail


def test_sources_warn_on_a_held_stream_and_a_failing_pull(engine: Engine) -> None:
    _pull(engine, "conn-play", "vitals_daily", T0)
    StreamHoldStore(engine).hold(
        "conn-play",
        "releases",
        kind="permission",
        reason="HTTP 403: the caller lacks access",
        basis=current_basis(engine, "conn-play", __version__),
        now=T0,
    )
    check = check_sources(engine)
    assert check.status is Status.WARN
    assert "conn-play/releases: held (permission)" in check.detail
    _pull(engine, "conn-play", "vitals_daily", T0 + timedelta(hours=1), "HTTP 500")
    check = check_sources(engine)
    assert "conn-play/vitals_daily: last pull failed" in check.detail


# --- P24.40: the report carries its check time; the ports row leads with the panel's address -------------

HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid\n"
ANY_8790 = "   0: 00000000:2256 00000000:0000 0A 00000000:00000000 00:00000000 00000000 10001\n"
SSH_22 = "   1: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000 10001\n"


def _proc(root: Path, *lines: str) -> Path:
    net = root / "net"
    net.mkdir(parents=True)
    (net / "tcp").write_text(HEADER + "".join(lines), encoding="utf-8")
    return root


def test_the_report_carries_the_time_it_was_checked(tmp_path: Path) -> None:
    now = datetime(2026, 12, 23, 9, 41, 7, tzinfo=UTC)
    report = run_doctor(
        tmp_path / "data", tmp_path / "key", environ={}, clock_probe=lambda: True, proc=tmp_path, now=now
    )
    assert report.checked_at == "2026-12-23T09:41:07Z"
    assert json.loads(report.json())["checked_at"] == "2026-12-23T09:41:07Z"
    assert "2026-12-23T09:41:07Z" in report.text().splitlines()[0]


def test_the_ports_row_leads_with_the_panel_address(tmp_path: Path) -> None:
    only = check_ports(_proc(tmp_path / "a", ANY_8790))
    assert only.status is Status.OK
    assert only.detail.startswith("panel address 127.0.0.1:8790")
    assert "in the container the service listens on 0.0.0.0:8790, as expected" in only.detail
    assert "remote access only through the HTTPS public URL" in only.detail
    assert "other listening ports" not in only.detail
    assert "opened none of these" not in only.detail


def test_other_listening_ports_are_a_warning_mia_did_not_open(tmp_path: Path) -> None:
    # P24.61 (OPS-12): was INFO in P24.40; another listener is a warning naming what MIA opened and what not
    check = check_ports(_proc(tmp_path / "b", ANY_8790, SSH_22))
    assert check.status is Status.WARN
    assert check.detail.startswith("panel address 127.0.0.1:8790")
    assert "other listening ports in this container: 22" in check.detail
    assert (
        "other listening ports in this container: 22. MIA listens only on 8790 and opened none of these;"
        " if you did not start them, check what else runs in this container or whether it shares the"
        " host network"
    ) in check.detail


# --- P24.81: loopback listeners (Docker's embedded DNS on 127.0.0.11) are not reachable, so not a warning --

DOCKER_DNS = "   2: 0B00007F:A8AB 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0\n"
HEADER6 = "  sl  local_address                         remote_address                        st\n"
LOOPBACK6_5432 = (
    "   0: 00000000000000000000000001000000:1538 00000000000000000000000000000000:0000 0A"
    " 00000000:00000000 00:00000000 00000000 10001\n"
)


def test_dockers_dns_listener_is_not_a_warning(tmp_path: Path) -> None:
    check = check_ports(_proc(tmp_path / "d", ANY_8790, DOCKER_DNS))
    assert check.status is Status.OK
    assert "other listening ports" not in check.detail
    assert "43179" not in check.detail


def test_a_loopback_tcp6_listener_is_not_a_warning(tmp_path: Path) -> None:
    root = _proc(tmp_path / "e", ANY_8790)
    (root / "net" / "tcp6").write_text(HEADER6 + LOOPBACK6_5432, encoding="utf-8")
    check = check_ports(root)
    assert check.status is Status.OK
    assert "5432" not in check.detail


def test_a_reachable_listener_next_to_dockers_dns_still_warns(tmp_path: Path) -> None:
    check = check_ports(_proc(tmp_path / "f", ANY_8790, SSH_22, DOCKER_DNS))
    assert check.status is Status.WARN
    assert "other listening ports in this container: 22. MIA listens only on 8790" in check.detail
    assert "43179" not in check.detail


def test_the_ports_row_names_mia_local_url_first(tmp_path: Path) -> None:
    proc = _proc(tmp_path / "c", ANY_8790)
    report = run_doctor(
        tmp_path / "data",
        tmp_path / "key",
        environ={"MIA_LOCAL_URL": "http://127.0.0.1:9000"},
        clock_probe=lambda: True,
        proc=proc,
    )
    ports = next(c for c in report.checks if c.name == "ports")
    assert ports.detail.startswith("panel address 127.0.0.1:9000")


def test_the_key_check_shows_the_startup_line_for_an_unreadable_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P24.78: `mia doctor` and `system_doctor` name the same file, owner and fix as the start
    key = tmp_path / "mia_master_key"
    key.write_bytes(bytes(32))
    key.chmod(0o400)
    st = key.stat()
    real = Path.read_bytes

    def read_bytes(self: Path) -> bytes:
        if self == key:
            raise PermissionError(13, "Permission denied")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    report = run_doctor(tmp_path / "data", key, environ={}, clock_probe=lambda: True, proc=tmp_path)
    check = next(c for c in report.checks if c.name == "master key")
    assert check.status is Status.FAIL
    assert check.detail == (
        f"MIA cannot start: it runs as uid 10001 and cannot read the master key file {key} "
        f"(owner uid {st.st_uid}, mode {stat.S_IMODE(st.st_mode):04o}). It is the path MIA was given "
        "(MIA_MASTER_KEY_PATH or --key-file), as MIA sees it; in a container the file can have another path "
        "on the host. Make uid 10001 the owner of that file. MIA starts on its next restart."
    )


# --- P24.85: the built-in ECB pull waits for the first real source ----------------------------------------


def test_a_demo_install_without_ecb_pulls_reports_that_mia_calls_no_ecb_host(tmp_path: Path) -> None:
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.doctor import check_reference_rates
    from mia.state.builtin import ensure_builtin_connections
    from mia.state.settings import set_setting
    from mia.state.setup import MODE_KEY

    engine = open_state(tmp_path / "state.sqlite")
    try:
        ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()})
        set_setting(engine, MODE_KEY, "demo")
        check = check_reference_rates(engine)
        assert check.status is Status.INFO
        assert check.detail == (
            "off: this install holds no real source yet, so MIA calls no ECB host; "
            "demo answers use the demo's sample rates"
        )
    finally:
        engine.dispose()


def test_a_demo_install_with_earlier_ecb_pulls_warns_and_names_them(tmp_path: Path) -> None:
    """The walkthrough install: chunks pulled before the demo was chosen replace the sample rates."""
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.doctor import check_reference_rates
    from mia.state.builtin import BUILTIN_ECB_FX, ensure_builtin_connections
    from mia.state.settings import set_setting
    from mia.state.setup import MODE_KEY

    engine = open_state(tmp_path / "state.sqlite")
    try:
        ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()})
        _pull(engine, BUILTIN_ECB_FX, "daily_rates", T0)
        set_setting(engine, MODE_KEY, "demo")
        check = check_reference_rates(engine)
        assert check.status is Status.WARN
        assert "1 pull from data-api.ecb.europa.eu finished before the demo was chosen" in check.detail
        assert "its rates replace the demo's sample rates" in check.detail
        _pull(engine, BUILTIN_ECB_FX, "daily_rates", T0 + timedelta(minutes=5))
        check = check_reference_rates(engine)
        assert check.status is Status.WARN
        assert "2 pulls from data-api.ecb.europa.eu finished before the demo was chosen" in check.detail
        assert "their rates replace the demo's sample rates in core.fx_rates" in check.detail
    finally:
        engine.dispose()


@pytest.mark.parametrize("mode", [None, "connect"])
def test_an_install_without_a_source_and_without_the_demo_is_not_told_about_the_demo(
    tmp_path: Path, mode: str | None
) -> None:
    """P24.85 pre-merge review: an earlier version pulled ECB rates before any source was connected. Off a
    demo install the line says the pull is off and the earlier pulls stay; it names no demo."""
    from mia.connectors.ecb_fx import EcbFxConnector
    from mia.doctor import check_reference_rates
    from mia.state.builtin import BUILTIN_ECB_FX, ensure_builtin_connections
    from mia.state.settings import set_setting
    from mia.state.setup import MODE_KEY

    engine = open_state(tmp_path / "state.sqlite")
    try:
        ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()})
        if mode is not None:
            set_setting(engine, MODE_KEY, mode)
        check = check_reference_rates(engine)
        assert check.status is Status.INFO
        assert check.detail == (
            "off until the first real source is connected: this install holds no real source yet, so MIA "
            "calls no ECB host"
        )
        _pull(engine, BUILTIN_ECB_FX, "daily_rates", T0)
        assert "; 1 earlier pull from data-api.ecb.europa.eu stays in the lake (last " in (
            check_reference_rates(engine).detail
        )
        _pull(engine, BUILTIN_ECB_FX, "daily_rates", T0 + timedelta(minutes=5))
        check = check_reference_rates(engine)
        assert check.status is Status.INFO
        assert check.detail.startswith(
            "off until the first real source is connected: this install holds no real source yet, so MIA "
            "calls no ECB host; 2 earlier pulls from data-api.ecb.europa.eu stay in the lake (last "
        )
        assert "demo" not in check.detail
    finally:
        engine.dispose()
