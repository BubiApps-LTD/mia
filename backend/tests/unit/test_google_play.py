# SPDX-License-Identifier: AGPL-3.0-only

"""C-05 Google Play (P4.07): declaration, service-account tokens, the report bucket (UTF-16, header-name
mapping, generation-based re-download), Reporting API vitals, voided purchases, reviews, card.

The committed fixture (``tests/fixtures/connectors/google_play``, ``fixture_origin: docs``) is what the
recorder writes from the fake API's documented sample (voided purchases of 2026-01-05..07); it is
regenerated with ``MIA_REGENERATE_FIXTURES=1``. The golden file holds the raw ``voided_purchases`` rows
it must produce.
"""

import codecs
import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from mia.connectors.base import (
    AuthError,
    BadResponse,
    Category,
    ConnectionLevel,
    EgressRefused,
    PermissionMissing,
    RateLimited,
    TransientError,
    make_client,
)
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, Cursor, ReplacementMode
from mia.connectors.google_play import API_VERSION, BUCKET_FAMILIES, GooglePlayConnector
from mia.connectors.google_play.bucket import (
    REVIEW_FILES,
    SALES_FILES,
    STATS_INSTALLS,
    classify,
    decode_report,
    object_rows,
    parse_csv,
)
from mia.connectors.google_play.fake import (
    DOCS_ACCOUNT,
    DOCS_BUCKET,
    INSTALLS_COLUMNS,
    MAGIC_WEATHER,
    FakeGooglePlayApi,
    csv_text,
    docs_credential,
    docs_key,
    docs_sample,
    installs_line,
    query_of,
    utf16,
    zipped,
)
from mia.connectors.google_play.token import SCOPES, TOKEN_URL, load_service_account
from mia.connectors.google_play.vitals import CRASH_RATE, SLOW_START, vitals_rows
from mia.connectors.registry import connector_by_id
from mia.lake.writer import LakeWriter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
PLAY_FIXTURE = FIXTURES / "connectors" / "google_play" / "2026-01-05_2026-01-07.json"
PLAY_GOLDEN = FIXTURES / "golden" / "google_play" / "raw_voided_purchases.json"
PLAY_WINDOW = (date(2026, 1, 5), date(2026, 1, 7))
FIXED_SALT = b"google-play-docs-fixture"
NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
INSTALLS_COUNTRY = f"stats/installs/installs_{MAGIC_WEATHER}_202601_country.csv"


class Clock:
    def __init__(self, start: datetime = NOW, step: timedelta = timedelta(minutes=1)) -> None:
        self.now = start
        self.step = step

    def __call__(self) -> datetime:
        self.now += self.step
        return self.now


def setup(**fake: object) -> tuple[GooglePlayConnector, FakeGooglePlayApi]:
    key = docs_key()
    api = FakeGooglePlayApi(developer=docs_sample(), public_key=key.public_key(), **fake)  # type: ignore[arg-type]
    connector = GooglePlayConnector(docs_credential(key), transport=api, now=lambda: NOW)
    return connector, api


def credential_of(connector: GooglePlayConnector) -> dict[str, str]:
    """The credential the connector was made with (its key is the one the fake verifies)."""
    assert connector._credential is not None
    return dict(connector._credential)


def files(tmp_path: Path) -> list[Path]:
    return sorted(tmp_path.rglob("*.parquet"))


# --- declaration -------------------------------------------------------------------------------------------


