# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P2.09: the Settings page API on the real app.

The public URL is HTTPS only (S-09) and the MCP host allowlist follows it at once; the backup count, the
deep mode retention and lake compaction are stored in ``state.sqlite``; the update check is off by default;
the security section shows the master key's id, source and rotation state with the rotate command but never
key material (U-08); the logs view returns the newest redacted records of the process (S-01); "about" names
the version and the license. Every route needs a session, and every change the CSRF token.
"""

import logging
import os
import resource
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from mia import __version__
from mia.app import create_app
from mia.backup import local_backups
from mia.connectors.ecb_fx import EcbFxConnector
from mia.connectors.revenuecat import RevenueCatConnector
from mia.manage.settings import backup_settings
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state import SqliteRecordStore
from mia.state.builtin import BUILTIN_ECB_FX, ensure_builtin_connections
from mia.state.demo import mark_demo_connections
from mia.state.migrations import head_revision
from mia.state.projects import ProjectStore
from mia.state.schema import jobs
from mia.state.settings import (
    LAST_UPGRADE_KEY,
    UPDATE_LATEST_KEY,
    backup_keep,
    compaction_enabled,
    deep_mode_retention_months,
    public_url,
    set_setting,
    set_update_check_enabled,
    update_check_enabled,
)
from mia.state.setup import MODE_KEY
from mia.vault.envelope import KeyFence
from mia.vault.redact import REDACTOR
from tests._admin_setup import setup_code

PASSWORD = "correct horse battery staple"  # noqa: S105 - a test password


def _csrf(client: TestClient) -> dict[str, str]:
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return {CSRF_HEADER: csrf_token(token)}


def _put(client: TestClient, path: str, body: Any) -> Any:
    return client.put(f"/api/settings/{path}", json=body, headers=_csrf(client))


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        yield c


def _engine(client: TestClient) -> Any:
    return client.app.state.state_engine  # type: ignore[attr-defined]


def test_routes_need_a_session_and_csrf() -> None:
    with TestClient(create_app()) as c:
        assert c.get("/api/settings").status_code == 401
        assert c.get("/api/settings/logs").status_code == 401
        for path in ("public-url", "backups", "retention", "update-check"):
            assert c.put(f"/api/settings/{path}", json={}).status_code == 401, path
        assert c.post("/api/settings/backups/run").status_code == 401  # P24.39
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        assert c.put("/api/settings/update-check", json={"enabled": True}).status_code == 403
        assert update_check_enabled(c.app.state.state_engine) is False  # type: ignore[attr-defined]


def test_defaults(client: TestClient, data_dir: Path, master_key_file: Path) -> None:
    body = client.get("/api/settings").json()
    assert body["public_url"] == {
        "public_url": None,
        "mcp_endpoint": "http://127.0.0.1:8790/mcp",
        "local_url": "http://127.0.0.1:8790",
    }
    assert body["backups"] == {
        "keep": 7,
        "max_keep": 90,
        "directory": str(data_dir / "backups"),
        "files": [],
        "schedule": "off",  # P24.39: the test app runs no scheduler
        "next_after": None,
    }
    assert body["retention"] == {"deep_mode_months": 25, "max_deep_mode_months": 120, "compaction": True}
    assert body["update_check"] == _no_answer(False)  # off by default (U-05)
    assert body["security"]["totp_enabled"] is False
    key = body["security"]["master_key"]
    assert key["source"] == "file"
    assert key["path"] == str(master_key_file)
    assert key["key_id"].startswith("mk_")
    assert key["rotation"] == "ready"
    assert key["rotate_command"] == "docker exec mia mia rotate-key --keep-old-key"
    assert body["about"] == {
        "name": "MIA",
        "version": __version__,
        "license": "AGPL-3.0-only",
        "data_dir": str(data_dir),
        "state_revision": head_revision(),
        "generation": None,
        "published_at": None,
        "lake_format_version": 1,
        "last_upgrade": None,
        "open_file_limit": resource.getrlimit(resource.RLIMIT_NOFILE)[0],
        "open_file_warning": None,
    }


def test_about_warns_when_the_hard_open_file_limit_is_low(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P11.29: below a hard nofile of 65,536 a lake of many pull files may not open; About says so.
    monkeypatch.setattr(resource, "getrlimit", lambda _kind: (4096, 4096))
    about = client.get("/api/settings").json()["about"]
    assert about["open_file_limit"] == 4096
    assert "open-file limit of this server is 4096" in about["open_file_warning"]
    assert "ulimits" in about["open_file_warning"]


def test_the_key_material_never_appears(client: TestClient, master_key_file: Path) -> None:
    material = master_key_file.read_bytes()
    text = client.get("/api/settings").text
    assert material.hex() not in text
    assert material.hex().upper() not in text


def test_public_url_is_https_only_and_feeds_the_mcp_allowlist(client: TestClient) -> None:
    refused = _put(client, "public-url", {"public_url": "http://mia.example.com"})
    assert refused.status_code == 422
    assert "https" in refused.json()["detail"]
    assert _put(client, "public-url", {"public_url": "https://u:p@mia.example.com"}).status_code == 422
    assert _put(client, "public-url", {"public_url": "https://mia.example.com/panel"}).status_code == 422
    assert public_url(_engine(client)) is None

    saved = _put(client, "public-url", {"public_url": "  https://MIA.example.com:443/ "})
    assert saved.status_code == 200
    assert saved.json() == {
        "public_url": "https://mia.example.com",
        "mcp_endpoint": "https://mia.example.com/mcp",
        "local_url": "http://127.0.0.1:8790",
    }
    security = client.app.state.mcp_server.session_manager.security_settings  # type: ignore[attr-defined]
    assert "mia.example.com" in security.allowed_hosts
    assert "https://mia.example.com" in security.allowed_origins

    cleared = _put(client, "public-url", {"public_url": None})
    assert cleared.json()["public_url"] is None
    assert public_url(_engine(client)) is None
    security = client.app.state.mcp_server.session_manager.security_settings  # type: ignore[attr-defined]
    assert "mia.example.com" not in security.allowed_hosts
    assert _put(client, "public-url", {"public_url": ""}).json()["public_url"] is None


def test_backups_keep_count_and_the_local_backup_list(client: TestClient, data_dir: Path) -> None:
    folder = data_dir / "backups"
    # P14.29: the service start creates the data folder layout, so the backups folder is already there.
    assert folder.is_dir()
    assert [p.name for p in folder.iterdir()] == []
    (folder / "mia-2026-10-29.tar").write_bytes(b"x" * 10)
    (folder / "mia-2026-10-30.tar").write_bytes(b"y" * 20)
    os.utime(folder / "mia-2026-10-29.tar", (1_793_000_000, 1_793_000_000))
    os.utime(folder / "mia-2026-10-30.tar", (1_793_100_000, 1_793_100_000))
    (folder / ".partial").write_bytes(b"z")
    (folder / "nested").mkdir()

    files = client.get("/api/settings").json()["backups"]["files"]
    assert [f["name"] for f in files] == ["mia-2026-10-30.tar", "mia-2026-10-29.tar"]
    assert files[0]["size_bytes"] == 20
    assert files[0]["modified_at"].endswith("Z")

    assert _put(client, "backups", {"keep": 14}).json()["keep"] == 14
    assert backup_keep(_engine(client)) == 14
    for wrong in (0, 91, True, "7"):
        assert _put(client, "backups", {"keep": wrong}).status_code == 422, wrong
    assert backup_keep(_engine(client)) == 14


def test_the_next_backup_follows_the_daily_schedule(client: TestClient, data_dir: Path) -> None:
    """P24.39: next_after is the newest local backup's time plus the daily_backup interval, in UTC."""
    engine, folder = _engine(client), data_dir / "backups"
    empty = backup_settings(engine, data_dir, schedule="daily")
    assert (empty.schedule, empty.next_after) == ("daily", None)  # the first runs when the service starts

    (folder / "mia-backup-20261026T073320Z.tar").write_bytes(b"a")
    (folder / "mia-backup-20261025T073320Z.tar").write_bytes(b"b")
    (folder / "notes.txt").write_bytes(b"not a backup")
    os.utime(folder / "mia-backup-20261026T073320Z.tar", (1_793_000_000, 1_793_000_000))
    os.utime(folder / "mia-backup-20261025T073320Z.tar", (1_792_913_600, 1_792_913_600))
    os.utime(folder / "notes.txt", (1_793_500_000, 1_793_500_000))
    daily = backup_settings(engine, data_dir, schedule="daily")
    assert (daily.schedule, daily.next_after) == ("daily", "2026-10-27T07:33:20Z")

    off = backup_settings(engine, data_dir, schedule="off")
    assert (off.schedule, off.next_after) == ("off", None)
    # create_app(scheduler=False) takes no automatic backup, and the page says so
    body = client.get("/api/settings").json()["backups"]
    assert (body["schedule"], body["next_after"]) == ("off", None)


