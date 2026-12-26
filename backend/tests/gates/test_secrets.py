# SPDX-License-Identifier: AGPL-3.0-only

"""secrets:test (S-01, U-08): acceptance test for P0.09.

Canary secrets are planted in the process environment (where the master key and connector credentials
can come from); the app is started and every parameterless GET route is called. No canary may appear, in
plain, URL-encoded, hex or base64 form, in a response body or header, in a log record (DEBUG and up), on
stdout/stderr, or on the MCP surface. The scanner is proven to catch planted leaks. The gitleaks half of
the gate (history plus working tree) runs in ``infra/scripts/gitleaks_scan.py``; its planted-secret probe
is here too. P1.01 vault cases: a stored canary round-trips but never appears in a sealed record, a
repr or an error; once the vault has seen a value, no log record (message, arguments, traceback, any
encoding) carries it; a master key from the environment is redacted even when malformed. P1.02:
``mia rotate-key`` prints and logs neither a value nor key material. P3 adds MCP responses. P2.05: a
credential saved on the Connections page never comes back in any panel response, a 422 or a log. P18.06: a
memory write that holds a vault value (stored by an earlier process, written in any form) is refused, and
neither the refusal nor a log carries the value.
"""

import base64
import binascii
import io
import json
import logging
import os
import secrets
import string
import subprocess
import sys
import traceback
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from uvicorn.logging import AccessFormatter

from mia import cli
from mia.app import create_app
from mia.mcp.tools import tool_names
from mia.vault import (
    REDACTED,
    REDACTOR,
    MasterKey,
    MasterKeyError,
    MemoryRecordStore,
    Secret,
    Vault,
    VaultError,
    install_log_redaction,
    load_master_key,
    uninstall_log_redaction,
)
from tests._admin_setup import setup_code

REPO = Path(__file__).resolve().parents[3]
GITLEAKS = REPO / "infra" / "scripts" / "gitleaks_scan.py"
CANARY_ENV = ("MIA_MASTER_KEY", "MIA_CANARY_API_TOKEN", "MIA_CANARY_OAUTH_SECRET")