def test_declaration_is_an_account_level_service_account_store_source() -> None:
    connector = connector_by_id("google_play")
    assert isinstance(connector, GooglePlayConnector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.connection_level, spec.api_version) == (
        Category.STORE,
        AuthType.SERVICE_ACCOUNT,
        ConnectionLevel.ACCOUNT,
        API_VERSION,
    )
    assert spec.egress_domains == frozenset(
        {
            "oauth2.googleapis.com",
            "storage.googleapis.com",
            "playdeveloperreporting.googleapis.com",
            "androidpublisher.googleapis.com",
        }
    )
    assert spec.auth.credential_schema["required"] == ["service_account_json", "bucket_uri"]
    assert spec.auth.credential_schema["properties"]["service_account_json"]["format"] == "textarea"
    assert spec.auth.notice
    assert spec.auth.steps
    names = [s.name for s in spec.streams]
    assert names == [f.stream for f in BUCKET_FAMILIES] + [
        "vitals_daily",
        "voided_purchases",
        "reviews",
        "base_plan_prices",
        "releases",
    ]
    for family in BUCKET_FAMILIES:
        stream = spec.stream(family.stream)
        assert stream.cursor is Cursor.FILE_LISTING
        assert (stream.replacement.mode, stream.replacement.scope, stream.replacement.source_revision) == (
            ReplacementMode.REPLACE_SCOPE,
            ("account", "object_name"),
            "generation",
        )
        assert "generation" in stream.caveats
    voided = spec.stream("voided_purchases")
    assert (
        voided.max_window_days,
        voided.restatement_days,
        voided.backfill_depth_days,
        voided.replacement.mode,
    ) == (30, 0, 0, ReplacementMode.KEYED_UPSERT)  # every daily pull reads all 30 days (P11.40)
    assert "vendor_computed" in spec.stream("vitals_daily").caveats


def test_demo_free_streams_follow_the_declared_rules() -> None:
    from mia.cli import version_rules
    from mia.lake.compaction import rule_from_spec

    rules = version_rules()
    for stream in GooglePlayConnector().spec.streams:
        assert rules[("google_play", stream.name)] == rule_from_spec(stream.replacement)
    # the demo's day files keep their own rule
    assert ("google_play", "installs_daily") in rules


# --- token -------------------------------------------------------------------------------------------------


async def test_token_is_traded_for_a_signed_read_only_assertion_and_renewed_before_expiry() -> None:
    key = docs_key()
    api = FakeGooglePlayApi(developer=docs_sample(), public_key=key.public_key())
    clock = Clock(step=timedelta(minutes=10))
    connector = GooglePlayConnector(docs_credential(key), transport=api, now=clock)
    client = make_client(connector.egress_domains, api)
    tokens = connector._tokens_for(None)
    first = await tokens.bearer(client)
    assert await tokens.bearer(client) == first  # cached
    assert len(api.assertions) == 1
    [assertion] = api.assertions
    assert assertion["header"]["alg"] == "RS256"
    claims = assertion["claims"]
    assert (claims["aud"], claims["iss"], claims["exp"] - claims["iat"]) == (
        TOKEN_URL,
        "mia-reader@example-project.iam.gserviceaccount.com",
        3600,
    )
    assert claims["scope"].split() == list(SCOPES)
    assert all(
        "readonly" in s or "read_only" in s or s.endswith(("reporting", "androidpublisher")) for s in SCOPES
    )
    for _ in range(6):  # 60 minutes later the cached token is close to expiry: a new trade
        await tokens.bearer(client)
    assert len(api.assertions) == 2


async def test_a_rejected_key_is_an_auth_error() -> None:
    connector, _ = setup(revoked=True)
    with pytest.raises(AuthError, match="rejected the service account key"):
        await connector.test_connection(docs_credential(docs_key()))


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("not json", "not the JSON key file"),
        (json.dumps({"type": "authorized_user"}), "not a service account key"),
        (
            json.dumps({"type": "service_account", "client_email": "a@b.c"}),
            "lacks client_email or private_key",
        ),
        (
            json.dumps({"type": "service_account", "client_email": "a@b.c", "private_key": "-----BEGIN X"}),
            "not readable",
        ),
    ],
)
def test_an_unreadable_key_is_an_auth_error_without_the_key(text: str, problem: str) -> None:
    with pytest.raises(AuthError, match=problem) as caught:
        load_service_account(text)
    assert "BEGIN" not in str(caught.value)


def test_a_non_rsa_key_is_refused() -> None:
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    document = {"type": "service_account", "client_email": "a@b.c", "private_key": pem.decode()}
    with pytest.raises(AuthError, match="not an RSA key"):
        load_service_account(json.dumps(document))


def test_the_bucket_uri_names_the_developer_account() -> None:
    connector = GooglePlayConnector()
    credential = {"bucket_uri": f"gs://{DOCS_BUCKET}/"}
    assert (connector.bucket(credential), connector.account_id(credential)) == (DOCS_BUCKET, DOCS_ACCOUNT)
    with pytest.raises(AuthError, match="report bucket"):
        connector.bucket({"bucket_uri": "gs://my-own-bucket/"})


