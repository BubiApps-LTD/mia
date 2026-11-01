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


# --- P1 review r1: form bodies, URLs inside values, arrays, personal query parameters ------------------


def _exchange(request: Request, body: object, ctype: str = "application/json") -> dict[str, Any]:
    raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
    return FixtureRedactor().exchange(request, Response(200, raw, {"Content-Type": ctype}))


def _saved(tmp_path: Path, exchanges: list[dict[str, Any]]) -> str:
    recording = RecordingTransport(FakeSource(), FixtureRedactor())
    recording.exchanges.extend(exchanges)
    return text_of(save_fixture(tmp_path / "f.json", "fake_ads", recording))


def test_form_encoded_request_fields_are_redacted(tmp_path: Path) -> None:
    form = "Content-Type"
    request = Request(
        "POST",
        "https://api.fake.example/oauth/token",
        {form: "application/x-www-form-urlencoded"},
        b"client_secret=review-canary-form-secret&grant_type=client_credentials&user_id=review-person-1",
    )
    exchange = _exchange(request, {"ok": True})
    text = exchange["request"]["body"]["text"]
    fields = parse_qs(text)
    assert fields["client_secret"] == [REDACTED]
    assert fields["grant_type"] == ["client_credentials"]
    assert fields["user_id"][0].startswith("pii:")
    raw = _saved(tmp_path, [exchange])
    assert "review-canary-form-secret" not in raw
    assert "review-person-1" not in raw


def test_leak_scan_catches_an_unredacted_form_body() -> None:
    exchange = {
        "request": {
            "method": "POST",
            "url": "https://api.fake.example/oauth/token",
            "headers": {"Content-Type": "application/x-www-form-urlencoded"},
            "body": {"text": "client_secret=review-canary-form-secret&grant_type=client_credentials"},
        },
        "response": {"status": 200, "headers": {}, "json": {}},
    }
    leaks = "\n".join(fixture_leaks(fixture_document("fake_ads", [exchange])))
    assert "client_secret" in leaks


def test_credentials_in_urls_inside_response_values_are_redacted(tmp_path: Path) -> None:
    request = Request("GET", "https://api.fake.example/v1/data")
    body = {
        "paging": {
            "next": "https://api.fake.example/data?after=c2&access_token=review-pagination-token",
            "relative": "/data?user_id=review-person-9&page_token=3",
        }
    }
    exchange = _exchange(request, body)
    paging = exchange["response"]["json"]["paging"]
    next_query = parse_qs(urlsplit(paging["next"]).query)
    assert next_query["access_token"] == [REDACTED]
    assert next_query["after"] == ["c2"]
    rel_query = parse_qs(urlsplit(paging["relative"]).query)
    assert rel_query["user_id"][0].startswith("pii:")
    assert rel_query["page_token"] == ["3"]
    raw = _saved(tmp_path, [exchange])
    assert "review-pagination-token" not in raw
    assert "review-person-9" not in raw


def test_leak_scan_catches_a_credential_in_a_url_inside_a_value() -> None:
    exchange = {
        "request": {"method": "GET", "url": "https://api.fake.example/v1/data", "headers": {}},
        "response": {
            "status": 200,
            "headers": {},
            "json": {
                "paging": {"next": "https://api.fake.example/data?access_token=review-pagination-token"}
            },
        },
    }
    leaks = "\n".join(fixture_leaks(fixture_document("fake_ads", [exchange])))
    assert "access_token" in leaks


def test_sensitive_fields_holding_arrays_are_redacted(tmp_path: Path) -> None:
    request = Request("GET", "https://api.fake.example/v1/data")
    body = {
        "user_id": ["review-person-123", "review-person-124"],
        "access_token": ["review-array-token", ["review-nested-token"]],
        "campaigns": ["c-1", "c-2"],
    }
    exchange = _exchange(request, body)
    out = exchange["response"]["json"]
    assert all(v.startswith("pii:") for v in out["user_id"])
    assert out["access_token"] == [REDACTED, [REDACTED]]
    assert out["campaigns"] == ["c-1", "c-2"]
    raw = _saved(tmp_path, [exchange])
    for leak in ("review-person-123", "review-array-token", "review-nested-token"):
        assert leak not in raw


