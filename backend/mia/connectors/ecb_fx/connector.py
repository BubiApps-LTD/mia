# SPDX-License-Identifier: AGPL-3.0-only

"""C-17 ECB exchange rates (docs/connectors/ecb-fx.md): daily euro reference rates, no credential.

One stream, ``daily_rates``: every daily euro foreign exchange reference rate (series ``EXR`` with key
``D..EUR.SP00.A``) from the ECB Data Portal's SDMX 2.1 REST data API, as ``text/csv``. Each observation
is the number of units of ``CURRENCY`` for one ``CURRENCY_DENOM`` (always EUR); the raw row keeps it as
``base`` = EUR, ``quote`` = the currency, ``rate`` exact as published (``DECIMAL(38,9)``, never a float).
MIA computes no cross rate (U-01); the agent does.

- **T-08:** the pinned version is the version of the ECB's ``EXR`` dataflow, named in every request path as
  ``ECB,EXR,1.0`` (the portal answers an unknown version with HTTP 404). Every request sends
  ``Accept: text/csv``, the ID-coded CSV (``KEY``, one column per dimension, ``TIME_PERIOD``, ``OBS_VALUE``);
  the portal answers HTTP 406 to ``application/vnd.sdmx.data+csv`` since 2026-11 (P12.11), and its
  ``application/vnd.ecb.data+csv`` variant carries labels instead of codes. An answer in any other media
  type is a ``BadResponse``.
- **Windows:** a pull is split into ``max_window_days`` chunks, oldest first. A window with no observation
  (a weekend, a TARGET holiday) is answered with HTTP 200 and an empty body and is an empty window. HTTP 404
  (an unknown dataflow version or series) is a ``RequestRejected``, never an empty window, so a withdrawn
  version cannot silently empty the lake.
- **Lake:** one pull per requested window under the single account ``ecb``; the stream replaces the
  account days of its window (``replace_scope``), so a day the ECB withdrew disappears with the next pull.
- **Fake API** (``fake.py``): the contract suite and the fixture scenario drive it through the base client.
"""

import csv
import io
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final

import pyarrow as pa

from mia.connectors.base import (
    BadResponse,
    ConnectorSpec,
    HttpClient,
    load_spec,
    split_window,
)
from mia.connectors.base.spec import RateLimitSpec
from mia.lake.manifest import PullRecord
from mia.lake.writer import LakeWriter, PullMeta

API_VERSION: Final = "1.0"
"""Version of the ECB ``EXR`` dataflow the data API is asked for (T-08, docs/deprecations.yaml)."""

HOST: Final = "data-api.ecb.europa.eu"
DATA_URL: Final = f"https://{HOST}/service/data/ECB,EXR,{API_VERSION}/D..EUR.SP00.A"
ACCEPT: Final = "text/csv"
"""The media type the portal serves the ID-coded CSV as (it lists no versioned SDMX-CSV type, P12.11)."""
SOURCE: Final = "ecb_fx"
STREAM: Final = "daily_rates"
ACCOUNT: Final = "ecb"
"""The ECB has no accounts; its one public data set is the stream's single account."""
SOURCE_TZ: Final = "Europe/Berlin"
"""Reference rates are fixed for the business day in Frankfurt."""
RATE_TYPE: Final = pa.decimal128(38, 9)
_SCALE: Final = Decimal("0.000000001")
_REQUIRED: Final = (
    "FREQ",
    "CURRENCY",
    "CURRENCY_DENOM",
    "EXR_TYPE",
    "EXR_SUFFIX",
    "TIME_PERIOD",
    "OBS_VALUE",
)
_MISSING: Final = frozenset({"", "nan", "na", "-"})
_DAY: Final = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")

_COLUMNS: Final[tuple[tuple[str, pa.DataType], ...]] = (
    ("source_date", pa.date32()),
    ("source_tz", pa.string()),
    ("base", pa.string()),
    ("quote", pa.string()),
    ("rate", RATE_TYPE),
)
SCHEMA: Final[pa.Schema] = pa.schema([pa.field(name, kind, nullable=False) for name, kind in _COLUMNS])
"""The raw ``ecb_fx/daily_rates`` pull (the lake adds the provenance columns, V-02)."""


@dataclass(frozen=True, slots=True, order=True)
class FxRate:
    """One reference rate: ``rate`` units of ``quote`` for one ``base`` on ``source_date``."""

    source_date: date
    base: str
    quote: str
    rate: Decimal


def _rate(text: str, where: str) -> Decimal | None:
    if text.strip().lower() in _MISSING:
        return None
    try:
        value = Decimal(text.strip())
    except InvalidOperation:
        raise BadResponse(f"{where}: OBS_VALUE {text[:20]!r} is not a number") from None
    if not value.is_finite() or value <= 0:
        raise BadResponse(f"{where}: OBS_VALUE {text[:20]!r} is not a positive rate")
    exact = value.quantize(_SCALE)
    if exact != value:
        raise BadResponse(f"{where}: OBS_VALUE {text[:20]!r} has more than 9 decimal places")
    return exact


