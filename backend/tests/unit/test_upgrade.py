# SPDX-License-Identifier: AGPL-3.0-only

"""The upgrade path's pieces (P10.06): SemVer order, the lake format record, rollback instructions and the
opt-in update check's answer handling. The J-10 flow itself is
tests/scenarios/test_scn_backup_restore_upgrade.py."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import mia.upgrade
from mia.connectors.base import Request, Response
from mia.connectors.base.releases import Release, ReleaseCheckError, latest_release
from mia.state import open_state
from mia.state.settings import UPDATE_LATEST_KEY, get_setting, set_update_check_enabled
from mia.upgrade import (
    LAKE_FORMAT_FILE,
    UpgradeError,
    check_for_update,
    is_newer,
    lake_format,
    prepare_startup,
    rollback_instructions,
    semver_key,
    write_lake_format,
)


@pytest.mark.parametrize(
    ("older", "newer"),
    [("0.9.9", "0.10.0"), ("1.0.0-rc.1", "1.0.0"), ("1.0.0-alpha", "1.0.0-alpha.1"), ("1.0.0-2", "1.0.0-a")],
)
def test_semver_order(older: str, newer: str) -> None:
    assert semver_key(older) < semver_key(newer)
    assert is_newer(newer, older)
    assert not is_newer(older, newer)


def test_a_malformed_version_is_never_newer() -> None:
    with pytest.raises(ValueError, match="SemVer"):
        semver_key("latest")
    assert not is_newer("latest", "1.0.0")


def test_lake_format_record(tmp_path: Path) -> None:
    lake = tmp_path / "lake"
    assert lake_format(lake) is None
    write_lake_format(lake)
    assert lake_format(lake) == 1
    assert (lake / LAKE_FORMAT_FILE).stat().st_mode & 0o222 == 0  # read-only like every lake file
    (lake / LAKE_FORMAT_FILE).chmod(0o600)
    (lake / LAKE_FORMAT_FILE).write_text('{"lake_format_version": "one"}', encoding="utf-8")
    with pytest.raises(UpgradeError, match="no valid"):
        lake_format(lake)


def test_a_fresh_data_folder_is_no_upgrade(tmp_path: Path) -> None:
    report = prepare_startup(tmp_path / "data")
    assert not report.upgraded
    assert lake_format(tmp_path / "data" / "lake") == 1


def test_rollback_instructions_name_the_image() -> None:
    text = rollback_instructions("1.2.3", Path("/data/backups/mia-backup-x.tar"))
    assert "ghcr.io/bubiapps-ltd/mia:1.2.3" in text
    assert "mia restore /data/backups/mia-backup-x.tar" in text
    assert "<the version you ran before>" in rollback_instructions(None, None)


NOW = datetime(2026, 10, 31, 12, tzinfo=UTC)


async def test_update_check_records_the_answer_and_waits_a_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mia.upgrade, "__version__", "1.0.0")
    calls: list[int] = []

    async def fetch() -> Release:
        calls.append(1)
        return Release("1.1.0", "https://github.com/BubiApps-LTD/mia/releases/tag/v1.1.0")

    engine = open_state(tmp_path / "state.sqlite")
    try:
        assert await check_for_update(engine, fetch=fetch, clock=lambda: NOW) is None  # off by default
        assert calls == []
        set_update_check_enabled(engine, True)
        answer = await check_for_update(engine, fetch=fetch, clock=lambda: NOW, every=timedelta(days=1))
        assert answer == {
            "checked_at": "2026-10-31T12:00:00Z",
            "version": "1.1.0",
            "url": "https://github.com/BubiApps-LTD/mia/releases/tag/v1.1.0",
            "newer": True,
        }
        assert get_setting(engine, UPDATE_LATEST_KEY) == answer
        later = NOW + timedelta(hours=23)
        assert (
            await check_for_update(engine, fetch=fetch, clock=lambda: later, every=timedelta(days=1)) is None
        )
        assert len(calls) == 1
        next_day = NOW + timedelta(days=1)
        assert await check_for_update(engine, fetch=fetch, clock=lambda: next_day, every=timedelta(days=1))
        assert len(calls) == 2

        async def broken() -> Release:
            raise ReleaseCheckError("the release feed answered HTTP 404")

        failed = await check_for_update(engine, fetch=broken, clock=lambda: NOW)
        assert failed == {"checked_at": "2026-10-31T12:00:00Z", "error": "the release feed answered HTTP 404"}
    finally:
        engine.dispose()


async def test_release_feed_parsing() -> None:
    async def ok(request: Request) -> Response:
        return Response(200, {"tag_name": "v2.0.1", "html_url": "https://github.com/BubiApps-LTD/mia/r"})

    assert await latest_release(ok) == Release("2.0.1", "https://github.com/BubiApps-LTD/mia/r")

    async def odd(request: Request) -> Response:
        return Response(200, {"tag_name": "nightly", "html_url": "https://evil.example/"})

    with pytest.raises(ReleaseCheckError, match="SemVer"):
        await latest_release(odd)

    async def gone(request: Request) -> Response:
        return Response(404, b"{}")

    with pytest.raises(ReleaseCheckError):
        await latest_release(gone)
