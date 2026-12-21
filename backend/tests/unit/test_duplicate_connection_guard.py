# SPDX-License-Identifier: AGPL-3.0-only

"""P11.49: the duplicate connection guard.

The pilot owner connected the same GA4 service account twice; the unbound copy failed 7 feeds for good.
Now "Test and save" compares a salted hash of the tested key's identity (service-account ``client_email``
plus the ids typed in visible fields) with the source's connections in the same owner scope, answers 409
"Already connected as <name>" and saves nothing, until the owner picks "Replace key" (that connection) or
"Add anyway". The hash never holds the key or the ``client_email`` (U-08), and a project never matches
another project's connection (U-09).
"""

import importlib.util
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import select

from mia.app import create_app
from mia.connectors.base.spec import ConnectorSpec, load_spec, parse_spec
from mia.panel_api.sources import _identity_parts
from mia.state.db import create_state_engine
from mia.state.identity import IDENTITY_SALT_KEY
from mia.state.migrations import _config, upgrade_engine
from mia.state.projects import ProjectStore
from mia.state.schema import connections, settings
from tests._admin_setup import setup_code
from tests.unit.test_source_cards_api import (
    PASSWORD,
    FakeCardConnector,
    _post,
    _raw,
    _sealed,
    revenue_spec,
)

BACKEND = Path(__file__).resolve().parents[2]
GA4 = BACKEND / "mia" / "connectors" / "ga4" / "connector.yaml"
EMAIL = "mia-reader@snap-notes.iam.gserviceaccount.com"
OTHER_EMAIL = "mia-reader@run-club.iam.gserviceaccount.com"


def _key(email: str = EMAIL, private_key: str = "fake-private-key-AAAA") -> str:
    """A fake service-account JSON key (no real credential)."""
    return json.dumps(
        {
            "type": "service_account",
            "project_id": "snap-notes",
            "private_key": private_key,
            "client_email": email,
        }
    )


def ga4_spec() -> ConnectorSpec:
    return load_spec(GA4)


def project_sa_spec() -> ConnectorSpec:
    """A project-level source keyed by a service account: the U-09 case."""
    raw = _raw()
    raw.update(id="example_store", display_name="Example Store", category="store")
    raw["connection_level"] = "project"
    raw["auth"]["type"] = "service_account"
    raw["auth"]["credential_schema"] = {
        "type": "object",
        "required": ["service_account_json", "bucket"],
        "properties": {
            "service_account_json": {"type": "string", "title": "Key", "writeOnly": True},
            "bucket": {"type": "string", "title": "Bucket"},
        },
    }
    return parse_spec(raw, "store")


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app()
    app.state.source_connectors = {
        s.id: FakeCardConnector(s) for s in (ga4_spec(), project_sa_spec(), revenue_spec())
    }
    with TestClient(app) as c:
        assert (
            c.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(c)}).status_code == 201
        )
        store = ProjectStore(c.app.state.state_engine)  # type: ignore[attr-defined]
        store.create_project("Snap Notes", project_id="p-snap")
        store.create_project("Run Club", project_id="p-run")
        yield c


def _ids(client: TestClient) -> list[str]:
    store = ProjectStore(client.app.state.state_engine)  # type: ignore[attr-defined]
    return sorted(c.connection_id for c in store.snapshot().connections)


def _hashes(client: TestClient) -> dict[str, str | None]:
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    with engine.connect() as conn:
        rows = conn.execute(select(connections.c.connection_id, connections.c.identity_hash)).all()
    return {r.connection_id: r.identity_hash for r in rows}


def _connect(client: TestClient, body: dict[str, Any], source: str = "ga4") -> Any:
    return _post(client, f"/api/sources/{source}/connect", body)


def test_the_same_key_twice_answers_409_and_saves_nothing(client: TestClient) -> None:
    first = _connect(client, {"display_name": "GA4 Snap", "values": {"service_account_json": _key()}})
    assert first.status_code == 200, first.text
    existing = first.json()["connection_id"]
    again = _connect(client, {"display_name": "GA4 again", "values": {"service_account_json": _key()}})
    assert again.status_code == 409, again.text
    assert again.json() == {
        "detail": {
            "message": "Already connected as GA4 Snap",
            "connection_id": existing,
            "display_name": "GA4 Snap",
        }
    }
    assert _ids(client) == [existing]  # no second row
    # the e-mail is compared case-insensitively; a new private key of the same account is the same identity
    variant = _key(EMAIL.upper(), private_key="fake-private-key-BBBB")
    assert (
        _connect(client, {"display_name": "x", "values": {"service_account_json": variant}}).status_code
        == 409
    )
    assert _ids(client) == [existing]


def test_add_anyway_creates_the_second_connection(client: TestClient) -> None:
    _connect(client, {"display_name": "GA4 Snap", "values": {"service_account_json": _key()}})
    added = _connect(
        client,
        {"display_name": "GA4 copy", "values": {"service_account_json": _key()}, "allow_duplicate": True},
    )
    assert added.status_code == 200, added.text
    assert added.json()["ok"] is True
    assert len(_ids(client)) == 2