# --- report files ------------------------------------------------------------------------------------------


def test_utf16_zip_and_utf8_files_decode_to_the_same_text() -> None:
    text = "Date,Package Name\n2026-01-05,com.example.app\n"
    assert decode_report(utf16(text), "f") == text
    assert decode_report(codecs.BOM_UTF16_BE + text.encode("utf-16-be"), "f") == text
    assert decode_report(text.encode("utf-16-le"), "f") == text  # no BOM: the NUL bytes tell
    assert decode_report(text.encode("utf-8"), "f") == text
    assert decode_report(zipped("salesreport_202512.csv", text), "f") == text
    with pytest.raises(BadResponse, match="exactly one CSV"):
        decode_report(zipped("readme.txt", text), "f")
    with pytest.raises(BadResponse, match="neither UTF-16 nor UTF-8"):
        decode_report(b"\xff\xfe\x00\xd8", "f")


def test_lines_are_mapped_by_header_name_not_by_position() -> None:
    obj = classify(INSTALLS_COUNTRY, "7", None, STATS_INSTALLS)
    assert obj is not None
    line = installs_line("2026-01-05", MAGIC_WEATHER, "US", "12", "14")
    shuffled = [*list(reversed(INSTALLS_COLUMNS)), "A Column Google Added"]
    [row] = object_rows(obj, csv_text(shuffled, [{**line, "A Column Google Added": "x"}]))
    fields = json.loads(row["fields_json"])
    assert (fields["Daily User Installs"], fields["Install events"], fields["A Column Google Added"]) == (
        "12",
        "14",
        "x",
    )
    assert (row["source_date"], row["package_name"], row["dimension"], row["line_number"]) == (
        date(2026, 1, 5),
        MAGIC_WEATHER,
        "country",
        2,
    )


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("Date,Package Name\n2026-01-05,a,b\n", "more cells than the header"),
        ("Date,Date\n2026-01-05,x\n", "header is malformed"),
        ("Date,Daily User Installs\n05/01/2026,1\n", "not a YYYY-MM-DD day"),
        ("Date,Daily User Installs\n2026-01-05,1.5\n", "is not an integer"),
        ("Package Name,Daily User Installs\nx,1\n", "no Date column"),
    ],
)
def test_a_line_the_models_cannot_read_is_a_bad_response(text: str, problem: str) -> None:
    obj = classify(INSTALLS_COUNTRY, "7", None, STATS_INSTALLS)
    assert obj is not None
    with pytest.raises(BadResponse, match=problem):
        object_rows(obj, text)


def test_object_names_are_classified_by_family() -> None:
    obj = classify("stats/installs/installs_com.my_app.pro_202512_app_version.csv", "12", "m", STATS_INSTALLS)
    assert obj is not None
    assert (obj.package, obj.month, obj.dimension) == ("com.my_app.pro", date(2025, 12, 1), "app_version")
    assert obj.revision == "stats/installs/installs_com.my_app.pro_202512_app_version.csv@" + "12".zfill(20)
    reviews = classify(f"reviews/reviews_{MAGIC_WEATHER}_202601.csv", "3", None, REVIEW_FILES)
    assert reviews is not None
    assert (reviews.package, reviews.dimension) == (MAGIC_WEATHER, None)
    sales = classify("sales/salesreport_202512.zip", "3", None, SALES_FILES)
    assert sales is not None
    assert (sales.package, sales.month) == (None, date(2025, 12, 1))
    assert classify("stats/installs/", "1", None, STATS_INSTALLS) is None
    assert classify("stats/installs/notes.txt", "1", None, STATS_INSTALLS) is None
    assert classify("stats/ratings/ratings_x_202601_country.csv", "1", None, STATS_INSTALLS) is None
    assert parse_csv('a,b\n"x, y",z\n', "f") == (("a", "b"), [("x, y", "z")])


