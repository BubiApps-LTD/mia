# SPDX-License-Identifier: AGPL-3.0-only

"""A fake ECB Data Portal for tests: the SDMX 2.1 REST data API answering in ``text/csv``.

It is a transport for the base client (``make_client(..., transport=FakeEcbApi(...))``), never a server, and
reaches no network. It answers the ``ECB,EXR,1.0/D..EUR.SP00.A`` data query the connector makes the way the
real API does (https://data.ecb.europa.eu/help/api/data, checked live on 2026-11-03, P12.11): the
``dataonly`` ID-coded CSV columns, one row per currency and business day of ``startPeriod..endPeriod``,
HTTP 200 with an empty body for a window without an observation, HTTP 404 "No results found." for another
dataflow version.

- ``observations`` fixes the published rates (``DOCS_SAMPLE``: the committed fixture, ``fixture_origin:
  docs``); without it every day carries ``CONTRACT_CURRENCIES`` (``connector:contract`` expects two rows a
  day).
- ``status`` forces an HTTP error; ``redirect_host`` answers with a redirect to that host (the contract's
  egress probe).
"""

import csv
import io
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Final
from urllib.parse import parse_qs, urlsplit

from mia.connectors.base.http import Request, Response

COLUMNS: Final = (
    "KEY",
    "FREQ",
    "CURRENCY",
    "CURRENCY_DENOM",
    "EXR_TYPE",
    "EXR_SUFFIX",
    "TIME_PERIOD",
    "OBS_VALUE",
)
CONTENT_TYPE: Final = "text/csv"
DATAFLOW_VERSION: Final = "1.0"
"""The ``EXR`` dataflow version the portal serves (checked live on 2026-11-03)."""
CONTRACT_CURRENCIES: Final = ("JPY", "USD")

DOCS_SAMPLE: Final[Mapping[date, Mapping[str, str]]] = {
    # 2026-01-01 is a TARGET holiday and 01-03/01-04 a weekend: no observation on those days.
    date(2026, 1, 2): {"GBP": "0.8713", "JPY": "183.42", "TRY": "50.2981", "USD": "1.1745", "ISK": "NaN"},
    date(2026, 1, 5): {"GBP": "0.8698", "JPY": "183.85", "TRY": "50.3517", "USD": "1.1712"},
    date(2026, 1, 6): {"GBP": "0.8702", "JPY": "184.11", "TRY": "50.4092", "USD": "1.1730"},
    date(2026, 1, 7): {"GBP": "0.8687", "JPY": "183.67", "TRY": "50.3874", "USD": "1.1698"},
    date(2026, 1, 8): {"GBP": "0.8691", "JPY": "183.2", "TRY": "50.4421", "USD": "1.1703"},
    date(2026, 1, 9): {"GBP": "0.8679", "JPY": "182.94", "TRY": "50.5068", "USD": "1.1687"},
}
"""Rates in the shape of the API documentation's example (``fixture_origin: docs``; P4.14 re-records)."""


def _contract_rates(day: date) -> dict[str, str]:
    n = day.toordinal() % 97
    return {"JPY": f"{150 + n}.25", "USD": f"1.{1000 + n}"}


@dataclass
class FakeEcbApi:
    host: str = "data-api.ecb.europa.eu"
    status: int = 200
    redirect_host: str | None = None
    observations: Mapping[date, Mapping[str, str]] | None = None
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        """The ``(startPeriod, endPeriod)`` a request asked for."""
        q = parse_qs(urlsplit(url).query)
        if "startPeriod" not in q or "endPeriod" not in q:
            return None
        return q["startPeriod"][0], q["endPeriod"][0]

    async def __call__(self, request: Request) -> Response:
        url = request.url
        self.seen.append(url)
        self.headers_seen.append(dict(request.headers))
        if self.status != 200:
            return Response(self.status, b"fake error", {"Content-Type": "text/plain"})
        parts = urlsplit(url)
        if self.redirect_host is not None:
            target = f"https://{self.redirect_host}{parts.path}?{parts.query}"
            return Response(302, b"", {"Location": target})
        window = self.window_of(url)
        if window is None or not parts.path.startswith("/service/data/ECB,EXR,"):
            return Response(400, b"Bad request", {"Content-Type": "text/plain"})
        if parts.path != f"/service/data/ECB,EXR,{DATAFLOW_VERSION}/D..EUR.SP00.A":
            return Response(404, b"No results found.", {"Content-Type": "application/problem+json"})
        start, end = date.fromisoformat(window[0]), date.fromisoformat(window[1])
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\r\n")
        writer.writerow(COLUMNS)
        rows = 0
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            if self.observations is None:
                published: Mapping[str, str] = _contract_rates(day)
            else:
                published = self.observations.get(day, {})
            for currency in sorted(published):
                key = f"EXR.D.{currency}.EUR.SP00.A"
                writer.writerow(
                    (key, "D", currency, "EUR", "SP00", "A", day.isoformat(), published[currency])
                )
                rows += 1
        if rows == 0:
            return Response(200, b"", {"Content-Type": CONTENT_TYPE})
        return Response(200, out.getvalue().encode("utf-8"), {"Content-Type": CONTENT_TYPE})