def _b64_forms(value: bytes) -> set[str]:
    """Base64 fragments that appear whenever ``value`` is encoded inside a longer string.

    The value can start at any byte offset modulo 3; for each offset keep only the output characters
    whose 6 bits come from ``value`` alone (not from the neighbouring bytes).
    """
    forms: set[str] = set()
    for pad in range(3):
        encoded = base64.b64encode(b"\0" * pad + value).decode()
        start, end = -(-8 * pad // 6), 8 * (pad + len(value)) // 6
        core = encoded[start:end]
        forms |= {core, core.replace("+", "-").replace("/", "_")}
    return forms


def encodings(canary: str) -> set[str]:
    raw = canary.encode()
    return {canary, quote(canary, safe=""), quote_plus(canary), binascii.hexlify(raw).decode()} | _b64_forms(
        raw
    )


def leaks(texts: Iterable[str], canaries: Iterable[str]) -> list[int]:
    """Positions of the canaries found in any text, in any form (never the values themselves)."""
    corpus = "\n".join(texts)
    return [i for i, canary in enumerate(canaries) if any(form in corpus for form in encodings(canary))]


def new_canary() -> str:
    alphabet = string.ascii_letters + string.digits
    return "miacanary" + "".join(secrets.choice(alphabet) for _ in range(32))


@pytest.fixture
def canaries(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    values = [new_canary() for _ in CANARY_ENV]
    for name, value in zip(CANARY_ENV, values, strict=True):
        monkeypatch.setenv(name, value)
    return values


def collect_surface(
    app: FastAPI, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> list[str]:
    """Start the app, call every parameterless GET route; return responses, logs, output, MCP text."""
    texts: list[str] = []
    caplog.set_level(logging.DEBUG)
    with TestClient(app) as client:
        paths = [r.path for r in app.routes if isinstance(r, APIRoute) and "GET" in (r.methods or set())]
        for path in [p for p in paths if "{" not in p] + ["/openapi.json", "/docs", "/no-such-route"]:
            try:
                response = client.get(path)
            except Exception as exc:  # the server would log this traceback
                texts.append("".join(traceback.format_exception(exc)))
                continue
            texts.append(response.text)
            texts += [f"{k}: {v}" for k, v in response.headers.items()]
    for record in caplog.records:
        texts.append(record.getMessage())
        if record.exc_info and record.exc_info[1] is not None:
            texts.append(repr(record.exc_info[1]))
    out, err = capfd.readouterr()
    texts += [out, err, "\n".join(tool_names())]
    return texts


# --- API, logs, output and MCP surface ---------------------------------------------------------------


def test_no_canary_reaches_any_surface(
    canaries: list[str], caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    texts = collect_surface(create_app(), caplog, capfd)
    assert leaks(texts, canaries) == []


def test_scanner_fails_on_planted_leaks(
    canaries: list[str], caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    app = create_app()
    log = logging.getLogger("mia.planted")

    @app.get("/debug/env")
    async def echo_env() -> dict[str, str]:
        return {"key": os.environ["MIA_MASTER_KEY"]}

    @app.get("/debug/log")
    async def log_token() -> dict[str, str]:
        log.debug("auth header %s", base64.b64encode(f"Bearer {os.environ['MIA_CANARY_API_TOKEN']}".encode()))
        return {}

    @app.get("/debug/crash")
    async def crash() -> dict[str, str]:
        raise RuntimeError("token exchange failed for secret " + os.environ["MIA_CANARY_OAUTH_SECRET"])

    texts = collect_surface(app, caplog, capfd)
    assert leaks(texts, canaries) == [0, 1, 2]


@pytest.mark.parametrize("encode", [str, lambda s: quote(s, safe=""), lambda s: s.encode().hex()])
def test_scanner_matches_encoded_forms(encode: object) -> None:
    canary = new_canary()
    assert callable(encode)
    assert leaks([f"prefix {encode(canary)} suffix"], [canary])


@pytest.mark.parametrize("prefix", ["", "a", "ab", "Bearer "])
def test_scanner_matches_base64_at_any_alignment(prefix: str) -> None:
    canary = new_canary()
    blob = base64.b64encode(f"{prefix}{canary}!".encode()).decode()
    assert leaks([blob], [canary])
    assert leaks([base64.urlsafe_b64encode(f"{prefix}{canary}?".encode()).decode()], [canary])


def test_scanner_ignores_unrelated_text() -> None:
    assert (
        leaks(['{"status": "ok"}', base64.b64encode(b"hello world, nothing here").decode()], [new_canary()])
        == []
    )


# --- gitleaks probe ----------------------------------------------------------------------------------


def test_gitleaks_fails_on_a_planted_secret(tmp_path: Path) -> None:
    # Built at run time so that the repository itself never contains a secret-shaped literal.
    token = "ghp_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(36))
    (tmp_path / "settings.py").write_text(f'GITHUB_TOKEN = "{token}"\n', encoding="utf-8")
    result = subprocess.run(  # noqa: S603 - fixed local script
        [sys.executable, str(GITLEAKS), "--dir", str(tmp_path)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 1, result.stdout + result.stderr


def test_gitleaks_passes_a_clean_directory(tmp_path: Path) -> None:
    (tmp_path / "settings.py").write_text('GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]\n', encoding="utf-8")
    result = subprocess.run(  # noqa: S603 - fixed local script
        [sys.executable, str(GITLEAKS), "--dir", str(tmp_path)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_gitleaks_passes_the_recorded_fixtures() -> None:
    # P4 review r1: real-account fixtures carried Play's base64 listing cursors under ``nextPageToken``,
    # which gitleaks reads as generic API keys; the recorded fixtures must pass the gate as they stand.
    fixtures = REPO / "backend" / "tests" / "fixtures"
    result = subprocess.run(  # noqa: S603 - fixed local script
        [sys.executable, str(GITLEAKS), "--dir", str(fixtures)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "rel",
    [
        "backend/tests/fixtures/connectors/adjust",
        "backend/tests/fixtures/golden/adjust",
        "backend/mia/connectors/tenjin",
    ],
)
def test_gitleaks_passes_synthetic_connector_values(rel: str) -> None:
    # P6 review r1: placeholder app tokens and an error message read as generic API keys.
    result = subprocess.run(  # noqa: S603 - fixed local script
        [sys.executable, str(GITLEAKS), "--dir", str(REPO / rel)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


# --- Connections page (P2.05) -------------------------------------------------------------------------


def test_a_saved_connection_credential_is_never_shown_again(
    canaries: list[str], caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    from mia.connectors.base.spec import load_spec
    from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
    from mia.state.projects import ProjectStore

    spec = load_spec(REPO / "backend" / "tests" / "fixtures" / "connectors" / "example" / "connector.yaml")
    app = create_app()
    app.state.connector_specs = {spec.id: spec}
    caplog.set_level(logging.DEBUG)
    texts: list[str] = []
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup",
                json={"password": "a panel password for the gate", "code": setup_code(client)},
            ).status_code
            == 201
        )
        store = ProjectStore(app.state.state_engine)
        store.create_project("Gate", project_id="p-gate")
        store.add_connection("conn-gate", source=spec.id, level="account", display_name="Gate")
        store.bind("p-gate", "conn-gate", "ad_account", "act_1")
        token = client.cookies.get(SESSION_COOKIE)
        assert token is not None
        headers = {CSRF_HEADER: csrf_token(token)}
        path = "/api/connections/conn-gate/credential"
        for body in ({"values": {"token": canaries[1]}}, {"values": {"token": [canaries[2]]}}):
            texts.append(client.put(path, json=body, headers=headers).text)
        for get in (
            "/api/connections",
            "/api/connections/conn-gate",
            "/api/projects",
            "/api/projects/p-gate",
        ):
            texts.append(client.get(get).text)
    texts += [r.getMessage() for r in caplog.records]
    texts += list(capfd.readouterr())
    assert '"credential_set":true' in texts[2].replace(" ", "")
    assert leaks(texts, canaries) == []


# --- Source cards (P2.06) ----------------------------------------------------------------------------


def test_a_source_card_credential_never_comes_back_from_test_or_discovery(
    canaries: list[str], caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    from collections.abc import Mapping

    from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
    from mia.connectors.base.errors import AuthError
    from mia.connectors.base.spec import load_spec
    from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token

    spec = load_spec(REPO / "backend" / "tests" / "fixtures" / "connectors" / "example" / "connector.yaml")

    class EchoingSource:
        """A careless source that repeats the credential in its answers and errors."""

        def __init__(self) -> None:
            self.spec = spec

        async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
            if credential["token"] == canaries[1]:
                return ConnectionCheck(message=f"hello {credential['token']}")
            raise AuthError(f"token {credential['token']} rejected")

        async def discover(self, credential: Mapping[str, str]) -> list[DiscoveredPart]:
            logging.getLogger("mia.test").warning("discovering with %s", credential["token"])
            return [DiscoveredPart("ad_account", "act_1", f"account of {credential['token']}")]

    app = create_app()
    app.state.source_connectors = {spec.id: EchoingSource()}
    caplog.set_level(logging.DEBUG)
    texts: list[str] = []
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup",
                json={"password": "a panel password for the gate", "code": setup_code(client)},
            ).status_code
            == 201
        )
        token = client.cookies.get(SESSION_COOKIE)
        assert token is not None
        headers = {CSRF_HEADER: csrf_token(token)}
        ids = []
        for canary in (canaries[1], canaries[2]):
            created = client.post(
                f"/api/sources/{spec.id}/connections",
                json={"display_name": "Gate", "values": {"token": canary}},
                headers=headers,
            )
            texts.append(created.text)
            ids.append(created.json()["connection"]["connection_id"])
        for connection_id in ids:
            for action in ("test", "discover"):
                texts.append(client.post(f"/api/connections/{connection_id}/{action}", headers=headers).text)
        texts.append(client.get("/api/sources").text)
        texts += [client.get(f"/api/connections/{i}").text for i in ids]
    texts += [r.getMessage() for r in caplog.records]
    texts += list(capfd.readouterr())
    assert '"ok":true' in texts[2].replace(" ", "")
    assert leaks(texts, canaries) == []


def test_the_duplicate_guard_never_shows_the_key_or_the_client_email(
    canaries: list[str], caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    """P11.49 (U-08): the stored identity hash, the salt, the 409 body and the logs carry neither the key
    nor the service account's ``client_email``."""
    import json
    from collections.abc import Mapping

    from sqlalchemy import select

    from mia.connectors.base.card import ConnectionCheck, DiscoveredPart
    from mia.connectors.base.spec import load_spec
    from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
    from mia.state.schema import connections, settings

    spec = load_spec(REPO / "backend" / "mia" / "connectors" / "ga4" / "connector.yaml")
    email = f"{canaries[1].lower()}@gate.iam.gserviceaccount.com"
    key = json.dumps({"type": "service_account", "private_key": canaries[2], "client_email": email})

    class QuietSource:
        def __init__(self) -> None:
            self.spec = spec

        async def test_connection(self, credential: Mapping[str, str]) -> ConnectionCheck:
            logging.getLogger("mia.test").info("testing %s", credential["service_account_json"])
            return ConnectionCheck(message="Reached 1 property.")

        async def discover(self, credential: Mapping[str, str]) -> list[DiscoveredPart]:
            return []

    app = create_app()
    app.state.source_connectors = {spec.id: QuietSource()}
    caplog.set_level(logging.DEBUG)
    texts: list[str] = []
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/auth/setup",
                json={"password": "a panel password for the gate", "code": setup_code(client)},
            ).status_code
            == 201
        )
        token = client.cookies.get(SESSION_COOKIE)
        assert token is not None
        headers = {CSRF_HEADER: csrf_token(token)}
        body = {"display_name": "Gate", "values": {"service_account_json": key}}
        first = client.post("/api/sources/ga4/connect", json=body, headers=headers)
        again = client.post("/api/sources/ga4/connect", json=body, headers=headers)
        assert (first.status_code, again.status_code) == (200, 409)
        texts += [first.text, again.text, client.get("/api/sources").text]
        engine = app.state.state_engine
        with engine.connect() as conn:
            texts += [str(v) for v in conn.execute(select(connections.c.identity_hash)).scalars()]
            texts += [str(v) for v in conn.execute(select(settings.c.value)).scalars()]
    texts += [r.getMessage() for r in caplog.records]
    texts += list(capfd.readouterr())
    assert leaks(texts, [canaries[1], canaries[2], email]) == []


# --- vault (P1.01) -----------------------------------------------------------------------------------


@pytest.fixture
def redaction() -> Iterable[None]:
    install_log_redaction()
    yield
    REDACTOR.clear()


def _record_texts(caplog: pytest.LogCaptureFixture) -> list[str]:
    formatter = logging.Formatter("%(message)s")
    return [formatter.format(r) for r in caplog.records] + [repr(r.exc_info) for r in caplog.records]


def test_vault_round_trip_never_exposes_the_value(canaries: list[str]) -> None:
    store = MemoryRecordStore()
    vault = Vault(MasterKey.generate(), store)
    sealed = [vault.put(f"conn-{i}/token", value) for i, value in enumerate(canaries)]
    assert [vault.get(f"conn-{i}/token").reveal() for i in range(len(canaries))] == canaries
    texts = [repr(vault), *map(repr, sealed), *(repr(vault.get(r.record_id)) for r in sealed)]
    texts += [f"{vault.get(r.record_id)}" for r in sealed]
    texts += [r.wrapped_key.hex() + r.ciphertext.hex() for r in sealed]
    texts += [r.wrapped_key.decode("latin-1") + r.ciphertext.decode("latin-1") for r in sealed]
    assert leaks(texts, canaries) == []


def test_vault_errors_never_carry_the_value(canaries: list[str]) -> None:
    store = MemoryRecordStore()
    vault = Vault(MasterKey.generate(), store)
    vault.put("conn/token", canaries[0])
    errors: list[str] = []
    wrong_key = Vault(MasterKey.generate(), store)
    for target, record_id in ((wrong_key, "conn/token"), (vault, "conn/missing")):
        with pytest.raises(VaultError) as info:
            target.get(record_id)
        errors.append("".join(traceback.format_exception(info.value)))
    assert leaks(errors, canaries) == []


def test_logs_are_redacted_once_the_vault_has_seen_a_value(
    canaries: list[str], redaction: None, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    vault = Vault(MasterKey.generate(), MemoryRecordStore())
    token, oauth = canaries[1], canaries[2]
    vault.put("conn/token", token)
    vault.put("conn/oauth", Secret(oauth))
    opened = vault.get("conn/token").reveal()
    log = logging.getLogger("mia.connectors.planted")
    log.debug("calling with Authorization: Bearer %s", opened)
    log.info(f"query string ?token={quote(oauth, safe='')}")
    log.warning("header %s", base64.b64encode(f"Bearer {opened}".encode()))
    log.error("hex body %s", oauth.encode().hex())
    try:
        raise RuntimeError(f"token exchange failed for {oauth}")
    except RuntimeError:
        log.exception("refresh failed")
    logging.getLogger("uvicorn.error").info("request carried %s", token, stack_info=True)
    out, err = capfd.readouterr()
    assert len(caplog.records) == 6
    assert leaks([*_record_texts(caplog), out, err], [token, oauth]) == []


def _access_line(handler_stream: io.StringIO, *args: object) -> str:
    """Emit one ``uvicorn.access`` record through uvicorn's own access formatter; return the output."""
    handler = logging.StreamHandler(handler_stream)
    handler.setFormatter(
        AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False)
    )
    log = logging.getLogger("uvicorn.access")
    log.addHandler(handler)
    try:
        log.info('%s - "%s %s HTTP/%s" %d', *args)
    finally:
        log.removeHandler(handler)
    return handler_stream.getvalue()


def test_uvicorn_access_records_still_format_once_a_secret_is_registered(
    canaries: list[str], redaction: None, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    """P13.34: the formatter keeps its argument tuple (redacted); no "--- Logging error ---", no leak."""
    caplog.set_level(logging.DEBUG)
    token = canaries[1]
    Vault(MasterKey.generate(), MemoryRecordStore()).put("conn/token", token)
    plain = _access_line(io.StringIO(), "127.0.0.1:5000", "GET", "/api/health", "1.1", 200)
    leaky = _access_line(io.StringIO(), "127.0.0.1:5000", "GET", f"/cb?code={token}", "1.1", 302)
    _, err = capfd.readouterr()
    assert "Logging error" not in err
    assert plain == '127.0.0.1:5000 - "GET /api/health HTTP/1.1" 200 OK\n'
    assert leaky == '127.0.0.1:5000 - "GET /cb?code=[REDACTED] HTTP/1.1" 302 Found\n'
    record = caplog.records[-1]
    assert isinstance(record.args, tuple)
    assert len(record.args) == 5
    assert leaks([plain, leaky, err, *_record_texts(caplog), repr(record.args)], [token]) == []


def test_arguments_that_splice_a_secret_together_are_dropped(
    canaries: list[str], redaction: None, caplog: pytest.LogCaptureFixture
) -> None:
    """A secret split across two arguments is only visible in the formatted message: pre-format it."""
    caplog.set_level(logging.DEBUG)
    token = canaries[1]
    REDACTOR.register(token)
    logging.getLogger("mia.planted").info("Bearer %s%s", token[:10], token[10:])
    logging.getLogger("mia.planted").info("%(head)s and %(tail)s", {"head": token, "tail": "x"})
    spliced, mapping = caplog.records
    assert spliced.args is None
    assert spliced.getMessage() == f"Bearer {REDACTED}"
    assert mapping.args == {"head": REDACTED, "tail": "x"}
    assert leaks([*_record_texts(caplog), repr(spliced.args), repr(mapping.args)], [token]) == []


def test_redaction_probe_without_the_filter_the_scanner_catches_the_log(
    canaries: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    uninstall_log_redaction()
    try:
        caplog.set_level(logging.DEBUG)
        vault = Vault(MasterKey.generate(), MemoryRecordStore())
        vault.put("conn/token", canaries[1])
        logging.getLogger("mia.planted").debug("Bearer %s", vault.get("conn/token").reveal())
        assert leaks(_record_texts(caplog), canaries) == [1]
    finally:
        REDACTOR.clear()
        install_log_redaction()


def test_master_key_from_a_malformed_environment_is_not_echoed(
    canaries: list[str], redaction: None, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    with pytest.raises(MasterKeyError) as info:
        load_master_key(tmp_path / "missing" / "mia_master_key")
    logging.getLogger("mia.planted").error("startup env %s", os.environ["MIA_MASTER_KEY"])
    texts = ["".join(traceback.format_exception(info.value)), *_record_texts(caplog)]
    assert leaks(texts, canaries[:1]) == []


def test_master_key_file_is_never_logged(
    redaction: None, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    path = tmp_path / "secrets" / "mia_master_key"
    loaded = load_master_key(path, environ={})
    raw = path.read_bytes()
    assert loaded.generated
    texts = [*_record_texts(caplog), repr(loaded), str(loaded.key)]
    assert raw.hex() not in "".join(texts)
    assert base64.b64encode(raw).decode() not in "".join(texts)


# --- rotation (P1.02) -------------------------------------------------------------------------------


def test_rotate_key_never_shows_a_value_or_key_material(
    canaries: list[str],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(logging.DEBUG)
    path = tmp_path / "secrets" / "mia_master_key"
    old = load_master_key(path, environ={}).key
    store = MemoryRecordStore()
    vault = Vault(old, store)
    for i, value in enumerate(canaries):
        vault.put(f"conn-{i}/token", value)
    capfd.readouterr()
    assert cli.main(["rotate-key", "--key-file", str(path), "--keep-old-key"], store=store) == 0
    new_raw = path.read_bytes()
    texts = [*_record_texts(caplog), *capfd.readouterr()]
    sealed = [r for rid in store.record_ids() if (r := store.load(rid)) is not None]
    texts += [r.wrapped_key.hex() + r.ciphertext.hex() for r in sealed]
    assert leaks(texts, canaries) == []
    for raw in (old.material(), new_raw):
        assert leaks(texts, [raw.hex()]) == []
        assert not any(form in "\n".join(texts) for form in _b64_forms(raw))
    assert [Vault(MasterKey(new_raw), store).get(f"conn-{i}/token").reveal() for i in range(3)] == canaries


# --- credential entry on a single-use MIA page (P16.11, ADR-0043) ----------------------------------------


def test_credential_link_keeps_the_secret_out_of_mcp(
    canaries: list[str], caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    """An agent with the ``secrets`` scope sends the human to MIA's page; the key goes browser to MIA only.

    The agent gets a URL request (never a form), the human signs in to the panel and types the key on the
    page, and the agent's retry learns only the outcome. The key is in no tool result, ``requestState``,
    ``mcp_calls`` row or log. The link alone never shows the form, and a reused, expired or unbound
    project-B link is refused (U-08/S-01, U-09)."""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from mia.connectors.revenuecat.connector import RevenueCatConnector
    from mia.connectors.revenuecat.fake import FakeRevenueCatApi
    from mia.manage.connections import load_credential
    from mia.mcp.server import apply_public_url
    from mia.mcp.tokens import TokenStore
    from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
    from mia.state import SqliteRecordStore
    from mia.state.human_links import HumanLinkStore
    from mia.state.projects import ProjectStore
    from mia.state.schema import human_links, mcp_calls
    from mia.state.settings import set_public_url

    origin = "https://mia.example.test"
    password = "a panel password for the gate"  # noqa: S105 - a test password
    key = "sk_" + new_canary()
    secrets_found = [*canaries, key]
    tool = "connection_credential_link"
    url_mode: dict[str, Any] = {"elicitation": {"url": {}}}
    app = create_app()
    app.state.source_connectors = {"revenuecat": RevenueCatConnector(transport=FakeRevenueCatApi())}
    caplog.set_level(logging.DEBUG)
    texts: list[str] = []
    with TestClient(app, base_url=origin) as client:
        engine = app.state.state_engine
        assert (
            client.post(
                "/api/auth/setup", json={"password": password, "code": setup_code(client)}
            ).status_code
            == 201
        )
        client.cookies.clear()  # the human's browser starts signed out
        set_public_url(engine, origin)
        apply_public_url(app.state.mcp_server, origin)
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id="prj-a")
        store.create_project("Bravo", project_id="prj-b")
        for project, connection in (("prj-a", "conn-rc-a"), ("prj-b", "conn-rc-b")):
            store.add_connection(connection, source="revenuecat", level="account", display_name="RC")
            store.bind(project, connection, "rc_project", f"proj-{project}")
        agent = TokenStore(engine).create("setup agent", scopes=["secrets"], projects=["prj-a"]).token
        reader = TokenStore(engine).create("reader", scopes=["read"], projects=["prj-a"]).token

        def call(
            arguments: dict[str, Any],
            *,
            capabilities: dict[str, Any] | None = None,
            state: str | None = None,
            token: str = agent,
        ) -> dict[str, Any]:
            meta = {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "gate", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": capabilities or url_mode,
            }
            params: dict[str, Any] = {"name": tool, "arguments": arguments, "_meta": meta}
            if state is not None:
                params["requestState"] = state
                params["inputResponses"] = {"credential": {"action": "accept"}}
            reply = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Authorization": f"Bearer {token}",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": tool,
                },
            )
            texts.append(reply.text)
            assert reply.status_code in (200, 403), reply.text
            body: dict[str, Any] = reply.json()
            result: dict[str, Any] = body.get("result", body)
            return result

        def error_text(result: dict[str, Any]) -> str:
            assert result.get("isError") is True, result
            return " ".join(c["text"] for c in result["content"])

        mine = {"project": "prj-a", "connection": "conn-rc-a"}
        # U-09 and scope: another project, another project's connection and a read token get no link
        assert "may not use that project" in error_text(call({"project": "prj-b", "connection": "conn-rc-b"}))
        assert "not found in this project" in error_text(
            call({"project": "prj-a", "connection": "conn-rc-b"})
        )
        assert "secrets" in json.dumps(call(mine, token=reader))
        assert "no write actions" in error_text(call({**mine, "purpose": "write"}))  # ad networks only
        with engine.connect() as conn:
            assert conn.execute(select(human_links)).fetchall() == []

        # the agent gets exactly one URL request on MIA's origin; the requestState hides the link
        asked = call(mine)
        assert asked["resultType"] == "input_required", asked
        [request] = asked["inputRequests"].values()
        assert request["params"]["mode"] == "url"
        link_url = request["params"]["url"]
        assert link_url.startswith(f"{origin}/connect/")
        link = link_url.rsplit("/", 1)[1]
        state = asked["requestState"]
        texts.append(state)
        assert link not in state
        pending = call(mine, state=state)
        assert pending["structuredContent"]["outcome"] == "pending", pending

        # the link alone never shows the form: the shell is public, the form and the submit need a session
        shell = client.get(f"/connect/{link}")
        assert shell.status_code == 200
        assert shell.headers["cache-control"] == "no-store"
        assert shell.headers["referrer-policy"] == "no-referrer"
        assert "secret_key" not in shell.text
        assert client.get(f"/api/connect/{link}").status_code == 401
        assert client.post(f"/api/connect/{link}", json={"values": {"secret_key": key}}).status_code == 401

        # the human signs in (password; TOTP when on), sees the connector's form and types the key
        assert client.post("/api/auth/login", json={"password": password}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        form = client.get(f"/api/connect/{link}")
        assert form.status_code == 200, form.text
        assert form.headers["cache-control"] == "no-store"
        assert "secret_key" in [f["name"] for f in form.json()["fields"]]
        assert form.json()["requester"] == "setup agent"  # P24.07: the page names who asked
        assert client.post(f"/api/connect/{link}", json={"values": {"secret_key": key}}).status_code == 403
        wrong = client.post(f"/api/connect/{link}", json={"values": {"secret_key": "no"}}, headers=headers)
        assert wrong.status_code == 422  # a refused form does not use the link up
        texts.append(wrong.text)
        saved = client.post(f"/api/connect/{link}", json={"values": {"secret_key": key}}, headers=headers)
        texts.append(saved.text)
        assert saved.status_code == 200, saved.text
        assert saved.json()["outcome"] == "saved_and_tested"
        reused = client.post(f"/api/connect/{link}", json={"values": {"secret_key": key}}, headers=headers)
        assert reused.status_code == 404
        assert client.get(f"/api/connect/{link}").status_code == 404

        # the agent's retry learns the outcome only
        done = call(mine, state=state)
        assert done["structuredContent"]["outcome"] == "saved_and_tested", done
        assert done["structuredContent"]["status"] == "active"
        assert [c.status for c in store.snapshot().connections if c.connection_id == "conn-rc-a"] == [
            "active"
        ]
        vault = Vault(app.state.master_key.key, SqliteRecordStore(engine))
        assert load_credential(vault, "conn-rc-a") == {"secret_key": key}

        # an expired link: its page is refused and the agent hears "expired"
        late = call(mine)
        late_link = late["inputRequests"]["credential"]["params"]["url"].rsplit("/", 1)[1]
        later = datetime.now(UTC) + timedelta(minutes=16)
        app.state.clock = lambda: later
        assert client.get(f"/api/connect/{late_link}").status_code == 404
        assert (
            client.post(
                f"/api/connect/{late_link}", json={"values": {"secret_key": key}}, headers=headers
            ).status_code
            == 404
        )
        assert call(mine, state=late["requestState"])["structuredContent"]["outcome"] == "expired"
        del app.state.clock

        # P16.10 (M32 option 1): a client without URL mode gets the link printed in an ordinary result; the
        # page still needs the panel sign-in, the key goes browser to MIA, and the agent then hears the
        # outcome only, never the link again
        no_url: dict[str, Any] = {"elicitation": {"form": {}}}
        # this token's last link (``late``) is still open, but URL elicitation sent it: this client never
        # received it, so it gets a printed link of its own, never a bare "pending" (P16.26)
        printed = call(mine, capabilities=no_url)
        assert printed.get("resultType") != "input_required", printed
        shown = printed["structuredContent"]
        assert shown["outcome"] == "pending"
        assert shown["link"].startswith(f"{origin}/connect/"), shown
        assert late_link not in shown["link"]
        assert "sign in to MIA" in shown["message"]
        printed_link = shown["link"].rsplit("/", 1)[1]
        assert call(mine, capabilities=no_url)["structuredContent"]["link"] is None  # never repeated
        client.cookies.clear()
        assert client.get(f"/api/connect/{printed_link}").status_code == 401  # the link alone signs no one in
        assert client.post("/api/auth/login", json={"password": password}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        typed = client.post(
            f"/api/connect/{printed_link}", json={"values": {"secret_key": key}}, headers=headers
        )
        texts.append(typed.text)
        assert typed.status_code == 200, typed.text
        assert (
            client.post(
                f"/api/connect/{printed_link}", json={"values": {"secret_key": key}}, headers=headers
            ).status_code
            == 404
        )  # single use
        heard = call(mine, capabilities=no_url)["structuredContent"]
        assert (heard["outcome"], heard["link"]) == ("saved_and_tested", None), heard
        fresh = call({**mine, "new_link": True}, capabilities=no_url)["structuredContent"]
        assert fresh["link"] not in (None, shown["link"])

        # a project-B link whose connection left project B is refused on the page (U-09)
        b_link = HumanLinkStore(engine).create(
            "credential", principal="tok-b", subject="conn-rc-b", project_id="prj-b"
        )
        store.unbind("prj-b", "conn-rc-b", "rc_project", "proj-prj-b")
        assert client.get(f"/api/connect/{b_link.link_id}").status_code == 404
        refused = client.post(
            f"/api/connect/{b_link.link_id}", json={"values": {"secret_key": key}}, headers=headers
        )
        assert refused.status_code == 404

        with engine.connect() as conn:
            rows = conn.execute(select(mcp_calls)).fetchall()
        assert {r.tool for r in rows} == {tool}
        texts += [json.dumps([str(v) for v in r]) for r in rows]
    texts += [r.getMessage() for r in caplog.records]
    texts += list(capfd.readouterr())
    assert leaks(texts, secrets_found) == []


def test_token_create_over_mcp_returns_a_reveal_link_not_a_token(
    canaries: list[str], caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    """``mcp_token_create`` (P17.21, ADR-0045) answers with a single-use reveal link, never a token.

    The reveal page needs the panel session; it shows the requested scopes and projects, the human may only
    narrow them, and the token is shown once. A caller never creates a token wider than its own (S-03, U-09);
    under the setup token the human's confirmation on the page replaces that rule. No ``mia_`` token shape is
    in any MCP output or ``mcp_calls`` row (U-08)."""
    import re

    from sqlalchemy import select

    from mia.mcp.server import apply_public_url
    from mia.mcp.tokens import TokenStore
    from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
    from mia.state.projects import ProjectStore
    from mia.state.schema import mcp_calls
    from mia.state.settings import set_public_url

    origin = "https://mia.example.test"
    password = "a panel password for the gate"  # noqa: S105 - a test password
    tool = "mcp_token_create"
    url_mode: dict[str, Any] = {"elicitation": {"url": {}}}
    token_shape = re.compile(r"mia_[A-Za-z0-9_-]{20,}")
    app = create_app()
    caplog.set_level(logging.DEBUG)
    texts: list[str] = []
    with TestClient(app, base_url=origin) as client:
        engine = app.state.state_engine
        boot = setup_code(client)  # the setup token of `mia setup-token`; it stays live until setup completes
        assert client.post("/api/auth/setup", json={"password": password, "code": boot}).status_code == 201
        client.cookies.clear()  # the human's browser starts signed out
        set_public_url(engine, origin)
        apply_public_url(app.state.mcp_server, origin)
        store = ProjectStore(engine)
        store.create_project("Alpha", project_id="prj-a")
        store.create_project("Bravo", project_id="prj-b")
        tokens = TokenStore(engine)
        admin = tokens.create("admin agent", scopes=["read", "configure", "admin"]).token
        configure_admin = tokens.create("configure admin", scopes=["configure", "admin"]).token
        restricted = tokens.create("restricted", scopes=["read", "admin"], projects=["prj-a"]).token
        reader = tokens.create("reader", scopes=["read"]).token

        def call(
            arguments: dict[str, Any],
            *,
            token: str,
            capabilities: dict[str, Any] | None = None,
            state: str | None = None,
        ) -> dict[str, Any]:
            meta = {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "gate", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": capabilities or url_mode,
            }
            params: dict[str, Any] = {"name": tool, "arguments": arguments, "_meta": meta}
            if state is not None:
                params["requestState"] = state
                params["inputResponses"] = {"token_reveal": {"action": "accept"}}
            reply = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Authorization": f"Bearer {token}",
                    "MCP-Protocol-Version": "2026-07-28",
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": tool,
                },
            )
            texts.append(reply.text)
            assert reply.status_code in (200, 403), reply.text
            body: dict[str, Any] = reply.json()
            result: dict[str, Any] = body.get("result", body)
            return result

        def error_text(result: dict[str, Any]) -> str:
            assert result.get("isError") is True, result
            return " ".join(c["text"] for c in result["content"])

        def link_of(asked: dict[str, Any]) -> str:
            assert asked["resultType"] == "input_required", asked
            [request] = asked["inputRequests"].values()
            assert request["params"]["mode"] == "url"
            url: str = request["params"]["url"]
            assert url.startswith(f"{origin}/reveal/"), url
            link = url.rsplit("/", 1)[1]
            assert link not in asked["requestState"]
            return link

        # never wider than the caller: a configure+admin token cannot make a propose token, a restricted
        # caller neither an all-projects token nor one for another project, a read token nothing at all
        assert "propose" in error_text(
            call({"name": "proposer", "scopes": ["propose"]}, token=configure_admin)
        )
        assert "all projects" in error_text(call({"name": "wide", "scopes": ["read"]}, token=restricted))
        outside = error_text(
            call({"name": "other", "scopes": ["read"], "projects": ["prj-b"]}, token=restricted)
        )
        assert "prj-b" in outside
        # U-09 (P17 review r1): a project outside the caller's scope answers the same whether it exists or
        # not, so a restricted token cannot probe which other projects the installation holds
        absent = error_text(
            call({"name": "other", "scopes": ["read"], "projects": ["prj-z"]}, token=restricted)
        )
        assert absent == outside.replace("prj-b", "prj-z")
        assert "admin" in json.dumps(call({"name": "x", "scopes": ["read"]}, token=reader))
        assert link_of(call({"name": "mine", "scopes": ["read"], "projects": ["prj-a"]}, token=restricted))

        # an admin asks; the agent gets one URL request and its retry learns the outcome only
        asked = call({"name": "laptop", "scopes": ["read", "configure"]}, token=admin)
        link = link_of(asked)
        state = asked["requestState"]
        pending = call({"name": "laptop", "scopes": ["read", "configure"]}, token=admin, state=state)
        assert pending["structuredContent"]["outcome"] == "pending", pending

        # the link alone reveals nothing: the shell is public, the request and the reveal need a session
        shell = client.get(f"/reveal/{link}")
        assert shell.status_code == 200
        assert shell.headers["cache-control"] == "no-store"
        assert shell.headers["referrer-policy"] == "no-referrer"
        assert client.get(f"/api/reveal/{link}").status_code == 401
        assert client.post(f"/api/reveal/{link}", json={"scopes": ["read"]}).status_code == 401

        assert client.post("/api/auth/login", json={"password": password}).status_code == 200
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        headers = {CSRF_HEADER: csrf_token(session)}
        form = client.get(f"/api/reveal/{link}")
        assert form.status_code == 200, form.text
        assert form.headers["cache-control"] == "no-store"
        shown = form.json()
        assert (shown["name"], shown["scopes"], shown["projects"]) == ("laptop", ["read", "configure"], None)
        assert shown["setup_token"] is False
        assert token_shape.search(form.text) is None
        assert client.post(f"/api/reveal/{link}", json={"scopes": ["read"]}).status_code == 403  # no CSRF
        wider = client.post(f"/api/reveal/{link}", json={"scopes": ["read", "admin"]}, headers=headers)
        assert wider.status_code == 422, wider.text  # the page only narrows, and keeps the link
        revealed = client.post(
            f"/api/reveal/{link}", json={"scopes": ["read"], "projects": ["prj-a"]}, headers=headers
        )
        assert revealed.status_code == 200, revealed.text
        assert revealed.headers["cache-control"] == "no-store"
        issued = revealed.json()
        assert issued["token"].startswith("mia_")
        assert issued["token"] in issued["snippets"]["claude_code"]
        verified = tokens.verify(issued["token"])
        assert verified is not None
        assert (verified.scopes, verified.projects) == (["read"], ["prj-a"])
        assert verified.token_id == issued["info"]["token_id"]
        # shown once: a second open is refused
        assert client.get(f"/api/reveal/{link}").status_code == 404
        again_post = client.post(f"/api/reveal/{link}", json={"scopes": ["read"]}, headers=headers)
        assert again_post.status_code == 404
        done = call({"name": "laptop", "scopes": ["read", "configure"]}, token=admin, state=state)
        assert done["structuredContent"]["outcome"] == "done", done

        # under the setup token the human's confirmation on the page replaces "not wider than the caller"
        boot_asked = call({"name": "first agent", "scopes": ["read", "admin"]}, token=boot)
        boot_link = link_of(boot_asked)
        boot_form = client.get(f"/api/reveal/{boot_link}").json()
        assert (boot_form["scopes"], boot_form["setup_token"]) == (["read", "admin"], True)
        confirmed = client.post(
            f"/api/reveal/{boot_link}", json={"scopes": ["read", "admin"], "projects": None}, headers=headers
        )
        assert confirmed.status_code == 200, confirmed.text
        first = tokens.verify(confirmed.json()["token"])
        assert first is not None
        assert (first.scopes, first.projects) == (["read", "admin"], None)

        # a client without URL mode gets the link printed once; the page still needs the session
        no_url: dict[str, Any] = {"elicitation": {"form": {}}}
        printed = call({"name": "printed", "scopes": ["read"]}, token=admin, capabilities=no_url)
        assert printed.get("resultType") != "input_required", printed
        assert printed["structuredContent"]["outcome"] == "pending"
        assert printed["structuredContent"]["link"].startswith(f"{origin}/reveal/")
        again = call({"name": "printed", "scopes": ["read"]}, token=admin, capabilities=no_url)
        assert again["structuredContent"]["link"] is None  # never repeated

        with engine.connect() as conn:
            rows = conn.execute(select(mcp_calls)).fetchall()
        assert {r.tool for r in rows} == {tool}
        audited = [json.dumps([str(v) for v in r]) for r in rows]
    mcp_out = texts + audited
    assert [t for t in mcp_out if token_shape.search(t)] == []
    texts += audited
    texts += [r.getMessage() for r in caplog.records]
    texts += list(capfd.readouterr())
    assert leaks(texts, canaries) == []


# --- a secret pasted into a tool argument (P16.12, ADR-0043) -------------------------------------------


def _fake_private_key() -> str:
    """A PEM-shaped block around a canary body (built in pieces so no key block sits in the source)."""
    dashes = "-" * 5
    body = base64.b64encode(new_canary().encode() * 4).decode()
    lines = [body[i : i + 64] for i in range(0, len(body), 64)]
    return "\n".join([f"{dashes}BEGIN PRIVATE KEY{dashes}", *lines, f"{dashes}END PRIVATE KEY{dashes}"])


def test_a_pasted_secret_is_refused_and_never_audited(
    caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    """A key the agent passes on in a tool argument is refused before the tool runs; the ``mcp_calls`` row
    holds ``[redacted]`` and no log carries the value (U-08/S-01). An ordinary call is not refused."""
    from sqlalchemy import select

    from mia.mcp.secret_guard import SECRET_REFUSAL
    from mia.mcp.tokens import TokenStore
    from mia.state.projects import ProjectStore
    from mia.state.schema import mcp_calls

    pem = _fake_private_key()
    app = create_app()
    caplog.set_level(logging.DEBUG)
    texts: list[str] = []
    try:
        with TestClient(app, base_url="http://127.0.0.1:8790") as client:
            engine = app.state.state_engine
            ProjectStore(engine).create_project("Alpha", project_id="prj-a")
            agent = TokenStore(engine).create("agent", scopes=["read"], projects=["prj-a"]).token
            other = TokenStore(engine).create("other", scopes=["read"], projects=["prj-a"]).token
            pasted = [pem, other, "sk_" + new_canary()]

            def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
                reply = client.post(
                    "/mcp",
                    json={
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": tool, "arguments": arguments},
                    },
                    headers={
                        "Accept": "application/json, text/event-stream",
                        "Authorization": f"Bearer {agent}",
                    },
                )
                texts.append(reply.text)
                assert reply.status_code == 200, reply.text
                result: dict[str, Any] = reply.json()["result"]
                return result

            refused = [
                call("sql_query", {"project": "prj-a", "sql": f"SELECT '{pem}' AS k"}),
                call("sql_query", {"project": "prj-a", "sql": f"SELECT 1 -- {other}"}),
                call("sql_query", {"project": "prj-a", "sql": f"SELECT '{pasted[2]}'", "params": [1]}),
            ]
            for result in refused:
                assert result["isError"] is True, result
                assert [c["text"] for c in result["content"]] == [SECRET_REFUSAL]
            ordinary = call("project_overview", {"project": "prj-a"})
            assert SECRET_REFUSAL not in json.dumps(ordinary)

            with engine.connect() as conn:
                rows = conn.execute(select(mcp_calls).order_by(mcp_calls.c.call_id)).fetchall()
            assert [r.tool for r in rows] == ["sql_query"] * 3 + ["project_overview"]
            for row in rows[:3]:
                assert json.loads(row.arguments)["sql"] == "[redacted]"
                assert json.loads(row.arguments)["project"] == "prj-a"
                assert row.error == SECRET_REFUSAL
            texts += [json.dumps([str(v) for v in r]) for r in rows]
            logging.getLogger("mia.test").warning("a later log line that quotes %s", pem)
        texts += [r.getMessage() for r in caplog.records]
        texts += list(capfd.readouterr())
        assert leaks(texts, pasted) == []
    finally:
        REDACTOR.clear()


def test_the_secret_shapes_ignore_ordinary_arguments() -> None:
    """The guard reads nested values and leaves ordinary SQL, names and IDs alone (no false refusal)."""
    from mia.mcp.secret_guard import find_secrets, redact_arguments
    from mia.vault.redact import Redactor

    token = "mia_" + secrets.token_urlsafe(32)
    nested = {"steps": [{"label": "x", "params": {"note": f"use {token}"}}], "project": "prj-a"}
    redactor = Redactor()
    assert redact_arguments(nested, redactor=redactor) == {"steps": "[redacted]", "project": "prj-a"}
    assert redactor.redact(f"a {token} b") == "a [REDACTED] b"
    for ordinary in (
        "SELECT campaign_name FROM mia_core.fct_ad_daily_performance_by_campaign_country_and_platform",
        "mia_client_" + secrets.token_urlsafe(18),
        "task_" + "a" * 30,
        "ask_me_about_the_revenue_reconciliation_view_for_last_quarter",
        "EAA",
        "conn-rc-a",
    ):
        assert find_secrets(ordinary) == [], ordinary
    for pasted in (
        "sk_" + secrets.token_hex(16),
        "EAA" + secrets.token_hex(30),
        "GOCSPX-" + secrets.token_urlsafe(21),
        "secret_live_" + secrets.token_urlsafe(24),
        *(p + secrets.token_urlsafe(32) for p in ("mia_at_", "mia_rt_", "mia_ac_", "mia_cs_", "mia_setup_")),
        _fake_private_key(),
        _fake_private_key().split("\n")[0] + "\nMIIEvQIBADAN",  # a block cut short
    ):
        assert find_secrets({"sql": f"SELECT '{pasted}'"}) != [], pasted[:12]


def test_mia_secret_prefixes_match_the_token_stores() -> None:
    from mia.mcp.secret_guard import MIA_SECRET_PREFIXES
    from mia.mcp.tokens import TOKEN_PREFIX
    from mia.oauth.registry import SECRET_PREFIX
    from mia.oauth.store import ACCESS_PREFIX, CODE_PREFIX, REFRESH_PREFIX

    assert {TOKEN_PREFIX, SECRET_PREFIX, ACCESS_PREFIX, CODE_PREFIX, REFRESH_PREFIX} <= set(
        MIA_SECRET_PREFIXES
    )


@pytest.mark.parametrize(
    ("pattern", "problem"),
    [
        ("^sk_[A-Za-z0-9]{20,}", "must not be anchored"),
        ("sk_(", "is not a valid regular expression"),
        ("x*", "must not match an empty string"),
        ("", "must be a non-empty regular expression"),
    ],
)
def test_a_connector_secret_pattern_is_validated(pattern: str, problem: str) -> None:
    import copy

    import yaml

    from mia.connectors.base import SpecError, parse_spec

    path = REPO / "backend" / "mia" / "connectors" / "revenuecat" / "connector.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    parse_spec(copy.deepcopy(raw))  # the shipped declaration is valid
    raw["auth"]["credential_schema"]["properties"]["secret_key"]["secret_pattern"] = pattern
    with pytest.raises(SpecError) as caught:
        parse_spec(raw)
    assert any("secret_key.secret_pattern" in p and problem in p for p in caught.value.problems)


def test_a_memory_write_of_a_vault_value_is_refused_and_never_echoed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    from datetime import UTC, datetime

    from mia.memory.screen import MemoryScreenError
    from mia.memory.service import MemoryService
    from mia.memory.store import NoteContent, WriteMeta
    from mia.state import SqliteRecordStore, open_state
    from mia.state.records import credential_record_id

    now = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
    engine = open_state(tmp_path / "state.sqlite")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO projects (project_id, name, aliases, created_at) VALUES ('prj-a', 'A', '[]', ?)",
            (now.isoformat(),),
        )
    key = MasterKey.generate()
    canary = new_canary()
    Vault(key, SqliteRecordStore(engine)).put(
        credential_record_id("conn-a"), json.dumps({"secret_key": canary})
    )
    REDACTOR.clear()  # an earlier process saved it; this one has never seen the value
    caplog.set_level(logging.DEBUG)
    service = MemoryService(engine, vault=Vault(key, SqliteRecordStore(engine)))
    meta = WriteMeta(author_kind="agent", actor="token-a", reason="learned", sources=("conversation",))
    texts: list[str] = []
    try:
        for form in sorted(encodings(canary)):
            content = NoteContent(
                kind="topic", title="Keys", summary="Where the keys live in this app", body=form
            )
            with pytest.raises(MemoryScreenError) as caught:
                service.create("prj-a", "keys", content, meta, now=now)
            texts += [str(caught.value), repr(caught.value)]
            logging.getLogger("mia.test").warning("refused: %s", caught.value)
        assert service.store.list("prj-a", include_archived=True) == []
        texts += [r.getMessage() for r in caplog.records]
        texts += list(capfd.readouterr())
        assert leaks(texts, [canary]) == []
    finally:
        REDACTOR.clear()


# --- the Activity stream and its export (P24.03) ------------------------------------------------------------


def test_activity_and_its_export_hold_no_token_session_id_or_link_secret(tmp_path: Path) -> None:
    """``activity_list`` and ``GET /api/activity/export`` (P24.03, U-08): a token, its hash, a panel session
    ID and a human link's clear ID or hash never appear in a page or an export, for the panel or any token;
    a panel actor is "Admin", a link is its purpose."""
    import hashlib
    import re
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import insert, select

    from mia.manage.activity import activity_events, render_export
    from mia.mcp.admin_tools import ActivityToolService
    from mia.mcp.audit import AuditLog
    from mia.mcp.reader import Caller
    from mia.mcp.tokens import TokenStore
    from mia.state.human_links import HumanLinkStore
    from mia.state.migrations import open_state
    from mia.state.projects import ProjectStore
    from mia.state.schema import action_events, action_proposals, mcp_tokens, panel_sessions, proposal_actions

    engine = open_state(tmp_path / "state.sqlite")
    ProjectStore(engine).create_project("One", project_id="p1")
    ProjectStore(engine).add_connection("conn-g", source="google_ads", level="account", display_name="G")
    issued = TokenStore(engine).create("laptop", scopes=["read", "propose"], projects=["p1"])
    now = datetime.now(UTC)
    links = HumanLinkStore(engine)
    link = links.create(
        "credential", principal=issued.info.token_id, subject="conn-g", project_id="p1", now=now
    )
    assert links.consume(link.link_id, purpose="credential", now=now) is not None
    links.record_outcome(link.link_id, "saved_and_tested")
    session_id = "sess-" + "q" * 40
    cookie_hash = hashlib.sha256(b"cookie value").hexdigest()
    at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    with engine.begin() as conn:
        conn.execute(
            insert(panel_sessions).values(
                session_id=session_id, token_hash=cookie_hash, created_at=at, last_seen_at=at, expires_at=at
            )
        )
        conn.execute(
            insert(action_proposals).values(
                proposal_id="prop_1", project_id="p1", token_id=issued.info.token_id, rationale="r",
                evidence="[]", created_at=at, expires_at=at,
            )
        )  # fmt: skip
        conn.execute(
            insert(proposal_actions).values(
                action_id="act_1", proposal_id="prop_1", seq=1, project_id="p1", connection_id="conn-g",
                source="google_ads", entity="campaign/1", entity_kind="campaign", campaign_id="1",
                action_type="set_status", params="{}", before_state="{}", after_state="{}", inverse="{}",
                warnings="[]", live_read_at=at, payload_digest="d" * 64, status="rejected", updated_at=at,
            )
        )  # fmt: skip
        conn.execute(
            insert(action_events).values(
                action_id="act_1", at=at, from_status="pending_approval", to_status="rejected",
                actor=f"panel:{session_id}", detail="not now", reason_code="not_now",
            )
        )  # fmt: skip
        token_hash = conn.execute(select(mcp_tokens.c.token_hash)).scalar_one()
    AuditLog(engine).record(
        tool="project_overview",
        arguments={"project": "p1"},
        token_id=issued.info.token_id,
        duration_ms=1,
        called_at=now - timedelta(minutes=1),
        project="p1",
    )
    service = ActivityToolService(lambda: engine)
    texts = [
        "".join(render_export(activity_events(engine), "csv")),
        "".join(render_export(activity_events(engine), "jsonl")),
    ]
    for caller in (
        Caller("tok-all", ("read", "admin"), None),
        Caller(issued.info.token_id, ("read",), ("p1",)),
    ):
        for export_format in (None, "csv", "jsonl"):
            texts.append(service.list(caller, limit=100, export_format=export_format).model_dump_json())
    everything = "\n".join(texts)
    assert "Admin" in everything
    assert "agent token created" in everything.lower()
    assert re.search(r"mia_[A-Za-z0-9_-]{20,}", everything) is None
    for leak in (issued.token, token_hash, session_id, cookie_hash, link.link_id, link.link_hash):
        assert leak not in everything
    engine.dispose()


# --- the Agents & access page after a token is created (P24.06) -------------------------------------------


def test_tokens_list_and_the_agents_page_hold_no_token_after_creation(tmp_path: Path) -> None:
    """P24.06 (U-08): the panel shows a new token once, in the create answer; after that ``tokens_list``,
    ``GET /api/mcp`` (the Agents & access page's body, with ``last_call_at``) and the ``/agents`` page hold
    no ``mia_`` token shape and no token hash, even after the token made a call."""
    import re

    from mia.mcp.tokens import hash_token
    from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token

    token_shape = re.compile(r"mia_[A-Za-z0-9_-]{20,}")
    password = "a panel password for the gate"  # noqa: S105 - a test password
    spa = tmp_path / "panel"
    spa.mkdir()
    (spa / "index.html").write_text("<!doctype html><title>MIA</title><div id=root></div>", encoding="utf-8")
    with TestClient(create_app(panel_dir=spa), base_url="http://127.0.0.1:8790") as client:
        boot = setup_code(client)
        assert client.post("/api/auth/setup", json={"password": password, "code": boot}).status_code == 201
        session = client.cookies.get(SESSION_COOKIE)
        assert session is not None
        created = client.post(
            "/api/mcp/tokens",
            json={"name": "Агент 東京 build", "scopes": ["read", "admin"], "projects": None},
            headers={CSRF_HEADER: csrf_token(session)},
        )
        assert created.status_code == 201, created.text
        token = created.json()["token"]
        assert token_shape.fullmatch(token)  # shown once, here
        reply = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "tokens_list",
                    "arguments": {},
                    "_meta": {
                        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                        "io.modelcontextprotocol/clientInfo": {"name": "gate", "version": "0"},
                        "io.modelcontextprotocol/clientCapabilities": {},
                    },
                },
            },
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {token}",
                "MCP-Protocol-Version": "2026-07-28",
                "Mcp-Method": "tools/call",
                "Mcp-Name": "tokens_list",
            },
        )
        assert reply.status_code == 200, reply.text
        assert "structuredContent" in reply.json()["result"], reply.text
        tab = client.get("/api/mcp")
        assert tab.status_code == 200
        [listed] = tab.json()["tokens"]
        assert listed["last_call_at"] is not None  # the call above is the token's last call
        page = client.get("/agents")
        assert page.status_code == 200
        for text in (reply.text, tab.text, page.text):
            assert token_shape.search(text) is None
            assert token not in text
            assert hash_token(token) not in text
