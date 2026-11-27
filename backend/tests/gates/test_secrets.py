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
credential saved on the Connections page never comes back in any panel response, a 422 or a log.
"""

import base64
import binascii
import io
import logging
import os
import secrets
import string
import subprocess
import sys
import traceback
from collections.abc import Iterable
from pathlib import Path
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
            client.post("/api/auth/setup", json={"password": "a panel password for the gate"}).status_code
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
            client.post("/api/auth/setup", json={"password": "a panel password for the gate"}).status_code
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
            client.post("/api/auth/setup", json={"password": "a panel password for the gate"}).status_code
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