def test_back_up_now_queues_one_backup_per_generation(data_dir: Path) -> None:
    """P24.39: POST /api/settings/backups/run is backup_create's job, with a session and the CSRF token."""
    with TestClient(create_app()) as c:
        assert c.post("/api/settings/backups/run").status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        assert c.post("/api/settings/backups/run").status_code == 403
        assert local_backups(data_dir) == []

        first = c.post("/api/settings/backups/run", headers=_csrf(c))
        assert first.status_code == 200
        body = first.json()
        job = body["job"]
        assert (body["queued"], job["status"], job["requested_by"]) == (True, "queued", "panel")
        jobs = c.app.state.backup_jobs  # type: ignore[attr-defined]
        done = jobs.wait(30)
        assert done is not None
        assert done.status == "done"
        assert [p.name for p in local_backups(data_dir)] == [done.file]

        again = c.post("/api/settings/backups/run", headers=_csrf(c)).json()
        assert (again["queued"], again["job"]["status"], again["job"]["file"]) == (False, "done", done.file)
        assert len(local_backups(data_dir)) == 1


def test_the_backup_job_is_read_back_until_it_ends(data_dir: Path) -> None:
    """P24 review r1: Back up now answered once ('Backup queued') and the page never learnt the job's end;
    GET /api/settings/backups is backups_list's read (the newest job and the archives) for the page to
    poll."""
    with TestClient(create_app()) as c:
        assert c.get("/api/settings/backups").status_code == 401
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        before = c.get("/api/settings/backups")
        assert before.status_code == 200
        assert (before.json()["job"], before.json()["backups"]["files"]) == (None, [])
        assert c.post("/api/settings/backups/run", headers=_csrf(c)).status_code == 200
        done = c.app.state.backup_jobs.wait(30)  # type: ignore[attr-defined]
        assert done is not None
        assert done.status == "done"
        body = c.get("/api/settings/backups").json()
        assert (body["job"]["status"], body["job"]["file"], body["job"]["requested_by"]) == (
            "done",
            done.file,
            "panel",
        )
        assert [f["name"] for f in body["backups"]["files"]] == [done.file]