def parse_csv(body: str) -> list[FxRate]:
    """The daily EUR reference rates of one CSV answer; other columns and series are ignored.

    An empty answer is the portal's "no observation in the window".
    """
    if not body.strip():
        return []
    reader = csv.DictReader(io.StringIO(body))
    missing = [c for c in _REQUIRED if c not in (reader.fieldnames or ())]
    if missing:
        raise BadResponse(f"CSV answer lacks the columns {', '.join(missing)}")
    rates: list[FxRate] = []
    for line, row in enumerate(reader, start=2):
        where = f"line {line}"
        if (row["FREQ"], row["CURRENCY_DENOM"], row["EXR_TYPE"], row["EXR_SUFFIX"]) != (
            "D",
            "EUR",
            "SP00",
            "A",
        ):
            continue
        quote = (row["CURRENCY"] or "").strip()
        if len(quote) != 3 or not quote.isalpha() or not quote.isupper():
            raise BadResponse(f"{where}: CURRENCY {quote[:10]!r} is not an ISO 4217 code")
        period = (row["TIME_PERIOD"] or "").strip()
        try:
            if not _DAY.match(period):
                raise ValueError(period)
            day = date.fromisoformat(period)
        except ValueError:
            raise BadResponse(f"{where}: TIME_PERIOD is not a day") from None
        rate = _rate(row["OBS_VALUE"] or "", where)
        if rate is not None:
            rates.append(FxRate(day, "EUR", quote, rate))
    keys = [(r.source_date, r.quote) for r in rates]
    if len(set(keys)) != len(keys):
        raise BadResponse("CSV answer repeats a currency on one day")
    return sorted(rates)


def to_batch(rates: Sequence[FxRate]) -> pa.RecordBatch:
    """The raw rows of ``rates`` in ``SCHEMA``."""
    return pa.RecordBatch.from_arrays(
        [
            pa.array([r.source_date for r in rates], pa.date32()),
            pa.array([SOURCE_TZ] * len(rates), pa.string()),
            pa.array([r.base for r in rates], pa.string()),
            pa.array([r.quote for r in rates], pa.string()),
            pa.array([r.rate for r in rates], RATE_TYPE),
        ],
        schema=SCHEMA,
    )


class EcbFxConnector:
    """The C-17 connector: ``fetch`` reads a window, ``pull_to_lake`` writes it as one pull."""

    id: str = SOURCE
    API_VERSION: str = API_VERSION

    def __init__(self, spec_path: Path | None = None) -> None:
        self.spec: ConnectorSpec = load_spec(
            spec_path or Path(__file__).with_name("connector.yaml"), API_VERSION
        )
        self.egress_domains: frozenset[str] = self.spec.egress_domains
        self.rate_limit: RateLimitSpec = self.spec.rate_limit
        self.max_window_days: int = self.spec.stream(STREAM).max_window_days

    @staticmethod
    def contract_api(host: str, status: int = 200, next_host: str | None = None) -> object:
        """The fake ECB API ``connector:contract`` drives this connector with."""
        from mia.connectors.ecb_fx.fake import FakeEcbApi

        return FakeEcbApi(host=host, status=status, redirect_host=next_host)

    async def fetch_window(self, client: HttpClient, start: date, end: date) -> list[FxRate]:
        """Every rate of ``[start, end]`` (at most ``max_window_days``) in one request."""
        if (end - start).days + 1 > self.max_window_days:
            raise ValueError(f"window {start}..{end} is longer than {self.max_window_days} days")
        response = await client.request(
            "GET",
            DATA_URL,
            params={
                "startPeriod": start.isoformat(),
                "endPeriod": end.isoformat(),
                "detail": "dataonly",
            },
            headers={"Accept": ACCEPT},
        )
        media = _media_type(response.headers)
        if media is not None and media != ACCEPT:
            raise BadResponse(f"answer from {HOST} is {media[:60]!r}, not {ACCEPT}")
        body = response.body
        if not isinstance(body, bytes | bytearray):
            raise BadResponse(f"answer from {HOST} is not {ACCEPT}")
        try:
            text = bytes(body).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise BadResponse(f"answer from {HOST} is not UTF-8 text") from None
        rates = parse_csv(text)
        outside = [r for r in rates if not start <= r.source_date <= end]
        if outside:
            raise BadResponse(f"answer from {HOST} holds days outside {start}..{end}")
        return rates

    async def fetch(self, client: HttpClient, start: date, end: date) -> list[FxRate]:
        """Every rate of ``[start, end]``, split into ``max_window_days`` requests, oldest first."""
        rates: list[FxRate] = []
        for chunk_start, chunk_end in split_window(start, end, self.max_window_days):
            rates += await self.fetch_window(client, chunk_start, chunk_end)
        return rates

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        """``(day, base/quote)`` of every rate of the window (``connector:contract``, ``mia dev record``)."""
        return [
            (r.source_date.isoformat(), f"{r.base}/{r.quote}") for r in await self.fetch(client, start, end)
        ]

    async def pull_to_lake(
        self, client: HttpClient, writer: LakeWriter, start: date, end: date
    ) -> list[PullRecord]:
        """Pull ``[start, end]`` and write one lake pull per ``max_window_days`` chunk (V-02, V-08).

        Each pull replaces the account days of its window: an empty window is an explicit ``empty`` pull, an
        unchanged one writes no file. Only the writer process calls this (T-01).
        """
        records = []
        for chunk_start, chunk_end in split_window(start, end, self.max_window_days):
            rates = await self.fetch_window(client, chunk_start, chunk_end)
            meta = PullMeta(
                source=SOURCE,
                stream=STREAM,
                account_id=ACCOUNT,
                window_start=chunk_start,
                window_end=chunk_end,
                api_version=API_VERSION,
            )
            records.append(writer.write_pull(meta, SCHEMA, _batches(rates)))
        return records


def _media_type(headers: Mapping[str, str]) -> str | None:
    """The answer's media type without parameters, lower case; ``None`` when it names none."""
    value = next((v for k, v in headers.items() if k.lower() == "content-type"), "")
    media = value.split(";", 1)[0].strip().lower()
    return media or None


def _batches(rates: Sequence[FxRate]) -> Iterable[pa.RecordBatch]:
    return [to_batch(rates)] if rates else []