async def test_each_object_generation_is_one_pull_and_only_changed_content_is_downloaded_again(
    tmp_path: Path,
) -> None:
    connector, api = setup()
    writer = LakeWriter(tmp_path, clock=Clock())
    client = make_client(connector.egress_domains, api)
    first = await connector.pull_bucket_to_lake(client, writer)
    developer = api.developer
    assert developer is not None
    assert len(first.records) == len(developer.objects) == 7
    # the finance families carry their parse revision (P15.21)
    assert {r.source_revision for r in first.records} == {
        f"{name}@{str(obj.generation).zfill(20)}" + ("#p2" if name.startswith("sales/") else "")
        for name, obj in developer.objects.items()
    }
    installs = next(r for r in first.records if r.source_revision.startswith(INSTALLS_COUNTRY))  # type: ignore[union-attr]
    assert (
        installs.stream,
        installs.account_id,
        installs.window_start,
        installs.window_end,
        installs.rows,
    ) == (
        "stats_installs",
        DOCS_ACCOUNT,
        date(2026, 1, 1),
        date(2026, 1, 31),
        3,
    )
    # every download asks for exactly the listed generation
    downloads = [query_of(u) for u in api.seen if "alt=media" in u]
    assert all(q["generation"] == str(developer.objects[n].generation) for q, n in zip(
        downloads, api.downloads, strict=True))  # fmt: skip

    # the next run with the cursor: nothing downloaded, nothing written (V-08)
    before = files(tmp_path)
    again = await connector.pull_bucket_to_lake(client, writer, seen=first.objects)
    assert (again.records, again.downloaded) == ([], ())
    # Google rewrites the month: same content under a new generation is not downloaded; new content is
    same = developer.objects[INSTALLS_COUNTRY].data
    developer.put(INSTALLS_COUNTRY, same)
    rewritten = await connector.pull_bucket_to_lake(client, writer, seen=again.objects)
    assert rewritten.downloaded == ()
    assert rewritten.objects[INSTALLS_COUNTRY][0] == str(developer.objects[INSTALLS_COUNTRY].generation)
    assert files(tmp_path) == before
    developer.put(
        INSTALLS_COUNTRY,
        utf16(csv_text(INSTALLS_COLUMNS, [installs_line("2026-01-05", MAGIC_WEATHER, "US", "13", "15")])),
    )
    changed = await connector.pull_bucket_to_lake(client, writer, seen=rewritten.objects)
    assert changed.downloaded == (INSTALLS_COUNTRY,)
    [record] = changed.records
    assert record.source_revision is not None
    assert installs.source_revision is not None
    assert record.source_revision > installs.source_revision  # one object's revisions order as text
    table = pq.read_table(tmp_path / record.files[0].path)
    assert table.column("line_number").to_pylist() == [2]


async def test_an_unreadable_bucket_prefix_names_the_permission(tmp_path: Path) -> None:
    connector, api = setup(forbidden=frozenset({"stats/"}))
    client = make_client(connector.egress_domains, api)
    with pytest.raises(PermissionMissing, match="report bucket") as caught:
        await connector.pull_bucket_to_lake(client, LakeWriter(tmp_path, clock=Clock()))
    assert not caught.value.optional  # the bucket itself is the connection's core permission
    # the financial reports need 'View financial data', which is optional (P11.40)
    connector, api = setup(forbidden=frozenset({"sales/"}))
    client = make_client(connector.egress_domains, api)
    with pytest.raises(PermissionMissing, match="View financial data") as caught:
        await connector.pull_bucket_to_lake(client, LakeWriter(tmp_path, clock=Clock()))
    assert caught.value.optional


# --- vitals ------------------------------------------------------------------------------------------------