def test_back_up_now_reads_back_the_job_it_started(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P24.47: the page polled the newest job, so an agent's retry replaced the watched job and the panel's
    own failure was never shown. Every queued job has an ``id``; GET /api/settings/backups?job=<id> reads
    that job, the newest job without it, and null for an id this service does not know."""
    import mia.manage.ops as ops
    from mia.backup import BackupError, create_backup

    real = create_backup
    calls: list[Path] = []

    def first_fails(folder: Path) -> Any:
        calls.append(folder)
        if len(calls) == 1:
            raise BackupError("no space left on the backup disk")
        return real(folder)

    monkeypatch.setattr(ops, "create_backup", first_fails)
    with TestClient(create_app()) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        jobs = c.app.state.backup_jobs  # type: ignore[attr-defined]
        mine = c.post("/api/settings/backups/run", headers=_csrf(c)).json()["job"]
        assert isinstance(mine["id"], str)
        assert mine["id"]
        failed = jobs.wait(30)
        assert failed is not None
        assert (failed.id, failed.status) == (mine["id"], "failed")

        # an agent's backup_create retry queues the next job, which replaces the newest one
        retry = jobs.request(_engine(c), data_dir, "mcp:tok-admin")
        assert retry.queued is True
        assert retry.job.id not in (None, mine["id"])
        retried = jobs.wait(30)
        assert retried is not None
        assert retried.status == "done"

        newest = c.get("/api/settings/backups").json()["job"]
        assert (newest["id"], newest["status"]) == (retry.job.id, "done")
        own = c.get("/api/settings/backups", params={"job": mine["id"]}).json()["job"]
        assert (own["id"], own["status"], own["requested_by"]) == (mine["id"], "failed", "panel")
        assert "no space left on the backup disk" in own["error"]
        unknown = c.get("/api/settings/backups", params={"job": "not-a-job"})
        assert unknown.status_code == 200
        assert unknown.json()["job"] is None

        # Back up now again in this generation queues nothing and answers the agent's done job, by its id
        again = c.post("/api/settings/backups/run", headers=_csrf(c)).json()
        assert (again["queued"], again["job"]["status"], again["job"]["id"]) == (False, "done", retry.job.id)


def test_retention_and_compaction(client: TestClient) -> None:
    saved = _put(client, "retention", {"deep_mode_months": 13, "compaction": False})
    assert saved.status_code == 200
    assert saved.json() == {"deep_mode_months": 13, "max_deep_mode_months": 120, "compaction": False}
    assert deep_mode_retention_months(_engine(client)) == 13
    assert compaction_enabled(_engine(client)) is False
    assert _put(client, "retention", {"deep_mode_months": 0, "compaction": True}).status_code == 422
    assert _put(client, "retention", {"deep_mode_months": 13}).status_code == 422
    assert deep_mode_retention_months(_engine(client)) == 13


def _no_answer(enabled: bool) -> dict[str, object]:
    return {
        "enabled": enabled,
        "latest_version": None,
        "newer": None,
        "release_url": None,
        "checked_at": None,
        "error": None,
    }


def test_update_check_is_opt_in(client: TestClient) -> None:
    assert _put(client, "update-check", {"enabled": True}).json() == _no_answer(True)
    assert update_check_enabled(_engine(client)) is True
    assert client.get("/api/settings").json()["update_check"] == _no_answer(True)
    assert _put(client, "update-check", {"enabled": False}).json() == _no_answer(False)
    assert update_check_enabled(_engine(client)) is False


def test_the_last_update_answer_and_upgrade_are_shown(client: TestClient) -> None:
    engine = _engine(client)
    set_update_check_enabled(engine, True)
    answer = {
        "checked_at": "2026-10-31T12:00:00Z",
        "version": "1.1.0",
        "url": "https://github.com/x",
        "newer": True,
    }
    set_setting(engine, UPDATE_LATEST_KEY, answer)
    set_setting(
        engine,
        LAST_UPGRADE_KEY,
        {"from": "1.0.0", "to": "1.1.0", "at": "2026-10-31T09:00:00Z", "backup": "mia-backup-x.tar"},
    )
    body = client.get("/api/settings").json()
    assert body["update_check"] == {
        "enabled": True,
        "latest_version": "1.1.0",
        "newer": True,
        "release_url": "https://github.com/x",
        "checked_at": "2026-10-31T12:00:00Z",
        "error": None,
    }
    assert body["about"]["last_upgrade"] == (
        "1.0.0 -> 1.1.0 at 2026-10-31T09:00:00Z, pre-upgrade backup mia-backup-x.tar"
    )


def test_totp_state_follows_the_auth_routes(client: TestClient) -> None:
    from mia.panel_api.security import totp_code

    enrollment = client.post(
        "/api/auth/totp/setup", json={"password": PASSWORD}, headers=_csrf(client)
    ).json()
    import time

    code = totp_code(enrollment["secret"], int(time.time()) // 30)
    assert client.post("/api/auth/totp/enable", json={"code": code}, headers=_csrf(client)).status_code == 204
    assert client.get("/api/settings").json()["security"]["totp_enabled"] is True


def test_rotation_state_and_command(client: TestClient, data_dir: Path) -> None:
    store = SqliteRecordStore(_engine(client))
    key_id = client.get("/api/settings").json()["security"]["master_key"]["key_id"]
    store.set_fence(KeyFence(active_key_id=key_id, rotating_to="mk_0000000000000000"))
    assert client.get("/api/settings").json()["security"]["master_key"]["rotation"] == "rotating"
    store.set_fence(KeyFence(active_key_id="mk_0000000000000000"))
    assert client.get("/api/settings").json()["security"]["master_key"]["rotation"] == "restart_required"
    store.set_fence(KeyFence(active_key_id=key_id))
    assert client.get("/api/settings").json()["security"]["master_key"]["rotation"] == "ready"


def test_a_read_only_key_folder_stages_the_new_key_on_the_data_volume(
    tmp_path: Path, data_dir: Path, master_key_file: Path
) -> None:
    folder = tmp_path / "secrets"
    folder.mkdir()
    key = folder / "mia_master_key"
    key.write_bytes(master_key_file.read_bytes())
    key.chmod(0o400)
    folder.chmod(0o500)
    try:
        if os.access(folder, os.W_OK):
            pytest.skip("running as a user that can write any folder")
        with TestClient(create_app(master_key_path=key)) as c:
            assert (
                c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code
                == 201
            )
            command = c.get("/api/settings").json()["security"]["master_key"]["rotate_command"]
        assert command == (
            f"docker exec mia mia rotate-key --keep-old-key --new-key-file {data_dir / 'mia_master_key.new'}"
        )
    finally:
        folder.chmod(0o700)


def test_an_environment_key_cannot_be_rotated_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, master_key_file: Path
) -> None:
    import base64

    monkeypatch.setenv("MIA_MASTER_KEY", base64.b64encode(master_key_file.read_bytes()).decode())
    with TestClient(create_app(master_key_path=tmp_path / "missing" / "key")) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        key = c.get("/api/settings").json()["security"]["master_key"]
    assert key["source"] == "environment"
    assert key["rotation"] == "environment"
    assert key["rotate_command"] is None


def test_logs_show_the_newest_redacted_records(client: TestClient) -> None:
    secret = "canary-settings-logs-4f1b9c"  # noqa: S105 - a planted test value
    REDACTOR.register(secret)
    logger = logging.getLogger("mia.test.settings")
    logger.warning("first <b>record</b>")
    logger.error("leaked %s", secret)
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("with a traceback")
    logger.info("below the default level of the logger")

    body = client.get("/api/settings/logs").json()
    assert body["capacity"] == 1000
    mine = [r for r in body["records"] if r["logger"] == "mia.test.settings"]
    assert [r["level"] for r in mine] == ["ERROR", "ERROR", "WARNING"]  # newest first
    assert "ValueError: boom" in mine[0]["message"]
    assert mine[1]["message"] == "leaked [REDACTED]"
    assert mine[2]["message"] == "first <b>record</b>"
    assert secret not in client.get("/api/settings/logs?level=DEBUG").text

    errors = client.get("/api/settings/logs", params={"level": "ERROR", "limit": 1}).json()["records"]
    assert len(errors) == 1
    assert errors[0]["level"] in ("ERROR", "CRITICAL")
    assert client.get("/api/settings/logs", params={"level": "LOUD"}).status_code == 422
    assert client.get("/api/settings/logs", params={"limit": 0}).status_code == 422


def test_the_log_buffer_leaves_with_the_app() -> None:
    root = logging.getLogger()
    before = list(root.handlers)
    with TestClient(create_app()):
        assert len(root.handlers) == len(before) + 1
    assert root.handlers == before


# --- P24.41: the outbound hosts per source -------------------------------------------------------------


def _pull(engine: Any, job_id: int, source_id: str, status: str, finished: str, kind: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            insert(jobs).values(
                job_id=job_id,
                kind="pull",
                source_id=source_id,
                stream="overview",
                priority=10,
                status=status,
                attempts=1,
                not_before="2026-12-01T00:00:00.000000Z",
                dedupe_key=f"pull:{job_id}",
                created_at="2026-12-01T00:00:00.000000Z",
                started_at="2026-12-01T00:00:00.000000Z",
                finished_at=finished,
                error=None if status == "done" else "host 'evil.example' is not in egress_domains",
                error_kind=kind,
            )
        )


def _rows(client: TestClient) -> dict[str, Any]:
    return {row["source"]: row for row in client.get("/api/settings").json()["outbound"]}


def test_outbound_lists_the_allowed_hosts_per_source(client: TestClient) -> None:
    engine = _engine(client)
    # without a connection (this test app runs no scheduler, so it adds no built-in connection, like a demo
    # install): only the ECB rates, which then call nowhere and read Off, and the update check, off by default
    rows = _rows(client)
    assert list(rows) == ["ecb_fx", "update_check"]
    assert rows["ecb_fx"] == {
        "source": "ecb_fx",
        "display_name": "ECB exchange rates (built-in)",
        "hosts": ["data-api.ecb.europa.eu"],
        "connections": 0,
        "last_pull_finished_at": None,
        "on": False,
        "off_reason": "no_source_yet",  # P24.85: no real source yet, so the built-in pull waits
        "refused": [],
        "host_reasons": {},
    }
    assert rows["update_check"] == {
        "source": "update_check",
        "display_name": "Update check",
        "hosts": ["api.github.com"],
        "connections": 0,
        "last_pull_finished_at": None,
        "on": False,
        "off_reason": "switched_off",
        "refused": [],
        "host_reasons": {},
    }

    projects = ProjectStore(engine)
    projects.create_project("Kashbok", project_id="prj-k")
    projects.add_connection(
        "rc-1", source="revenuecat", level="project", display_name="RC", owner_project_id="prj-k"
    )
    _pull(engine, 1, "rc-1", "done", "2026-12-20T08:00:00.000000Z", None)
    set_update_check_enabled(engine, True)
    set_setting(engine, UPDATE_LATEST_KEY, {"checked_at": "2026-12-21T07:00:00Z", "version": "1.0.0"})
    rows = _rows(client)
    assert list(rows) == ["ecb_fx", "revenuecat", "update_check"]
    assert rows["revenuecat"] == {
        "source": "revenuecat",
        "display_name": "RevenueCat",
        "hosts": sorted(RevenueCatConnector().spec.egress_domains),
        "connections": 1,
        "last_pull_finished_at": "2026-12-20T08:00:00Z",
        "on": True,
        "off_reason": None,
        "refused": [],
        "host_reasons": RevenueCatConnector().spec.egress_reasons,
    }
    assert "api.revenuecat.com" in rows["revenuecat"]["hosts"]
    # P24.62 (U-05): every wildcard host says why it is allowed; an exact host needs no reason
    assert set(rows["revenuecat"]["host_reasons"]) == {"*.amazonaws.com", "*.blob.core.windows.net"}
    assert all(reason.strip() for reason in rows["revenuecat"]["host_reasons"].values())
    assert rows["update_check"]["host_reasons"] == {}
    assert (
        rows["update_check"]["on"],
        rows["update_check"]["off_reason"],
        rows["update_check"]["last_pull_finished_at"],
    ) == (True, None, "2026-12-21T07:00:00Z")
    # no other source without a connection gets a row
    assert "google_ads" not in rows

    # a newer pull blocked for a host not allowed is named; an older done pull stays the last finished
    _pull(engine, 2, "rc-1", "failed", "2026-12-21T09:30:00.000000Z", "egress")
    _pull(engine, 3, "rc-1", "failed", "2026-12-21T10:00:00.000000Z", "auth")
    row = _rows(client)["revenuecat"]
    assert row["refused"] == [{"connection_id": "rc-1", "at": "2026-12-21T09:30:00Z"}]
    assert row["last_pull_finished_at"] == "2026-12-20T08:00:00Z"

    # a later done pull clears it
    _pull(engine, 4, "rc-1", "done", "2026-12-22T11:00:00.000000Z", None)
    row = _rows(client)["revenuecat"]
    assert (row["refused"], row["last_pull_finished_at"]) == ([], "2026-12-22T11:00:00Z")


def test_outbound_built_in_ecb_is_on_with_its_built_in_connection(client: TestClient) -> None:
    """A real install adds the ECB rates' built-in connection at start (P14.06): with a real source (P24.85)
    its row reads on."""
    engine = _engine(client)
    assert ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()}) == [BUILTIN_ECB_FX]
    ProjectStore(engine).add_connection(
        "rc-own", source="revenuecat", level="account", display_name="RC", status="active"
    )
    _pull(engine, 1, BUILTIN_ECB_FX, "done", "2026-12-22T06:00:00.000000Z", None)
    row = _rows(client)["ecb_fx"]
    assert (
        row["display_name"],
        row["connections"],
        row["on"],
        row["off_reason"],
        row["last_pull_finished_at"],
    ) == ("ECB exchange rates (built-in)", 1, True, None, "2026-12-22T06:00:00Z")


# --- P24.55: every Off row says why ------------------------------------------------------------------------


def _state(rows: dict[str, Any], source: str) -> tuple[bool, str | None]:
    return rows[source]["on"], rows[source]["off_reason"]


def test_outbound_demo_rows_are_off_and_say_why(client: TestClient) -> None:
    """A demo install pulls no ECB rates and its demo connections never leave the process: each row reads
    Off with the reason ``demo``, never on. The panel and ``settings_get`` serve the same reason."""
    engine = _engine(client)
    # P24.85: a persistent start adds the built-in before the demo is chosen; its pull still waits
    assert ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()}) == [BUILTIN_ECB_FX]
    set_setting(engine, MODE_KEY, "demo")
    projects = ProjectStore(engine)
    projects.add_connection(
        "conn-meta_ads", source="meta_ads", level="account", display_name="Meta Ads", status="active"
    )
    projects.add_connection(
        "conn-google_ads", source="google_ads", level="account", display_name="Google Ads", status="active"
    )
    mark_demo_connections(engine, ["conn-meta_ads", "conn-google_ads"])
    rows = _rows(client)
    assert _state(rows, "ecb_fx") == (False, "demo")
    assert _state(rows, "meta_ads") == (False, "demo")
    assert _state(rows, "google_ads") == (False, "demo")
    assert _state(rows, "update_check") == (False, "switched_off")

    # one real (non-demo) active connection of the same source turns its row on
    projects.add_connection(
        "ads-own", source="google_ads", level="account", display_name="Own", status="active"
    )
    assert _state(_rows(client), "google_ads") == (True, None)


def test_a_connect_install_with_only_the_builtin_says_no_source_yet(client: TestClient) -> None:
    """P24.85: the built-in connection exists but no real source does: Off, ``no_source_yet``."""
    engine = _engine(client)
    set_setting(engine, MODE_KEY, "connect")
    assert ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()}) == [BUILTIN_ECB_FX]
    assert _state(_rows(client), "ecb_fx") == (False, "no_source_yet")


def test_outbound_real_rows_say_why_they_are_off(client: TestClient) -> None:
    engine = _engine(client)
    # P24.85: a connect-mode install with no source: the built-in waits for the first real source, whether
    # or not its connection exists
    set_setting(engine, MODE_KEY, "connect")
    assert _state(_rows(client), "ecb_fx") == (False, "no_source_yet")
    projects = ProjectStore(engine)
    projects.add_connection(
        "rc-gone", source="revenuecat", level="account", display_name="RC", status="disconnected"
    )
    projects.add_connection(
        "asc-new", source="app_store_connect", level="account", display_name="ASC", status="untested"
    )
    rows = _rows(client)
    assert _state(rows, "revenuecat") == (False, "no_active_connection")
    assert _state(rows, "app_store_connect") == (False, "no_active_connection")
    # a real install before the scheduler added the built-in connection
    assert _state(rows, "ecb_fx") == (False, "not_added")
    # the built-in active: on, no reason
    ensure_builtin_connections(engine, {"ecb_fx": EcbFxConnector()})
    assert _state(_rows(client), "ecb_fx") == (True, None)
    # a disconnected built-in has a connection, so it is not "not added"
    projects.set_connection_status(BUILTIN_ECB_FX, "disconnected")
    assert _state(_rows(client), "ecb_fx") == (False, "no_active_connection")
    set_update_check_enabled(engine, True)
    assert _state(_rows(client), "update_check") == (True, None)
    set_update_check_enabled(engine, False)
    assert _state(_rows(client), "update_check") == (False, "switched_off")
