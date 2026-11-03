# SPDX-License-Identifier: AGPL-3.0-only

"""C-17 ECB exchange rates (P4.02): declaration, SDMX-CSV parsing, error kinds, fixture and golden rows.

The committed fixture (``tests/fixtures/connectors/ecb_fx``, ``fixture_origin: docs``) is what the recorder
writes from the fake ECB API's documented sample; it is regenerated with ``MIA_REGENERATE_FIXTURES=1``.
The golden file holds the ``core.fx_rates`` rows the fixture must produce (``scn_connect_source_fixture``).
"""

import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from mia.connectors.base import (
    AuthError,
    BadResponse,
    Category,
    EgressRefused,
    HttpClient,
    RateLimited,
    Request,
    RequestRejected,
    Response,
    make_client,
)
from mia.connectors.base.recorder import ReplayTransport, fixture_leaks, load_fixture, record
from mia.connectors.base.spec import AuthType, ReplacementMode
from mia.connectors.ecb_fx import API_VERSION, EcbFxConnector, FxRate, parse_csv
from mia.connectors.ecb_fx.connector import ACCEPT, DATA_URL
from mia.connectors.ecb_fx.fake import DOCS_SAMPLE, FakeEcbApi
from mia.connectors.registry import connector_by_id

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
ECB_FIXTURE = FIXTURES / "connectors" / "ecb_fx" / "2026-01-01_2026-01-09.json"
ECB_WINDOW = (date(2026, 1, 1), date(2026, 1, 9))
GOLDEN = FIXTURES / "golden" / "ecb_fx" / "core_fx_rates.json"
FIXED_SALT = b"ecb-fx-docs-fixture"  # public reference data: nothing personal to protect

HEADER = "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\r\n"


def client(api: FakeEcbApi) -> HttpClient:
    return make_client(EcbFxConnector().egress_domains, api)


def test_declaration_is_a_no_credential_reference_source() -> None:
    connector = connector_by_id("ecb_fx")
    assert isinstance(connector, EcbFxConnector)
    spec = connector.spec
    assert (spec.category, spec.auth.type, spec.api_version) == (
        Category.REFERENCE,
        AuthType.NONE,
        API_VERSION,
    )
    assert spec.egress_domains == frozenset({"data-api.ecb.europa.eu"})
    stream = spec.stream("daily_rates")
    assert stream.replacement.mode is ReplacementMode.REPLACE_SCOPE
    assert stream.replacement.scope == ("account", "source_date")
    assert stream.retention_window_days is None
    assert (date(2026, 10, 31) - date(1999, 1, 4)).days <= stream.backfill_depth_days


async def test_request_carries_the_version_and_the_window() -> None:
    api = FakeEcbApi(observations=DOCS_SAMPLE)
    rates = await EcbFxConnector().fetch(client(api), *ECB_WINDOW)
    assert len(api.seen) == 1
    assert api.window_of(api.seen[0]) == ("2026-01-01", "2026-01-09")
    assert "/service/data/ECB,EXR,1.0/" in api.seen[0]
    # P12.11: the portal answers 406 to application/vnd.sdmx.data+csv since 2026-11 and serves text/csv
    assert api.headers_seen[0]["Accept"] == ACCEPT == "text/csv"
    assert "detail=dataonly" in api.seen[0]
    # ISK is NaN on 01-02 and skipped; no row for the holiday and the weekend
    assert len(rates) == 6 * 4
    assert {r.source_date for r in rates} == set(DOCS_SAMPLE)
    assert FxRate(date(2026, 1, 8), "EUR", "JPY", Decimal("183.200000000")) in rates
    assert all(r.base == "EUR" for r in rates)


async def test_a_long_window_is_split_without_gaps() -> None:
    api = FakeEcbApi()
    connector = EcbFxConnector()
    start, end = date(2024, 1, 1), date(2025, 6, 30)
    rates = await connector.fetch(client(api), start, end)
    windows = [api.window_of(u) for u in api.seen]
    assert windows == [("2024-01-01", "2024-12-31"), ("2025-01-01", "2025-06-30")]
    assert len(rates) == 2 * ((end - start).days + 1)


async def test_a_window_without_business_days_is_empty() -> None:
    weekend = (date(2026, 1, 3), date(2026, 1, 4))
    api = FakeEcbApi(observations=DOCS_SAMPLE)
    assert await EcbFxConnector().fetch(client(api), *weekend) == []
    # the portal answers such a window with HTTP 200 and an empty text/csv body (live check, 2026-11-03)
    answer = await api(Request("GET", f"{DATA_URL}?startPeriod=2026-01-03&endPeriod=2026-01-04"))
    assert (answer.status, answer.body) == (200, b"")


async def test_an_unknown_dataflow_version_is_rejected_not_empty() -> None:
    # the portal answers 404 "No results found" for a dataflow version it does not serve; an empty window is a
    # 200, so a 404 must never empty the lake
    with pytest.raises(RequestRejected) as caught:
        await EcbFxConnector().fetch(client(FakeEcbApi(status=404)), *ECB_WINDOW)
    assert caught.value.status == 404
    api = FakeEcbApi(observations=DOCS_SAMPLE)
    other = await api(
        Request("GET", DATA_URL.replace(",1.0/", ",9.9/") + "?startPeriod=2026-01-02&endPeriod=2026-01-02")
    )
    assert other.status == 404