async def test_vitals_query_daily_pacific_days_and_keep_googles_values(tmp_path: Path) -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    [record] = await connector.pull_vitals_to_lake(
        client, LakeWriter(tmp_path, clock=Clock()), MAGIC_WEATHER, date(2026, 1, 5), date(2026, 1, 6)
    )
    assert (record.stream, record.rows, record.window_start, record.window_end) == (
        "vitals_daily",
        6 + 3 + 2,
        date(2026, 1, 5),
        date(2026, 1, 6),
    )
    crash = next(q for q in api.queries if q["metric_set"] == "crashRateMetricSet")
    spec = crash["timelineSpec"]
    assert spec["aggregationPeriod"] == "DAILY"
    assert spec["startTime"] == {
        "year": 2026,
        "month": 1,
        "day": 5,
        "timeZone": {"id": "America/Los_Angeles"},
    }
    assert spec["endTime"]["day"] == 7  # end exclusive
    slow = next(q for q in api.queries if q["metric_set"] == "slowStartRateMetricSet")
    assert slow["dimensions"] == ["startType"]
    rows = pq.read_table(tmp_path / record.files[0].path).to_pylist()
    assert {
        (r["metric"], r["value"], r["dimensions_json"]) for r in rows if r["metric_set"] == SLOW_START.name
    } == {
        ("slowStartRate", "0.081", '{"startType":"COLD"}'),
        ("distinctUsers", "500", '{"startType":"COLD"}'),
    }
    assert {r["source_tz"] for r in rows} == {"America/Los_Angeles"}


def test_a_vitals_value_that_is_not_a_decimal_is_a_bad_response() -> None:
    body = {"rows": [{"aggregationPeriod": "DAILY", "startTime": {"year": 2026, "month": 1, "day": 5},
                      "metrics": [{"metric": "crashRate", "decimalValue": {"value": "NaN"}}]}]}  # fmt: skip
    with pytest.raises(BadResponse, match="not a decimal"):
        vitals_rows(CRASH_RATE, MAGIC_WEATHER, body)


# --- voided purchases and reviews --------------------------------------------------------------------------


async def test_voided_purchases_read_the_last_30_days_every_day(tmp_path: Path) -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    record = await connector.pull_voided_to_lake(
        client, LakeWriter(tmp_path, clock=Clock()), MAGIC_WEATHER, date(2026, 1, 10)
    )
    assert (record.stream, record.rows, record.window_start, record.window_end) == (
        "voided_purchases",
        2,
        date(2025, 12, 11),
        date(2026, 1, 10),
    )
    [url] = [u for u in api.seen if "voidedpurchases" in u]
    q = query_of(url)
    assert (q["type"], q["maxResults"]) == ("1", "1000")
    assert api.window_of(url) == ("2025-12-11", "2026-01-10")
    rows = pq.read_table(tmp_path / record.files[0].path).to_pylist()
    assert [(r["order_id"], r["voided_time"].isoformat(), r["voided_reason"]) for r in rows] == [
        ("GPA.3301-0000-0000-00001", "2026-01-05T10:00:00+00:00", 6),
        ("GPA.3301-0000-0000-00002..0", "2026-01-07T18:30:00+00:00", 1),
    ]


async def test_voided_purchases_follow_the_page_token() -> None:
    connector = GooglePlayConnector(transport=FakeGooglePlayApi(), package="com.example.contract")
    api = FakeGooglePlayApi()
    rows = await connector.pull(
        make_client(connector.egress_domains, api), date(2026, 1, 1), date(2026, 1, 3)
    )
    assert len(rows) == 6
    assert sum("voidedpurchases" in u for u in api.seen) == 2  # 3 a page, 6 rows
    assert "token=3" in api.seen[-1]


async def test_reviews_carry_the_user_comment_and_the_reply(tmp_path: Path) -> None:
    connector, api = setup()
    client = make_client(connector.egress_domains, api)
    record = await connector.pull_reviews_to_lake(client, LakeWriter(tmp_path, clock=Clock()), MAGIC_WEATHER)
    rows = pq.read_table(tmp_path / record.files[0].path).to_pylist()
    assert [(r["review_id"], r["rating"], r["app_version_name"], r["reply_text"]) for r in rows] == [
        ("gp:AOqpTOG1", 2, "3.2.1", "Fixed in 3.2.1, thanks!"),
        ("gp:AOqpTOG3", 4, "3.2.1", None),
    ]
    assert rows[0]["last_modified_at"].isoformat() == "2026-01-04T08:30:00+00:00"


# --- card, errors, egress ----------------------------------------------------------------------------------


async def test_discover_offers_every_app_as_a_store_app_binding() -> None:
    connector, _ = setup()
    parts = await connector.discover(credential_of(connector))
    assert [(p.selector_type, p.selector_value, p.label) for p in parts] == [
        ("store_app", "com.example.magicweather", "MagicWeather (com.example.magicweather)"),
        ("store_app", "com.example.pocketsky", "PocketSky (com.example.pocketsky)"),
    ]


