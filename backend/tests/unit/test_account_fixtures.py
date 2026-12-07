# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P4.14: real-account fixtures and live check for RevenueCat and Google Play.

- The account fixtures (``fixture_origin: account``, in the account fixture folder outside the repo) were
  recorded with ``mia dev record --probe`` from the owner's accounts through the P4.19 read-only guard. They
  replay through the connectors' bounded ``live_probe`` (the read ``mia dev live-check`` makes) and pass
  the leak scan with the connectors' own rules.
- The recorder pseudonymises what the real RevenueCat answers carry beyond the key-based defaults: the
  customer id in per-customer URL paths, in the answer's ``url`` and in the ``starting_after`` cursor, the
  ``id`` of a ``customer`` object and the value of every non-attribution customer attribute. A personal
  path segment left in clear is a leak.
- UTF-16 report files (Play's ``text/csv; charset=utf-16le``) are recorded as text and replayed.
- The RevenueCat Charts list holds only charts with a daily series: the real ``subscription_status``
  answer has no cohorts, so the whole Charts pull failed on it.
- Differences the live check found in Google Play: the bucket URI Play Console copies is a folder of
  ``gs://pubsite_prod_<number>`` (no ``rev_``), and the cancellation survey files are
  ``freeform_<package>.csv`` with no month in the name (one cumulative file per app).
"""

import gzip
import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import pytest

from mia.connectors.app_store_connect.connector import AppStoreConnectConnector
from mia.connectors.base import AuthError, BadResponse, Request, Response, make_client
from mia.connectors.base.readonly import ReadOnlyTransport
from mia.connectors.base.recorder import (
    ACCOUNT_FIXTURES_ENV,
    ACCOUNT_ORIGIN,
    PSEUDONYM,
    SOURCE_FIXTURES,
    FixtureRedactor,
    RecordingRefused,
    RecordingTransport,
    ReplayTransport,
    account_fixture,
    account_fixture_root,
    fixture_leaks,
    load_fixture,
    record,
    save_fixture,
)
from mia.connectors.ecb_fx.connector import EcbFxConnector
from mia.connectors.google_ads.connector import GoogleAdsConnector
from mia.connectors.google_play import BUCKET_FAMILIES, GooglePlayConnector
from mia.connectors.google_play.bucket import SUBSCRIPTION_CANCELLATIONS, classify, object_rows
from mia.connectors.google_play.connector import ENV_BUCKET
from mia.connectors.google_play.fake import (
    DOCS_ACCOUNT,
    MAGIC_WEATHER,
    FakeGooglePlayApi,
    csv_text,
    docs_credential,
    docs_key,
    docs_sample,
    utf16,
)
from mia.connectors.revenuecat.charts import CHARTS, SNAPSHOT_CHARTS, parse_chart
from mia.connectors.revenuecat.connector import PERSONAL_PATHS, RevenueCatConnector, personal_json
from mia.connectors.revenuecat.fake import DOCS_SAMPLE, FakeRevenueCatApi
from mia.lake.writer import LakeWriter

WINDOW = (date(2026, 10, 31), date(2026, 11, 2))
ASC_WINDOW = (date(2026, 11, 21), date(2026, 11, 23))
RC_FIXTURE = account_fixture("revenuecat", "2026-10-31_2026-11-02.json")
PLAY_FIXTURE = account_fixture("google_play", "2026-10-31_2026-11-02.json")
ASC_FIXTURE = account_fixture("app_store_connect", "2026-11-21_2026-11-23.json")
GADS_FIXTURE = account_fixture("google_ads", "2026-11-21_2026-11-23.json")
CANCELLATION_COLUMNS = ("Cancellation Date", "Sku Id", "Country", "Response")


def _account(path: Path) -> dict[str, Any]:
    """A real-account recording from the owner's machine (never committed, P4.14); skip without it."""
    if not path.is_file():
        pytest.skip(f"real-account recording not on this machine: {path} (set {ACCOUNT_FIXTURES_ENV})")
    return load_fixture(path)


def strings(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return [value] if isinstance(value, str) else []


# --- account fixtures --------------------------------------------------------------------------------------


def test_account_fixtures_are_marked_and_pass_the_leak_scan_with_the_connector_rules() -> None:
    for path, connector in (
        (RC_FIXTURE, RevenueCatConnector()),
        (PLAY_FIXTURE, GooglePlayConnector()),
        (ASC_FIXTURE, AppStoreConnectConnector()),
        (GADS_FIXTURE, GoogleAdsConnector()),
    ):
        document = _account(path)
        assert document["fixture_origin"] == ACCOUNT_ORIGIN, path
        assert document["connector"] == connector.id
        leaks = fixture_leaks(
            document,
            personal_fields=frozenset(getattr(connector, "personal_fields", frozenset()))
            | frozenset(getattr(connector, "account_personal_fields", frozenset())),
            personal_paths=getattr(connector, "personal_paths", ()),
            personal_json=getattr(connector, "personal_json", None),
        )
        assert leaks == [], (path, leaks)
        # every request was a read the P4.19 guard lets through
        for exchange in document["exchanges"]:
            method, url = exchange["request"]["method"], exchange["request"]["url"]
            assert (
                method == "GET" or url == "https://oauth2.googleapis.com/token" or ":searchStream" in url
            ), (method, url)


def test_revenuecat_account_fixture_keeps_customer_ids_only_as_pseudonyms() -> None:
    document = _account(RC_FIXTURE)
    every = strings(document)
    segments = [m.group(1) for s in every for m in re.finditer(PERSONAL_PATHS[0], s)]
    assert segments, "the probe reads one customer's lists"
    assert all(PSEUDONYM.match(unquote(s)) for s in segments)
    for exchange in document["exchanges"]:
        body = exchange["response"].get("json") or {}
        for item in body.get("items") or []:
            if item.get("object") == "customer":
                assert PSEUDONYM.match(item["id"])
            if item.get("object") == "customer.attribute" and personal_json(item):
                assert PSEUDONYM.match(str(item["value"]))
        following = body.get("next_page")
        if following and "starting_after=" in following:
            assert re.search(r"starting_after=pii:[0-9a-f]{12}", following)


class _BeforeRestTransactions:
    """The P4.14 recording predates the event and transaction reads of P14.11: those two endpoints answer
    an empty list until the owner records the account again (``mia dev record revenuecat --probe``); every
    other request must still be in the recording."""

    def __init__(self, replay: ReplayTransport) -> None:
        self.replay = replay

    async def __call__(self, request: Request) -> Response:
        path = urlsplit(request.url).path
        if path.endswith(("/events", "/transactions")):
            body: dict[str, Any] = {"object": "list", "items": [], "next_page": None, "url": path}
            return Response(200, json.dumps(body).encode(), {"Content-Type": "application/json"})
        return await self.replay(request)


async def test_revenuecat_account_fixture_replays_through_the_live_probe() -> None:
    connector = RevenueCatConnector({"secret_key": "sk_replay_only"})
    replay = _BeforeRestTransactions(ReplayTransport(_account(RC_FIXTURE)))
    rows = await connector.live_probe(make_client(connector.egress_domains, replay), *WINDOW)
    streams = {key.split(":", 1)[0] for _day, key in rows}
    assert {"customers", "products"} <= streams
    assert sum(1 for _d, key in rows if key.startswith("customers:")) == 20  # one page of PROBE_LIMIT


async def test_google_play_account_fixture_replays_through_the_live_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = _account(PLAY_FIXTURE)
    urls = [urlsplit(e["request"]["url"]) for e in document["exchanges"]]
    bucket = next(u.path.split("/")[4] for u in urls if u.netloc == "storage.googleapis.com")
    package = next(u.path.split("/")[4] for u in urls if "voidedpurchases" in u.path)
    # the variable holds what Play Console's "Copy Cloud Storage URI" copies: a folder of the bucket
    monkeypatch.setenv(ENV_BUCKET, f"gs://{bucket}/earnings/")
    monkeypatch.delenv("MIA_PLAY_SERVICE_ACCOUNT_FILE", raising=False)
    connector = GooglePlayConnector(package=package)
    assert connector.bucket() == bucket
    assert re.fullmatch(r"pubsite_prod_\d+", bucket)
    replay = ReplayTransport(document)
    rows = await connector.live_probe(make_client(connector.egress_domains, replay), *WINDOW)
    streams = {key.split(":", 1)[0] for _day, key in rows}
    # every family's real names still match its pattern (cancellations included: freeform_<package>.csv)
    assert {f.stream for f in BUCKET_FAMILIES} <= streams
    downloaded = [(day, key) for day, key in rows if day and key.endswith("_overview.csv")]
    assert {key.split(":", 1)[0] for _d, key in downloaded} == {"stats_installs", "stats_crashes"}
    assert all(date.fromisoformat(day) for day, _key in downloaded)


async def test_asc_account_fixture_replays_through_pull(monkeypatch: pytest.MonkeyPatch) -> None:
    document = _account(ASC_FIXTURE)
    urls = [urlsplit(e["request"]["url"]) for e in document["exchanges"]]
    vendor = next(
        part.split("=", 1)[1]
        for u in urls
        for part in u.query.split("&")
        if part.startswith("filter%5BvendorNumber%5D=") or part.startswith("filter[vendorNumber]=")
    )
    monkeypatch.setenv("MIA_ASC_VENDOR_NUMBER", vendor)
    monkeypatch.delenv("MIA_ASC_ISSUER_ID", raising=False)
    monkeypatch.delenv("MIA_ASC_KEY_ID", raising=False)
    monkeypatch.delenv("MIA_ASC_PRIVATE_KEY_FILE", raising=False)
    connector = AppStoreConnectConnector()
    replay = ReplayTransport(document)
    rows = await connector.pull(make_client(connector.egress_domains, replay), *ASC_WINDOW)
    assert rows
    assert all(key.startswith(f"SALES:{day}:") for day, key in rows)


async def test_google_ads_account_fixture_replays_through_pull() -> None:
    from mia.connectors.google_ads.connector import DOCS_TOKEN
    from mia.connectors.google_ads.oauth import RefreshTokens

    document = _account(GADS_FIXTURE)
    urls = [urlsplit(e["request"]["url"]) for e in document["exchanges"]]
    customer = next(u.path.split("/")[3] for u in urls if ":searchStream" in u.path)
    connector = GoogleAdsConnector({"customer_id": customer})
    connector._tokens = RefreshTokens(None, None, None, lambda: datetime.now(UTC), static=DOCS_TOKEN)
    replay = ReplayTransport(document)
    rows = await connector.pull(make_client(connector.egress_domains, replay), *ASC_WINDOW)
    assert rows
    assert all(date.fromisoformat(day) and "/" in key for day, key in rows)


def test_gzipped_tsv_report_body_is_decompressed_redacted_and_kept_as_text() -> None:
    tsv_body = "SKU\tEmail\tUnits\nAPP1\tuser@example.com\t3\n"
    compressed = gzip.compress(tsv_body.encode("utf-8"), mtime=0)
    redactor = FixtureRedactor(salt=b"p425")
    recorded = redactor.body(compressed, {"Content-Type": "application/a-gzip"})
    assert "text" in recorded
    assert "user@example.com" not in recorded["text"]
    assert "pii:" in recorded["text"]
    assert "APP1\t" in recorded["text"]


# --- recorder rules ----------------------------------------------------------------------------------------


def test_connector_rules_pseudonymise_paths_cursors_customer_objects_and_attributes() -> None:
    redactor = FixtureRedactor(
        personal_fields=RevenueCatConnector.account_personal_fields,
        personal_paths=PERSONAL_PATHS,
        personal_json=personal_json,
        salt=b"p414",
    )
    url = redactor.url("https://api.revenuecat.com/v2/projects/p1/customers/user%2042/attributes?limit=20")
    segment = url.split("/customers/")[1].split("/")[0]
    assert PSEUDONYM.match(segment)
    assert segment == redactor.pseudonym("user 42")
    body = redactor.json(
        {
            "url": "/v2/projects/p1/customers/user 42/attributes",
            "next_page": "/v2/projects/p1/customers?starting_after=user-41&limit=20",
            "items": [
                {"object": "customer", "id": "user 42", "project_id": "p1"},
                {"object": "customer.attribute", "name": "$idfa", "value": "AAAA-1111"},
                {"object": "customer.attribute", "name": "$mediaSource", "value": "Apple Search Ads"},
                {"object": "product", "id": "prod_1"},
            ],
        }
    )
    assert body["url"] == f"/v2/projects/p1/customers/{segment}/attributes"
    assert "user-41" not in body["next_page"]
    assert "starting_after=pii:" in body["next_page"]
    customer, idfa, media, product = body["items"]
    assert customer["id"] == segment
    assert customer["project_id"] == "p1"
    assert PSEUDONYM.match(idfa["value"])
    assert media["value"] == "Apple Search Ads"
    assert product["id"] == "prod_1"


def test_a_personal_path_segment_in_clear_is_a_leak() -> None:
    document = {
        "format": "mia-connector-fixture",
        "version": 1,
        "connector": "revenuecat",
        "redacted": True,
        "exchanges": [
            {
                "request": {
                    "method": "GET",
                    "url": "https://x/v2/projects/p/customers/u-1/purchases",
                    "headers": {},
                },
                "response": {"status": 200, "headers": {}, "json": {"url": "/customers/u-1/purchases"}},
            }
        ],
    }
    leaks = fixture_leaks(document, personal_paths=PERSONAL_PATHS)
    assert len(leaks) == 2
    assert all("personal path segment" in leak for leak in leaks)
    assert fixture_leaks(document) == []  # without the connector's rule the scan cannot tell


async def test_utf16_report_bodies_are_recorded_as_text_and_probe_needs_a_probe(tmp_path: Path) -> None:
    line = {"Date": "2026-11-01", "Package name": "a.b", "Daily Crashes": "3", "Daily ANRs": "0"}
    text = csv_text(tuple(line), [line])
    redactor = FixtureRedactor(salt=b"p414")
    recorded = redactor.body(utf16(text), {"Content-Type": "text/csv; charset=utf-16le"})
    assert recorded == {"text": text.replace("\r\n", "\n")}
    no_bom = text.encode("utf-16-le")
    assert redactor.body(no_bom, {"Content-Type": "text/csv; charset=utf-16le"}) == recorded
    with pytest.raises(RecordingRefused, match="no bounded live probe"):
        await record(EcbFxConnector(), *WINDOW, tmp_path / "x.json", transport=_never, probe=True)


async def _never(request: Request) -> Response:
    raise AssertionError(f"nothing is sent: {request.url}")


async def test_account_rules_apply_to_account_recordings_and_docs_fixtures_keep_their_ids(
    tmp_path: Path,
) -> None:
    def recorded(path: Path) -> str:
        return path.read_text(encoding="utf-8")

    docs = await record(
        RevenueCatConnector(),
        *WINDOW,
        tmp_path / "docs.json",
        transport=FakeRevenueCatApi(projects=DOCS_SAMPLE),
    )
    assert "/customers/rc-user-001/" in recorded(docs)  # the documented sample's invented ids stay
    account = await record(
        RevenueCatConnector(),
        *WINDOW,
        tmp_path / "account.json",
        transport=FakeRevenueCatApi(projects=DOCS_SAMPLE),
        account_rules=True,
    )
    text = recorded(account)
    assert "rc-user-" not in text
    assert "/customers/pii:" in text
    assert "fixture_origin" not in json.loads(text)  # only a network recording is marked ``account``


# --- Google Play differences -------------------------------------------------------------------------------


def test_bucket_uri_accepts_the_copied_folder_and_both_bucket_names() -> None:
    connector = GooglePlayConnector()
    for uri, name in (
        ("gs://pubsite_prod_1234567890/earnings/", "pubsite_prod_1234567890"),
        ("gs://pubsite_prod_1234567890/stats/installs/", "pubsite_prod_1234567890"),
        ("gs://pubsite_prod_1234567890", "pubsite_prod_1234567890"),
        ("pubsite_prod_rev_01234567890123456789/", "pubsite_prod_rev_01234567890123456789"),
    ):
        assert connector.bucket({"bucket_uri": uri}) == name, uri
        assert connector.account_id({"bucket_uri": uri}) == name.rsplit("_", 1)[1]
    for bad in (
        "gs://my-own-bucket/",
        "gs://pubsite_prod_/",
        "gs://pubsite_prod_12 34/",
        "gs://x/pubsite_prod_1/",
    ):
        with pytest.raises(AuthError, match=r"gs://pubsite_prod_<number>"):
            connector.bucket({"bucket_uri": bad})


async def test_cancellation_files_are_cumulative_per_app_and_lines_carry_their_days(tmp_path: Path) -> None:
    name = f"subscriptions/cancellations/freeform_{MAGIC_WEATHER}.csv"
    obj = classify(name, "7", None, SUBSCRIPTION_CANCELLATIONS)
    assert obj is not None
    assert (obj.package, obj.month) == (MAGIC_WEATHER, None)
    assert classify("subscriptions/cancellations/notes.txt", "7", None, SUBSCRIPTION_CANCELLATIONS) is None
    lines = [
        {
            "Cancellation Date": "2025-12-30",
            "Sku Id": "pro.monthly",
            "Country": "TR",
            "Response": "too costly",
        },
        {"Cancellation Date": "2026-01-06", "Sku Id": "pro.monthly", "Country": "", "Response": ""},
    ]
    rows = object_rows(obj, csv_text(CANCELLATION_COLUMNS, lines))
    assert [(r["source_date"], r["report_month"]) for r in rows] == [
        (date(2025, 12, 30), "2025-12"),
        (date(2026, 1, 6), "2026-01"),
    ]
    # one pull per generation, its window the file's first to last day
    key = docs_key()
    developer = docs_sample()
    developer.objects.clear()
    developer.put(name, utf16(csv_text(CANCELLATION_COLUMNS, lines)))
    api = FakeGooglePlayApi(developer=developer, public_key=key.public_key())
    now = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
    connector = GooglePlayConnector(docs_credential(key), transport=api, now=lambda: now)
    result = await connector.pull_bucket_to_lake(
        make_client(connector.egress_domains, api),
        LakeWriter(tmp_path, clock=lambda: now),
        families=(SUBSCRIPTION_CANCELLATIONS,),
    )
    (pull,) = result.records
    assert (pull.stream, pull.account_id, pull.window_start, pull.window_end, pull.rows) == (
        "subscription_cancellations",
        DOCS_ACCOUNT,
        date(2025, 12, 30),
        date(2026, 1, 6),
        2,
    )


async def test_live_probe_reads_through_the_guard_and_downloads_no_user_text() -> None:
    key = docs_key()
    api = FakeGooglePlayApi(developer=docs_sample(), public_key=key.public_key())
    connector = GooglePlayConnector(docs_credential(key), transport=api, package=MAGIC_WEATHER)
    sent: list[str] = []

    async def spy(request: Request) -> Any:
        sent.append(f"{request.method} {request.url}")
        return await api(request)

    client = make_client(connector.egress_domains, ReadOnlyTransport(spy, connector.id))
    rows = await connector.live_probe(client, date(2026, 1, 5), date(2026, 1, 7))
    assert all(s.startswith("GET ") or s.endswith("/token") for s in sent)
    assert api.downloads == [
        f"stats/installs/installs_{MAGIC_WEATHER}_202601_overview.csv",
        f"stats/crashes/crashes_{MAGIC_WEATHER}_202601_overview.csv",
    ]
    assert (
        "2026-01-05",
        f"stats_installs:stats/installs/installs_{MAGIC_WEATHER}_202601_overview.csv",
    ) in rows
    assert json.dumps(rows)  # plain (day, key) pairs


# --- RevenueCat Charts difference --------------------------------------------------------------------------


def test_charts_list_leaves_out_the_cohortless_snapshot_chart() -> None:
    # the real subscription_status answer: values per measure, no cohort, start_date null (P4.14)
    snapshot = {
        "object": "chart_data",
        "display_name": "Subscription Status",
        "resolution": "day",
        "start_date": None,
        "measures": [{"display_name": "Total Active Subscriptions", "unit": "#"}],
        "values": [{"measure": 0, "value": 161.0}],
    }
    assert "subscription_status" in SNAPSHOT_CHARTS
    assert not set(SNAPSHOT_CHARTS) & set(CHARTS)
    with pytest.raises(BadResponse, match="cohort is not a timestamp"):
        parse_chart("subscription_status", snapshot, *WINDOW)


# --- real-account recordings stay outside the repo ---------------------------------------------------------


def test_no_committed_fixture_is_a_real_account_recording() -> None:
    """Real-account recordings hold the owner's business data and account ids: never in the repo (P4.14)."""
    committed = [
        path
        for path in sorted(SOURCE_FIXTURES.rglob("*.json"))
        if '"fixture_origin": "account"' in path.read_text(encoding="utf-8", errors="replace")
    ]
    assert committed == []


def test_a_real_account_recording_is_refused_inside_the_committed_fixture_folder(tmp_path: Path) -> None:
    async def never(_request: Request) -> Response:
        raise AssertionError("not called")

    recording = RecordingTransport(never, FixtureRedactor())
    inside = SOURCE_FIXTURES / "connectors" / "revenuecat" / "account" / "x.json"
    with pytest.raises(RecordingRefused, match="never written into"):
        save_fixture(inside, "revenuecat", recording, origin=ACCOUNT_ORIGIN)
    assert not inside.exists()


def test_the_account_fixture_folder_comes_from_the_environment_or_the_home_default() -> None:
    assert account_fixture_root({"MIA_ACCOUNT_FIXTURES": "/srv/rec"}) == Path("/srv/rec")
    assert account_fixture_root({}) == Path("~/.config/mia/account-fixtures").expanduser()
    env = {"MIA_ACCOUNT_FIXTURES": "/srv/rec"}
    assert account_fixture("ga4", "a.json", env) == Path("/srv/rec/ga4/a.json")