def test_leak_scan_catches_sensitive_arrays() -> None:
    exchange = {
        "request": {"method": "GET", "url": "https://api.fake.example/v1/data", "headers": {}},
        "response": {
            "status": 200,
            "headers": {},
            "json": {"user_id": ["review-person-123"], "access_token": ["review-array-token"]},
        },
    }
    leaks = "\n".join(fixture_leaks(fixture_document("fake_ads", [exchange])))
    assert "user_id" in leaks
    assert "access_token" in leaks


def test_an_integer_status_code_is_kept_and_a_string_code_redacted() -> None:
    """TikTok's envelope ``"code": 0`` is a status (P6.04); an OAuth ``code`` (a string) stays a secret."""
    request = Request("GET", "https://api.fake.example/v1/data")
    out = _exchange(request, {"code": 40100, "data": {"code": "review-oauth-code"}})["response"]["json"]
    assert out == {"code": 40100, "data": {"code": REDACTED}}
    exchange = {
        "request": {"method": "GET", "url": "https://api.fake.example/v1/data", "headers": {}},
        "response": {"status": 200, "headers": {}, "json": {"code": 0, "data": {"code": "review-oauth"}}},
    }
    leaks = fixture_leaks(fixture_document("fake_ads", [exchange]))
    assert len(leaks) == 1
    assert ".data.code" in leaks[0]


def test_personal_query_parameters_are_pseudonymised(tmp_path: Path) -> None:
    redactor = FixtureRedactor()
    url = redactor.url("https://api.fake.example/users?user_id=review-person-456&fields=name")
    query = parse_qs(urlsplit(url).query)
    assert query["user_id"][0].startswith("pii:")
    assert query["fields"] == ["name"]
    assert redactor.url(url) == url  # idempotent: a pseudonym is not hashed again
    assert query["user_id"][0] == redactor.pseudonym("review-person-456")  # joins with JSON fields
    request = Request("GET", "https://api.fake.example/users?user_id=review-person-456")
    raw = _saved(tmp_path, [_exchange(request, {"ok": True})])
    assert "review-person-456" not in raw


def test_leak_scan_catches_a_personal_query_parameter() -> None:
    exchange = {
        "request": {"method": "GET", "url": "https://api.fake.example/users?user_id=review-person-456"},
        "response": {"status": 200, "headers": {}, "json": {}},
    }
    leaks = "\n".join(fixture_leaks(fixture_document("fake_ads", [exchange])))
    assert "user_id" in leaks


async def test_replay_matches_requests_with_personal_query_parameters(tmp_path: Path) -> None:
    async def source(request: Request) -> Response:
        return Response(200, b'{"data": [{"date": "2026-01-01", "campaign_id": "c-1"}]}', {})

    class ByUser(FakeConnector):
        async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
            body = await client.get("https://api.fake.example/v1/users", params={"user_id": "u-7"})
            data = body["data"]
            assert isinstance(data, list)
            return [(r["date"], r["campaign_id"]) for r in data]

    start = date(2026, 1, 1)
    out = await record(ByUser(), start, start, tmp_path / "f.json", transport=source)
    assert "u-7" not in text_of(out)
    client = make_client(FakeConnector.egress_domains, ReplayTransport(load_fixture(out)))
    assert await ByUser().pull(client, start, start) == [("2026-01-01", "c-1")]


async def test_replay_tells_posts_to_one_url_apart_by_their_body() -> None:
    """P6.02: a POST API that takes its query in the body (Adapty Analytics Export) replays per body."""
    url = "https://api.fake.example/v1/metrics/"
    exchanges = [
        {
            "request": {"method": "POST", "url": url, "headers": {}, "body": {"json": {"chart_id": chart}}},
            "response": {"status": 200, "headers": {}, "json": {"chart": chart}},
        }
        for chart in ("a", "b")
    ]
    replay = ReplayTransport({"exchanges": exchanges})
    for _ in range(2):  # a second pull asks the same bodies again
        for chart in ("b", "a"):
            answer = await replay(Request("POST", url, {}, json.dumps({"chart_id": chart}).encode()))
            assert answer.body == {"chart": chart}
    # a body that was never recorded falls back to the URL's answers in recording order
    other = await replay(Request("POST", url, {}, b'{"chart_id": "c"}'))
    assert other.body == {"chart": "a"}