def test_replace_key_targets_the_existing_connection(client: TestClient) -> None:
    existing = _connect(client, {"display_name": "GA4 Snap", "values": {"service_account_json": _key()}})
    connection_id = existing.json()["connection_id"]
    new_key = _key(private_key="fake-private-key-CCCC")
    refused = _connect(client, {"display_name": "GA4 again", "values": {"service_account_json": new_key}})
    target = refused.json()["detail"]["connection_id"]
    replaced = _connect(client, {"connection_id": target, "values": {"service_account_json": new_key}})
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["connection_id"] == connection_id
    assert "CCCC" in _sealed(client, connection_id)
    assert _ids(client) == [connection_id]


def test_a_different_key_connects_normally(client: TestClient) -> None:
    _connect(client, {"display_name": "GA4 Snap", "values": {"service_account_json": _key()}})
    other = _connect(
        client, {"display_name": "GA4 Run", "values": {"service_account_json": _key(OTHER_EMAIL)}}
    )
    assert other.status_code == 200, other.text
    assert len(_ids(client)) == 2


def test_another_project_never_matches_but_the_same_project_does(client: TestClient) -> None:
    values = {"service_account_json": _key(), "bucket": "gs://snap-reports"}
    body = {"display_name": "Store", "project_id": "p-snap", "values": values}
    assert _connect(client, body, "example_store").status_code == 200
    assert _connect(client, body, "example_store").status_code == 409
    in_run = {"display_name": "Store", "project_id": "p-run", "values": values}
    assert _connect(client, in_run, "example_store").status_code == 200  # U-09: no cross-project match
    # a different visible id (another bucket) of the same service account is another identity
    other_bucket = {**body, "values": {**values, "bucket": "gs://snap-other"}}
    assert _connect(client, other_bucket, "example_store").status_code == 200


def test_the_stored_hash_is_salted_and_holds_no_identity(client: TestClient) -> None:
    created = _connect(client, {"display_name": "GA4 Snap", "values": {"service_account_json": _key()}})
    digest = _hashes(client)[created.json()["connection_id"]]
    assert digest is not None
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
    assert EMAIL not in digest
    engine = client.app.state.state_engine  # type: ignore[attr-defined]
    with engine.connect() as conn:
        salt = conn.execute(select(settings.c.value).where(settings.c.key == IDENTITY_SALT_KEY)).scalar_one()
        stored = "\n".join(str(v) for v in conn.execute(select(settings.c.value)).scalars())
    assert re.fullmatch(r"[0-9a-f]{64}", json.loads(salt))
    assert EMAIL not in stored


def test_an_existing_connection_matches_only_after_its_next_passed_test(client: TestClient) -> None:
    # saved without a test (the pre-guard path): no identity yet, so it never matches
    created = _post(
        client,
        "/api/sources/ga4/connections",
        {"display_name": "Old GA4", "values": {"service_account_json": _key()}},
    )
    assert created.status_code == 201, created.text
    old = created.json()["connection"]["connection_id"]
    assert _hashes(client)[old] is None
    assert _post(client, f"/api/connections/{old}/test").json()["ok"] is True
    assert _hashes(client)[old] is not None  # back-filled lazily on the passed test
    again = _connect(client, {"display_name": "GA4 again", "values": {"service_account_json": _key()}})
    assert again.status_code == 409
    assert again.json()["detail"]["connection_id"] == old


def test_a_key_without_an_identity_is_never_guarded(client: TestClient) -> None:
    """A source whose only visible required field is a choice (a region) has nothing to compare."""
    body = {"display_name": "RC", "project_id": "p-snap", "values": {"key": "sk_live_abc", "region": "eu"}}
    assert _connect(client, body, "example_revenue").status_code == 200
    assert _connect(client, body, "example_revenue").status_code == 200


def test_identity_parts_take_ids_and_the_client_email_only() -> None:
    parts = _identity_parts(project_sa_spec(), {"service_account_json": _key(), "bucket": "gs://b"})
    assert parts == [f"client_email={EMAIL}", "bucket=gs://b"]
    assert _identity_parts(revenue_spec(), {"key": "sk_live_abc", "region": "eu", "note": "n"}) == []
    assert _identity_parts(ga4_spec(), {"service_account_json": "not json"}) == []


# --- migration 0030 (migrations:test runs the chain against the previous fixture) -----------------------


def test_migration_adds_a_nullable_identity_hash_and_is_forward_only(tmp_path: Path) -> None:
    engine = create_state_engine(tmp_path / "state.sqlite")
    with engine.connect() as conn:
        command.upgrade(_config(conn), "0029")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO connections (connection_id, source, level, display_name, status, created_at) "
            "VALUES ('ga4-old', 'ga4', 'account', 'GA4', 'active', '2026-11-26T00:43:36Z')"
        )
    upgrade_engine(engine)
    with engine.connect() as conn:
        columns = {r[1]: r for r in conn.exec_driver_sql("PRAGMA table_info(connections)")}
        kept = conn.exec_driver_sql("SELECT connection_id, identity_hash FROM connections").all()
    engine.dispose()
    assert columns["identity_hash"][3] == 0  # nullable
    assert [tuple(r) for r in kept] == [("ga4-old", None)]  # existing rows never match until re-tested
    path = BACKEND / "migrations" / "versions" / "0030_connection_identity_hash.py"
    spec = importlib.util.spec_from_file_location("migration_0030", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (module.revision, module.down_revision) == ("0030", "0029")
    with pytest.raises(NotImplementedError):
        module.downgrade()
