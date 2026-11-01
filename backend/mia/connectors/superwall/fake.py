# SPDX-License-Identifier: AGPL-3.0-only

"""Fake Superwall Query API: a tiny ClickHouse proxy for the statements ``query.py`` builds.

``FakeSuperwallApi`` answers ``POST /v2/organizations/docs-org/query`` with ``Authorization: Bearer`` and a
SQL body: ``DESCRIBE TABLE``, the earliest-row probe and windowed, paged selects, each as ``FORMAT JSON``
(64-bit integers quoted as ClickHouse does). The docs sample holds the columns the Superwall guide shows
plus a few the guide does not name (kept in ``extra_columns``); every value is synthetic. The aggregate
state columns of the hourly table are served finalized, as ``finalizeAggregation`` returns them.

In ``contract`` mode it serves two ``sw.events_rep`` rows per UTC day of the asked window
(``connector:contract``), records the window of each select in ``seen`` (``#window=<first>,<last>``),
forces ``status`` and, given ``redirect_host``, redirects there. ``statements`` keeps every SQL text.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Final
from urllib.parse import urlsplit

from mia.connectors.base.http import Request, Response
from mia.connectors.superwall.connector import DOCS_APP, DOCS_KEY, DOCS_ORG
from mia.connectors.superwall.query import HOST, query_url

OTHER_APP: Final = "4022"
Column = tuple[str, str]

EVENT_COLUMNS: Final[Sequence[Column]] = (
    ("applicationId", "UInt64"), ("name", "LowCardinality(String)"), ("ts", "DateTime64(3, 'UTC')"),
    ("appUserId", "String"), ("isSandbox", "Bool"), ("props", "String"), ("sdkVersion", "String"),
)  # fmt: skip
TRANSACTION_COLUMNS: Final[Sequence[Column]] = (
    ("applicationId", "UInt64"), ("ts", "DateTime64(3, 'UTC')"), ("price", "Float64"),
    ("store", "LowCardinality(String)"), ("source", "String"), ("integration", "Nullable(String)"),
    ("isSandbox", "Bool"), ("currency", "String"),
)  # fmt: skip
HOURLY_COLUMNS: Final[Sequence[Column]] = (
    ("applicationId", "UInt64"), ("ts", "DateTime('UTC')"), ("name", "LowCardinality(String)"),
    ("events", "AggregateFunction(count)"), ("users", "AggregateFunction(uniq, String)"),
)  # fmt: skip


def _props(**values: str) -> str:
    return json.dumps(values, sort_keys=True)


def ev(
    app: str, name: str, at: str, user: str, props: Mapping[str, str] | None = None, sandbox: bool = False
) -> dict[str, Any]:
    return {"applicationId": app, "name": name, "ts": at, "appUserId": user, "isSandbox": sandbox,
            "props": _props(**(props or {})), "sdkVersion": "4.0.0"}  # fmt: skip


def docs_events() -> list[dict[str, Any]]:
    decline = ev(DOCS_APP, "paywall_decline", "2026-01-10 09:30:00.000", "u-0002",
                 {"$presented_by_event_name": "settings_opened"})  # fmt: skip
    return [
        ev(DOCS_APP, "paywall_open", "2026-01-09 10:00:00.000", "u-0001",
           {"$presented_by_event_name": "onboarding_done"}),
        ev(DOCS_APP, "paywall_close", "2026-01-09 10:01:00.000", "u-0001",
           {"$presented_by_event_name": "onboarding_done"}),
        ev(DOCS_APP, "transaction_complete", "2026-01-09 10:01:30.000", "u-0001",
           {"product_id": "weekly_pro"}),
        ev(DOCS_APP, "user_attributes", "2026-01-09 12:00:00.000", "u-0002", {"plan": "free"}),
        ev(DOCS_APP, "paywall_open", "2026-01-10 08:00:00.000", "u-0003",
           {"$presented_by_event_name": "onboarding_done"}, sandbox=True),
        decline,
        dict(decline),  # a replica copy not merged yet: the model keeps one
        ev(OTHER_APP, "paywall_open", "2026-01-10 08:30:00.000", "u-0009",
           {"$presented_by_event_name": "launch"}),
    ]  # fmt: skip


def docs_transactions() -> list[dict[str, Any]]:
    return [
        {"applicationId": DOCS_APP, "ts": "2026-01-09 10:01:30.000", "price": 9.99, "store": "APP_STORE",
         "source": "sdk", "integration": None, "isSandbox": False, "currency": "USD"},
        {"applicationId": DOCS_APP, "ts": "2026-01-10 11:00:00.000", "price": 4.99, "store": "PLAY_STORE",
         "source": "integration", "integration": "revenue_cat", "isSandbox": False, "currency": "EUR"},
    ]  # fmt: skip


def _hour(app: str, at: str, name: str, events: int, users: int) -> dict[str, Any]:
    return {"applicationId": app, "ts": at, "name": name, "events": events, "users": users}


def docs_hourly() -> list[dict[str, Any]]:
    return [
        _hour(DOCS_APP, "2026-01-09 10:00:00", "paywall_open", 1, 1),
        _hour(DOCS_APP, "2026-01-09 10:00:00", "paywall_close", 1, 1),
        _hour(DOCS_APP, "2026-01-10 08:00:00", "paywall_open", 1, 1),
        _hour(OTHER_APP, "2026-01-10 08:00:00", "paywall_open", 4, 3),
    ]


def docs_tables() -> dict[str, tuple[Sequence[Column], list[dict[str, Any]]]]:
    return {
        "sw.events_rep": (EVENT_COLUMNS, docs_events()),
        "open_revenue.attributed_events_by_ts_rep": (TRANSACTION_COLUMNS, docs_transactions()),
        "sw.events_hr_agg": (HOURLY_COLUMNS, docs_hourly()),
    }


def docs_credential(**extra: str) -> dict[str, str]:
    return {"organization_id": DOCS_ORG, "api_key": DOCS_KEY, "application_ids": DOCS_APP, **extra}


_DESCRIBE: Final = re.compile(r"DESCRIBE TABLE (\S+) FORMAT JSON")
_FROM: Final = re.compile(r" FROM (\S+?)( FINAL)? WHERE `applicationId` = '?([A-Za-z0-9_-]+)'? ")
_WINDOW: Final = re.compile(
    r"`ts` >= toDateTime\('(\d{4}-\d\d-\d\d) 00:00:00', 'UTC'\) "
    r"AND `ts` < toDateTime\('(\d{4}-\d\d-\d\d) 00:00:00', 'UTC'\)"
)
_PAGE: Final = re.compile(r"LIMIT (\d+)(?: OFFSET (\d+))? FORMAT JSON$")


def _ch_value(ch_type: str, value: Any) -> Any:
    """How ClickHouse's JSON format writes ``value``: 64-bit integers as strings."""
    if value is None:
        return None
    if re.search(r"U?Int64|AggregateFunction\(count|AggregateFunction\(uniq", ch_type):
        return str(value)
    return value