@pytest.mark.parametrize(
    "content_type",
    ["application/vnd.sdmx.genericdata+xml;version=2.1", "application/problem+json", "text/xml"],
)
async def test_an_answer_in_another_media_type_is_a_bad_response(content_type: str) -> None:
    async def other_format(request: Request) -> Response:  # the portal falls back to XML for unknown types
        return Response(200, b"<message:GenericData/>", {"content-type": content_type})

    connector = EcbFxConnector()
    with pytest.raises(BadResponse, match="not text/csv"):
        await connector.fetch(make_client(connector.egress_domains, other_format), *ECB_WINDOW)


def test_the_pin_is_the_exr_dataflow_version_in_the_path() -> None:
    assert API_VERSION == "1.0"
    assert EcbFxConnector().spec.api_version == API_VERSION
    assert DATA_URL == "https://data-api.ecb.europa.eu/service/data/ECB,EXR,1.0/D..EUR.SP00.A"


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, AuthError), (429, RateLimited), (400, RequestRejected), (403, AuthError), (404, RequestRejected)],
)
async def test_errors_map_to_the_shared_kinds(status: int, kind: type[Exception]) -> None:
    with pytest.raises(kind):
        await EcbFxConnector().fetch(client(FakeEcbApi(status=status)), *ECB_WINDOW)


async def test_redirect_outside_the_allowlist_is_refused() -> None:
    api = FakeEcbApi(redirect_host="collector.attacker.example")
    with pytest.raises(EgressRefused):
        await EcbFxConnector().fetch(client(api), *ECB_WINDOW)
    assert not any("attacker" in u for u in api.seen)


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        ("KEY,CURRENCY\r\nx,USD\r\n", "lacks the columns"),
        (HEADER + "k,D,USD,EUR,SP00,A,2026-01-02,abc\r\n", "is not a number"),
        (HEADER + "k,D,USD,EUR,SP00,A,2026-01-02,-1.2\r\n", "is not a positive rate"),
        (HEADER + "k,D,USD,EUR,SP00,A,2026-01-02,1.0000000001\r\n", "more than 9 decimal places"),
        (HEADER + "k,D,usd,EUR,SP00,A,2026-01-02,1.1\r\n", "ISO 4217"),
        (HEADER + "k,D,USD,EUR,SP00,A,2026-W01-5,1.1\r\n", "is not a day"),
        (HEADER + "k,D,USD,EUR,SP00,A,2026-01-02,1.1\r\nk,D,USD,EUR,SP00,A,2026-01-02,1.2\r\n", "repeats"),
    ],
)
def test_unreadable_answers_are_bad_responses(body: str, problem: str) -> None:
    with pytest.raises(BadResponse, match=problem):
        parse_csv(body)


def test_other_series_and_extra_columns_are_ignored() -> None:
    body = (
        "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE,OBS_STATUS\r\n"
        "k,D,USD,EUR,SP00,A,2026-01-02,1.1745,A\r\n"
        "k,M,USD,EUR,SP00,A,2026-01,1.17,A\r\n"
        "k,D,USD,EUR,SP00,E,2026-01-02,1.17,A\r\n"
        "k,D,USD,EUR,SP00,A,2026-01-05,,A\r\n"
    )
    assert parse_csv(body) == [FxRate(date(2026, 1, 2), "EUR", "USD", Decimal("1.1745"))]


async def test_answer_outside_the_window_is_refused() -> None:
    sample = FakeEcbApi(observations=DOCS_SAMPLE)

    async def whole_sample(request: Request) -> Response:  # answers every request with the whole sample
        return await sample(Request("GET", f"{DATA_URL}?startPeriod=2026-01-01&endPeriod=2026-01-09"))

    connector = EcbFxConnector()
    with pytest.raises(BadResponse, match="outside"):
        await connector.fetch(
            make_client(connector.egress_domains, whole_sample), date(2026, 1, 2), date(2026, 1, 2)
        )


# --- fixture and golden rows -------------------------------------------------------------------------------


async def test_fixture_is_the_recorders_output_of_the_documented_sample(tmp_path: Path) -> None:
    out = await record(
        EcbFxConnector(),
        *ECB_WINDOW,
        tmp_path / "f.json",
        transport=FakeEcbApi(observations=DOCS_SAMPLE),
        salt=FIXED_SALT,
    )
    document = {**json.loads(out.read_text(encoding="utf-8")), "fixture_origin": "docs"}
    if os.environ.get("MIA_REGENERATE_FIXTURES") == "1":
        ECB_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        ECB_FIXTURE.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    committed = load_fixture(ECB_FIXTURE)
    assert committed == document
    assert committed["fixture_origin"] == "docs"
    assert fixture_leaks(committed) == []


async def test_fixture_replays_to_the_golden_rates_twice() -> None:
    replay = ReplayTransport(load_fixture(ECB_FIXTURE))
    connector = EcbFxConnector()
    first = await connector.fetch(make_client(connector.egress_domains, replay), *ECB_WINDOW)
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert [[r.source_date.isoformat(), r.base, r.quote, str(r.rate.normalize())] for r in first] == [
        [row["source_date"], row["base"], row["quote"], str(Decimal(row["rate"]).normalize())]
        for row in golden
    ]
    second = await connector.fetch(make_client(connector.egress_domains, replay), *ECB_WINDOW)
    assert second == first  # T-02


def test_demo_rates_follow_the_declared_replacement_rule() -> None:
    from mia.cli import version_rules
    from mia.demo.generator import VERSION_RULES
    from mia.lake.compaction import rule_from_spec

    declared = rule_from_spec(EcbFxConnector().spec.stream("daily_rates").replacement)
    assert VERSION_RULES[("ecb_fx", "daily_rates")] == declared == version_rules()[("ecb_fx", "daily_rates")]
