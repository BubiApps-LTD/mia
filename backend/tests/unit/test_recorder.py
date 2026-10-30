# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P1.12: ``mia dev record`` and its mandatory redaction (blueprint §9.5).

- A recording keeps no credential: headers, query parameters, JSON keys and known secret values (in any
  encoding) are replaced; personal data becomes a stable pseudonym; e-mails, bearer tokens and JWTs in
  free text are caught; cursors and business fields stay as they are.
- A body that cannot be checked (binary) is refused and no file is written.
- The final leak scan refuses a fixture that still carries sensitive data (probe: a no-op redactor).
- ``mia dev record`` writes a redacted fixture; a connector replays it and gets the rows it pulled live.
"""

import base64
import json
from collections.abc import Mapping
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from mia.cli import main
from mia.connectors.base import HttpClient, Request, Response, make_client
from mia.connectors.base.recorder import (
    REDACTED,
    FixtureRedactor,
    RecordingRefused,
    RecordingTransport,
    ReplayTransport,
    fixture_document,
    fixture_leaks,
    load_fixture,
    record,
    save_fixture,
)
from mia.connectors.registry import CONNECTORS, connector_by_id

TOKEN = "EAAB-canary-token-5f2c9d1e7a"  # noqa: S105 - a fake canary
EMAIL = "jane.doe@customer.example"
# A fake JWT, built from its parts so secret scanners do not flag the test source itself.
JWT = ".".join(["eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiIxMjM0NTY3ODkwIn0", "c2lnbmF0dXJlLXZhbHVl"])


class FakeSource:
    """An ad API that echoes personal data and credentials back, two pages per window."""

    def __init__(self) -> None:
        self.seen: list[Request] = []

    async def __call__(self, request: Request) -> Response:
        self.seen.append(request)
        q = {k: v[0] for k, v in parse_qs(urlsplit(request.url).query).items()}
        page = int(q.get("page_token", "0"))
        rows = [
            {
                "date": q["start"],
                "campaign_id": f"c-{page}",
                "name": "Summer campaign",
                "spend": "12.50",
                "user_id": "u-42",
                "contact": {"email": EMAIL, "phone": "+90 555 000 0000"},
                "note": f"owner {EMAIL} uses Bearer {TOKEN}; session {JWT}",
                "client_secret": "s3cr3t-value",
                "debug": base64.b64encode(TOKEN.encode()).decode(),
            }
        ]
        body: dict[str, object] = {"data": rows}
        if page == 0:
            body["paging"] = {"next_page_token": "1"}
        return Response(
            200, json.dumps(body).encode(), {"Content-Type": "application/json", "Set-Cookie": "sid=x"}
        )


class FakeConnector:
    id = "fake_ads"
    API_VERSION = "v1"
    egress_domains = frozenset({"api.fake.example"})
    max_window_days = 7

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        rows: list[tuple[str, str]] = []
        params = {"start": str(start), "end": str(end), "access_token": TOKEN}
        cursor: str | None = "0"
        while cursor is not None:
            body = await client.get(
                f"https://api.fake.example/{self.API_VERSION}/report",
                params={**params, "page_token": cursor},
                headers={"Authorization": f"Bearer {TOKEN}"},
            )
            data = body["data"]
            assert isinstance(data, list)
            rows += [(r["date"], r["campaign_id"]) for r in data]
            paging = body.get("paging")
            cursor = paging.get("next_page_token") if isinstance(paging, Mapping) else None
        return rows


def is_empty(folder: Path) -> bool:
    return not any(folder.iterdir())


def text_of(path: Path) -> str:
    return path.read_text(encoding="utf-8")


async def test_recording_redacts_credentials_personal_data_and_patterns(tmp_path: Path) -> None:
    out = await record(
        FakeConnector(),
        date(2026, 1, 1),
        date(2026, 1, 1),
        tmp_path / "f.json",
        secret_values=[TOKEN],
        transport=FakeSource(),
    )
    raw = text_of(out)
    for leak in (
        TOKEN,
        EMAIL,
        JWT,
        "s3cr3t-value",
        "+90 555",
        "u-42",
        "sid=x",
        base64.b64encode(TOKEN.encode()).decode()[4:20],
    ):
        assert leak not in raw, leak
    doc = load_fixture(out)
    assert fixture_leaks(doc, [TOKEN]) == []
    first = doc["exchanges"][0]
    assert first["request"]["headers"]["Authorization"] == REDACTED
    assert first["response"]["headers"]["Set-Cookie"] == REDACTED
    query = parse_qs(urlsplit(first["request"]["url"]).query)
    assert query["access_token"] == [REDACTED]
    assert query["page_token"] == ["0"]  # a cursor is not a secret
    row = first["response"]["json"]["data"][0]
    assert row["name"] == "Summer campaign"
    assert row["spend"] == "12.50"
    assert row["campaign_id"] == "c-0"
    assert row["client_secret"] == REDACTED
    assert row["user_id"].startswith("pii:")
    assert row["contact"]["email"].startswith("pii:")
    second = doc["exchanges"][1]["response"]["json"]["data"][0]
    assert second["user_id"] == row["user_id"]  # stable inside one recording: joins survive
    assert REDACTED in row["debug"]


def test_pseudonyms_differ_between_recordings() -> None:
    a, b = FixtureRedactor(), FixtureRedactor()
    assert a.pseudonym(EMAIL) == a.pseudonym(EMAIL) != b.pseudonym(EMAIL)


def test_csv_columns_are_redacted_by_header() -> None:
    redactor = FixtureRedactor(secret_values=[TOKEN])
    body = f"date,email,api_key,units\n2026-01-01,{EMAIL},{TOKEN},3\n".encode()
    out = redactor.body(body, {"Content-Type": "text/csv"})["text"]
    header, row = out.strip().split("\n")
    cells = row.split(",")
    assert header == "date,email,api_key,units"
    assert cells[0] == "2026-01-01"
    assert cells[1].startswith("pii:")
    assert cells[2] == REDACTED
    assert cells[3] == "3"


@pytest.mark.parametrize(
    ("body", "ctype"),
    [
        (b"\x1f\x8b\x08\x00binary", "application/gzip"),
        (b"PK\x03\x04", "application/zip"),
        (b"GIF89a", "image/gif"),
    ],
)
async def test_a_body_that_cannot_be_checked_is_refused(tmp_path: Path, body: bytes, ctype: str) -> None:
    async def source(request: Request) -> Response:
        return Response(200, body, {"Content-Type": ctype})

    class Binary(FakeConnector):
        async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
            await client.request("GET", "https://api.fake.example/v1/file")
            return []

    with pytest.raises(RecordingRefused):
        await record(Binary(), date(2026, 1, 1), date(2026, 1, 1), tmp_path / "f.json", transport=source)
    assert is_empty(tmp_path)


class NoOpRedactor(FixtureRedactor):
    def exchange(self, request: Request, response: Any) -> dict[str, Any]:
        return {
            "request": {"method": request.method, "url": request.url, "headers": dict(request.headers)},
            "response": {"status": response.status, "headers": {}, "json": json.loads(response.body)},
        }


async def test_final_leak_scan_refuses_an_unredacted_recording(tmp_path: Path) -> None:
    recording = RecordingTransport(FakeSource(), NoOpRedactor(secret_values=[TOKEN]))
    await FakeConnector().pull(
        make_client(FakeConnector.egress_domains, recording), date(2026, 1, 1), date(2026, 1, 1)
    )
    with pytest.raises(RecordingRefused, match="sensitive data"):
        save_fixture(tmp_path / "f.json", "fake_ads", recording)
    assert is_empty(tmp_path)
    leaks = fixture_leaks(fixture_document("fake_ads", recording.exchanges), [TOKEN])
    joined = "\n".join(leaks)
    for expected in ("known secret value", "Authorization", "access_token", "personal field", "secret field"):
        assert expected in joined, expected


def test_leak_scan_requires_the_redacted_marker() -> None:
    doc = fixture_document("x", [])
    doc["redacted"] = False
    assert "not marked redacted" in fixture_leaks(doc)


async def test_replay_gives_the_rows_of_the_live_pull(tmp_path: Path) -> None:
    start, end = date(2026, 1, 1), date(2026, 1, 1)
    live = await FakeConnector().pull(make_client(FakeConnector.egress_domains, FakeSource()), start, end)
    out = await record(
        FakeConnector(), start, end, tmp_path / "f.json", secret_values=[TOKEN], transport=FakeSource()
    )
    replay = ReplayTransport(load_fixture(out))
    client = make_client(FakeConnector.egress_domains, replay)
    assert await FakeConnector().pull(client, start, end) == live
    assert await FakeConnector().pull(client, start, end) == live  # pulled twice: same rows
    with pytest.raises(LookupError):
        await FakeConnector().pull(client, start + timedelta(1), end + timedelta(1))


def test_cli_records_a_redacted_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FAKE_TOKEN", TOKEN)
    out = tmp_path / "fixtures" / "fake.json"
    argv = [
        "dev",
        "record",
        "fake_ads",
        "--start",
        "2026-01-01",
        "--secret-env",
        "FAKE_TOKEN",
        "--out",
        str(out),
    ]
    assert main(argv, connectors=[FakeConnector], transport=FakeSource()) == 0
    assert TOKEN not in text_of(out)
    assert EMAIL not in text_of(out)
    assert fixture_leaks(load_fixture(out), [TOKEN]) == []
    printed = capsys.readouterr()
    assert TOKEN not in printed.out + printed.err


def test_cli_refuses_unknown_connector_and_unset_secret(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = str(tmp_path / "f.json")
    assert (
        main(["dev", "record", "nope", "--start", "2026-01-01", "--out", out], connectors=[FakeConnector])
        == 1
    )
    monkeypatch.delenv("FAKE_TOKEN", raising=False)
    argv = ["dev", "record", "fake_ads", "--start", "2026-01-01", "--secret-env", "FAKE_TOKEN", "--out", out]
    assert main(argv, connectors=[FakeConnector], transport=FakeSource()) == 1
    assert not Path(out).exists()


def test_cli_has_no_switch_to_skip_redaction(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["dev", "record", "--help"])
    help_text = capsys.readouterr().out.lower()
    assert "no-redact" not in help_text
    assert "raw" not in help_text


def test_registry_ids_are_unique() -> None:
    ids = [factory().id for factory in CONNECTORS]
    assert len(ids) == len(set(ids))
    with pytest.raises(KeyError):
        connector_by_id("not-a-connector")