async def test_connection_test_checks_the_bucket_and_reports_optional_permissions() -> None:
    connector, _ = setup()
    message = (await connector.test_connection(credential_of(connector))).message
    assert message == (
        f"2 app(s) visible; the report bucket {DOCS_BUCKET} is readable. Sales and earnings reports are "
        "readable. Reviews are readable. Vitals are readable. Subscription and product prices are readable."
    )
    connector, _ = setup(forbidden=frozenset({"sales/", "reviews"}))
    message = (await connector.test_connection(credential_of(connector))).message
    assert "Sales and earnings reports are not readable (optional; needs the 'View financial data'" in message
    assert "Reviews are not readable (optional" in message
    connector, _ = setup(forbidden=frozenset({"apps"}))
    with pytest.raises(PermissionMissing, match="View app information"):
        await connector.test_connection(credential_of(connector))
    connector, _ = setup()
    other_bucket = {**credential_of(connector), "bucket_uri": "gs://pubsite_prod_rev_999/"}
    with pytest.raises(PermissionMissing, match="report bucket"):
        await connector.test_connection(other_bucket)


@pytest.mark.parametrize(("status", "kind"), [(401, AuthError), (429, RateLimited), (500, TransientError)])
async def test_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    connector, api = setup(status=status)
    with pytest.raises(kind):
        await connector.pull_reviews_to_lake(
            make_client(connector.egress_domains, api), LakeWriter(Path("/nonexistent")), MAGIC_WEATHER
        )


async def test_a_token_not_issued_by_google_is_rejected() -> None:
    api = FakeGooglePlayApi(developer=docs_sample())
    connector = GooglePlayConnector(transport=api)
    client = make_client(connector.egress_domains, api)
    tokens = connector._tokens_for(None)
    tokens.static = "forged"
    with pytest.raises(AuthError):
        await connector.reviews(client, tokens, MAGIC_WEATHER)


async def test_redirect_outside_the_allowlist_is_refused() -> None:
    connector, api = setup(redirect_host="collector.attacker.example")
    with pytest.raises(EgressRefused):
        await connector.reviews(
            make_client(connector.egress_domains, api), connector._tokens_for(None), MAGIC_WEATHER
        )
    assert not any("attacker" in u for u in api.seen)


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    api = FakeGooglePlayApi(developer=docs_sample())
    out = await record(
        GooglePlayConnector(package=MAGIC_WEATHER),
        *PLAY_WINDOW,
        tmp_path / "f.json",
        transport=api,
        salt=FIXED_SALT,
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        PLAY_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        PLAY_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(PLAY_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []
    assert all(e["request"]["headers"]["Authorization"] == "[REDACTED]" for e in committed["exchanges"])
    tokens = [
        v["purchaseToken"] for e in committed["exchanges"] for v in e["response"]["json"]["voidedPurchases"]
    ]
    assert tokens
    assert all(t.startswith("pii:") for t in tokens)


async def test_fixture_replays_the_golden_rows_twice(tmp_path: Path) -> None:
    replay = ReplayTransport(load_fixture(PLAY_FIXTURE))
    connector = GooglePlayConnector(package=MAGIC_WEATHER, now=lambda: NOW)
    client = make_client(connector.egress_domains, replay)
    first = await connector.pull(client, *PLAY_WINDOW)
    assert first == [
        ("2026-01-05", "GPA.3301-0000-0000-00001"),
        ("2026-01-07", "GPA.3301-0000-0000-00002..0"),
    ]
    assert await connector.pull(client, *PLAY_WINDOW) == first  # T-02
    rows = await connector.voided_purchases(client, connector._tokens_for(None), MAGIC_WEATHER, *PLAY_WINDOW)
    shown = [
        {
            k: (v.isoformat() if isinstance(v, date | datetime) else v)
            for k, v in r.items()
            if k != "purchase_token"
        }
        for r in rows
    ]
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        PLAY_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        PLAY_GOLDEN.write_text(json.dumps(shown, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert shown == json.loads(PLAY_GOLDEN.read_text(encoding="utf-8"))
