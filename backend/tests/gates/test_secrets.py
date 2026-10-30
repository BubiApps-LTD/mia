# SPDX-License-Identifier: AGPL-3.0-only

"""secrets:test (S-01, U-08): acceptance test for P0.09.

Canary secrets are planted in the process environment (where the master key and connector credentials
can come from); the app is started and every parameterless GET route is called. No canary may appear, in
plain, URL-encoded, hex or base64 form, in a response body or header, in a log record (DEBUG and up), on
stdout/stderr, or on the MCP surface. The scanner is proven to catch planted leaks. The gitleaks half of
the gate (history plus working tree) runs in ``infra/scripts/gitleaks_scan.py``; its planted-secret probe
is here too. P1.01 adds the vault round-trip and log redaction cases; P3 adds MCP responses.
"""

import base64
import binascii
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

from mia.app import create_app
from mia.mcp.tools import tool_names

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
