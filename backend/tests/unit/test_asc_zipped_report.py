# SPDX-License-Identifier: AGPL-3.0-only

"""P11.72: a Sales & Trends report Apple sends as a ZIP archive is read, not a nightly "not UTF-8" failure.

On the pilot, SUBSCRIPTION_EVENT 2026-06-09 came back (HTTP 200, ``Content-Type: application/gzip``,
``Content-Encoding: gzip``) as a deflated ZIP archive holding one ``Subscription_Event_<vendor>_20260609_
V1_3.txt.gz`` member, itself the usual UTF-8 TSV; every other day is the gzip file itself. ``decode_body``
took the archive for text and failed every backfill and gap fill of that day (``transient_exhausted``). The
recorder refuses binary bodies, so the fake serves that shape (``FakeAppStoreConnectApi.zipped``) with
invented lines (docs/connectors/app-store-connect.md).
"""

import gzip
import io
import json
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pyarrow.parquet as pq
import pytest

from mia.connectors.app_store_connect import SALES_REPORTS, AppStoreConnectConnector
from mia.connectors.app_store_connect.fake import (
    DOCS_VENDOR,
    FakeAppStoreConnectApi,
    docs_credential,
    docs_key,
    docs_sample,
    zipped_report,
)
from mia.connectors.app_store_connect.reports import SUBSCRIPTION_EVENT, decode_body
from mia.connectors.base import BadResponse, make_client
from mia.lake.writer import LakeWriter

DAY = date(2026, 1, 5)
NOW = datetime(2026, 1, 10, 18, 0, tzinfo=UTC)
TEXT = "Event Date\tEvent\tCountry\tQuantity\n01/05/2026\tSubscribe\tJP\t1\n01/05/2026\tCancel\tTR\t2\n"


async def _pull(root: Path, zipped: frozenset[tuple[str, str]]) -> None:
    """One SUBSCRIPTION_EVENT pull of DAY into a fresh lake at ``root``."""
    key = docs_key()
    api = FakeAppStoreConnectApi(team=docs_sample(), public_key=key.public_key(), zipped=zipped)
    connector = AppStoreConnectConnector(docs_credential(key), transport=api, now=lambda: NOW)
    records = await connector.pull_reports_to_lake(
        make_client(connector.egress_domains, api), LakeWriter(root), DAY, DAY, [SUBSCRIPTION_EVENT]
    )
    assert [(r.stream, r.status, r.rows) for r in records] == [("subscription_event_daily", "written", 1)]


def _fields(root: Path) -> list[str]:
    """The ``fields_json`` lines written under ``root``."""
    files = sorted(root.rglob("*.parquet"))
    return [str(row) for f in files for row in pq.read_table(f).column("fields_json").to_pylist()]


async def test_the_zipped_report_day_is_written_like_a_gzip_day(tmp_path: Path) -> None:
    await _pull(tmp_path / "zip", frozenset({("SUBSCRIPTION_EVENT", DAY.isoformat())}))
    await _pull(tmp_path / "gz", frozenset())
    zipped, plain = _fields(tmp_path / "zip"), _fields(tmp_path / "gz")
    assert zipped == plain
    assert len(zipped) == 1
    assert json.loads(zipped[0])["Event"]


def test_the_pilots_archive_shape_decodes_to_its_member_text() -> None:
    body = zipped_report("SUBSCRIPTION_EVENT", DOCS_VENDOR, "2026-06-09", TEXT)
    assert body[:4] == b"PK\x03\x04"
    assert decode_body(body, "SUBSCRIPTION_EVENT 2026-06-09") == TEXT


def test_an_archive_member_that_is_plain_text_is_read_too() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Subscription_Event.txt", TEXT.encode("utf-8"))
    assert decode_body(out.getvalue(), "w") == TEXT


def _archive(*members: tuple[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members:
            archive.writestr(name, data)
    return out.getvalue()


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (_archive(), "holds 0 files"),
        (_archive(("a.txt.gz", gzip.compress(b"x")), ("b.txt.gz", gzip.compress(b"y"))), "holds 2 files"),
        (_archive(("a.txt.gz", b"\x1f\x8bnot gzip")), "not a readable gzip file"),
        (_archive(("a.txt", "café".encode("latin-1"))), "not UTF-8 text"),
        (b"PK\x03\x04" + b"\x00" * 40, "not a readable ZIP archive"),
    ],
)
def test_an_archive_that_is_not_one_readable_report_stays_a_bad_response(body: bytes, problem: str) -> None:
    with pytest.raises(BadResponse, match=problem):
        decode_body(body, "SUBSCRIPTION_EVENT 2026-06-09")


def test_every_daily_report_kind_reads_an_archive() -> None:
    for kind in SALES_REPORTS:
        body = zipped_report(kind.report_type, "85012345", "2026-01-05", TEXT)
        assert decode_body(body, kind.report_type) == TEXT


# --- the network transport (P11 review r1) -------------------------------------------------------------


async def _over_httpx(body: bytes, headers: dict[str, str]) -> bytes:
    """``body`` answered with ``headers`` through the production ``HttpxTransport`` (in-memory httpx)."""
    from mia.connectors.base import HttpxTransport, Request

    def handler(request: httpx.Request) -> httpx.Response:
        # a streamed answer, as off the network: httpx decodes it on read, unlike ``content=``
        return httpx.Response(200, stream=httpx.ByteStream(body), headers=headers)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    transport = HttpxTransport(resolve=lambda host: ["93.184.215.14"], client=http)
    response = await transport(Request("GET", "https://api.appstoreconnect.apple.com/v1/salesReports"))
    assert isinstance(response.body, bytes)
    return response.body


async def test_the_archive_labelled_gzip_passes_the_network_transport() -> None:
    # Review r1 regression: the pilot's answer said ``Content-Encoding: gzip`` over ZIP bytes; httpx decoded
    # it before decode_body saw it and raised DecodingError, so only the fake transport read the archive
    archive = zipped_report("SUBSCRIPTION_EVENT", DOCS_VENDOR, "2026-06-09", TEXT)
    labelled = {"Content-Type": "application/gzip", "Content-Encoding": "gzip"}
    body = await _over_httpx(archive, labelled)
    assert body == archive
    assert decode_body(body, "SUBSCRIPTION_EVENT 2026-06-09") == TEXT


async def test_a_gzip_answer_is_still_decoded_by_the_network_transport() -> None:
    labelled = {"Content-Type": "application/gzip", "Content-Encoding": "gzip"}
    assert await _over_httpx(gzip.compress(TEXT.encode()), labelled) == TEXT.encode()
    assert await _over_httpx(gzip.compress(TEXT.encode()), {"Content-Type": "application/a-gzip"}) == (
        gzip.compress(TEXT.encode())
    )
    assert decode_body(await _over_httpx(gzip.compress(TEXT.encode()), {}), "w") == TEXT