def _contract_rows(first: date, last: date) -> list[dict[str, Any]]:
    days = [first + timedelta(d) for d in range((last - first).days + 1)]
    return [ev(DOCS_APP, "paywall_open", f"{d.isoformat()} 0{i}:00:00.000", f"u-{d.isoformat()}-{i}")
            for d in days for i in range(2)]  # fmt: skip


@dataclass
class FakeSuperwallApi:
    """The Query API of the docs organization (see the module doc)."""

    key: str = DOCS_KEY
    status: int = 200
    redirect_host: str | None = None
    contract: bool = False
    forbidden: bool = False
    tables: dict[str, tuple[Sequence[Column], list[dict[str, Any]]]] = field(default_factory=docs_tables)
    seen: list[str] = field(default_factory=list)
    headers_seen: list[dict[str, str]] = field(default_factory=list)
    statements: list[str] = field(default_factory=list)

    host: str = HOST

    @staticmethod
    def window_of(url: str) -> tuple[str, str] | None:
        fragment = urlsplit(url).fragment
        if not fragment.startswith("window="):
            return None
        first, _, last = fragment.removeprefix("window=").partition(",")
        return first, last

    def _answer(self, columns: Sequence[Column], data: list[dict[str, Any]]) -> Response:
        doc = {"meta": [{"name": n, "type": t} for n, t in columns], "data": data, "rows": len(data),
               "statistics": {"elapsed": 0.001, "rows_read": len(data), "bytes_read": 0}}  # fmt: skip
        return Response(200, json.dumps(doc).encode(), {"Content-Type": "application/json; charset=UTF-8"})

    def _select(self, sql: str, columns: Sequence[Column], rows: list[dict[str, Any]]) -> Response:
        out = []
        for row in rows:
            item: dict[str, Any] = {}
            for name, ch_type in columns:
                if f"AS `utc__{name}`" in sql:
                    item[f"utc__{name}"] = str(row[name])
                elif f"AS `fin__{name}`" in sql:
                    item[f"fin__{name}"] = _ch_value(ch_type, row[name])
                elif f"`{name}`" in sql.split(" FROM ", 1)[0]:
                    item[name] = _ch_value(ch_type, row.get(name))
            out.append(item)
        return self._answer([(k, "String") for k in (out[0] if out else {})], out)

    async def __call__(self, request: Request) -> Response:
        headers = dict(request.headers)
        sql = (request.content or b"").decode()
        self.statements.append(sql)
        window = _WINDOW.search(sql)
        if window is not None:
            last = date.fromisoformat(window.group(2)) - timedelta(1)
            self.seen.append(f"{request.url}#window={window.group(1)},{last.isoformat()}")
        else:
            self.seen.append(request.url)
        self.headers_seen.append(headers)
        if self.status != 200:
            return Response(
                self.status, f"Code: {self.status}. fake error".encode(), {"Content-Type": "text/plain"}
            )
        if self.redirect_host is not None:
            return Response(
                307, b"", {"Location": f"https://{self.redirect_host}{urlsplit(request.url).path}"}
            )
        if request.method != "POST" or request.url != query_url(DOCS_ORG):
            return Response(404, b"organization not found", {"Content-Type": "text/plain"})
        if headers.get("Authorization") != f"Bearer {self.key}":
            return Response(401, b"invalid token", {"Content-Type": "text/plain"})
        if self.forbidden:
            return Response(403, b"missing data:read", {"Content-Type": "text/plain"})
        if (described := _DESCRIBE.fullmatch(sql)) is not None:
            if described.group(1) not in self.tables:
                return Response(500, b"Code: 60. UNKNOWN_TABLE", {"Content-Type": "text/plain"})
            columns = self.tables[described.group(1)][0]
            return self._answer(
                [("name", "String"), ("type", "String")], [{"name": n, "type": t} for n, t in columns]
            )
        source = _FROM.search(sql)
        if source is None or source.group(1) not in self.tables:
            return Response(500, b"Code: 62. SYNTAX_ERROR", {"Content-Type": "text/plain"})
        columns, rows = self.tables[source.group(1)]
        mine = sorted(
            (r for r in rows if str(r["applicationId"]) == source.group(3)), key=lambda r: str(r["ts"])
        )
        if "AS earliest" in sql:
            return self._answer([("earliest", "String")], [{"earliest": str(mine[0]["ts"])}] if mine else [])
        if window is None or (page := _PAGE.search(sql)) is None:
            return Response(500, b"Code: 62. SYNTAX_ERROR", {"Content-Type": "text/plain"})
        first = datetime.fromisoformat(f"{window.group(1)}T00:00:00")
        end = datetime.fromisoformat(f"{window.group(2)}T00:00:00")
        if self.contract:
            mine = _contract_rows(first.date(), end.date() - timedelta(1))
        chosen = [r for r in mine if first <= datetime.fromisoformat(str(r["ts"])) < end]
        limit, offset = int(page.group(1)), int(page.group(2) or 0)
        return self._select(sql, columns, chosen[offset : offset + limit])


def docs_api(**fields: Any) -> FakeSuperwallApi:
    return FakeSuperwallApi(**fields)


def statements_of(api: FakeSuperwallApi, kind: str) -> list[str]:
    """The statements of one kind the fake received: ``describe``, ``earliest`` or ``select``."""
    if kind == "describe":
        return [s for s in api.statements if s.startswith("DESCRIBE")]
    if kind == "earliest":
        return [s for s in api.statements if "AS earliest" in s]
    return [s for s in api.statements if s.startswith("SELECT") and "AS earliest" not in s]


def tables_of(api: FakeSuperwallApi) -> Mapping[str, Sequence[Column]]:
    return {name: cols for name, (cols, _) in api.tables.items()}
