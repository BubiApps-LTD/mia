# SPDX-License-Identifier: AGPL-3.0-only

"""Maintainer live check and ``connector-health`` report (R-01; ``mia dev live-check``).

Recorded fixtures pass forever and cannot see a vendor change. The live check pulls one short window per
connector from the real API with the maintainer's own credential (environment variables, the same ones
``mia dev record`` reads) and reports per connector ``ok``, ``fail`` (error kind + redacted message) or
``not_configured`` (a required variable is unset: nothing is sent, so a connector never falls back to its
documentation sample credential on the network). Nothing is written to a lake: rows are counted, not kept.

The report joins the results with ``docs/deprecations.yaml``: days left to every announced shutdown and a
``maintenance`` list with every API version whose shutdown is ``MAINTENANCE_DAYS`` (60) days away or
closer. The maintainer routine opens one maintenance task per item (its ``key`` deduplicates). MIA does not
compute any metric here: a status is a fact about a request, days left is a calendar difference.
"""

import os
import time
from collections.abc import Callable, Mapping, Sequence, Sized
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal

import yaml

from mia.connectors.adapty.connector import SECRET_KEY_ENV as ADAPTY_KEY
from mia.connectors.adjust.connector import ENV_APPS as ADJUST_APPS
from mia.connectors.adjust.connector import ENV_TOKEN as ADJUST_TOKEN
from mia.connectors.admob.connector import ENV_CLIENT_ID as ADMOB_CLIENT_ID
from mia.connectors.admob.connector import ENV_CLIENT_SECRET as ADMOB_CLIENT_SECRET
from mia.connectors.admob.connector import ENV_PUBLISHER as ADMOB_PUBLISHER
from mia.connectors.admob.connector import ENV_REFRESH_TOKEN as ADMOB_REFRESH
from mia.connectors.app_store_connect.connector import ENV_ISSUER as ASC_ISSUER
from mia.connectors.app_store_connect.connector import ENV_KEY_FILE as ASC_KEY_FILE
from mia.connectors.app_store_connect.connector import ENV_KEY_ID as ASC_KEY_ID
from mia.connectors.app_store_connect.connector import ENV_VENDOR as ASC_VENDOR
from mia.connectors.apple_ads.connector import CREDENTIAL_FIELDS as APPLE_ADS_FIELDS
from mia.connectors.apple_ads.connector import ENV_PREFIX as APPLE_ADS_PREFIX
from mia.connectors.applovin_max.connector import ENV_REPORT_KEY as MAX_KEY
from mia.connectors.appsflyer.connector import ENV_APPS as APPSFLYER_APPS
from mia.connectors.appsflyer.connector import ENV_TOKEN as APPSFLYER_TOKEN
from mia.connectors.base.errors import ConnectorError
from mia.connectors.base.http import DEFAULT_RATE_LIMIT, HttpxTransport, Transport, make_client
from mia.connectors.base.readonly import ReadOnlyTransport, skipped_streams
from mia.connectors.base.recorder import FixtureRedactor, RecordableConnector
from mia.connectors.bigquery_bridge.connector import ENV_DATASET as BQ_DATASET
from mia.connectors.bigquery_bridge.connector import ENV_KEY_FILE as BQ_KEY_FILE
from mia.connectors.ga4.connector import ENV_KEY_FILE as GA4_KEY_FILE
from mia.connectors.ga4.connector import ENV_PROPERTY as GA4_PROPERTY
from mia.connectors.google_ads.connector import ENV_CLIENT_ID as GADS_CLIENT_ID
from mia.connectors.google_ads.connector import ENV_CLIENT_SECRET as GADS_CLIENT_SECRET
from mia.connectors.google_ads.connector import ENV_CUSTOMER as GADS_CUSTOMER
from mia.connectors.google_ads.connector import ENV_REFRESH_TOKEN as GADS_REFRESH
from mia.connectors.google_ads.connector import ENV_SERVICE_ACCOUNT as GADS_SERVICE_ACCOUNT
from mia.connectors.google_play.connector import ENV_BUCKET as PLAY_BUCKET
from mia.connectors.google_play.connector import ENV_KEY_FILE as PLAY_KEY_FILE
from mia.connectors.google_play.connector import ENV_PACKAGE as PLAY_PACKAGE
from mia.connectors.meta_ads.connector import ENV_ACCOUNT as META_ACCOUNT
from mia.connectors.meta_ads.connector import ENV_TOKEN as META_TOKEN
from mia.connectors.registry import ConnectorFactory
from mia.connectors.revenuecat.connector import SECRET_KEY_ENV as REVENUECAT_KEY
from mia.connectors.superwall.connector import ENV_APPS as SUPERWALL_APPS
from mia.connectors.superwall.connector import ENV_KEY as SUPERWALL_KEY
from mia.connectors.superwall.connector import ENV_ORG as SUPERWALL_ORG
from mia.connectors.tenjin.connector import ENV_APPS as TENJIN_APPS
from mia.connectors.tenjin.connector import ENV_TOKEN as TENJIN_TOKEN
from mia.connectors.tiktok_ads.connector import ENV_ADVERTISER as TIKTOK_ADVERTISER
from mia.connectors.tiktok_ads.connector import ENV_TOKEN as TIKTOK_TOKEN

FORMAT: Final = "mia-connector-health"
VERSION: Final = 1
MAINTENANCE_DAYS: Final = 60
"""A shutdown this many days away or closer opens a maintenance task (R-01, `deprecations:check` WARN)."""
REVIEW_DAYS: Final = 90
"""An entry whose vendor notice was last read more than this many days ago is due for a fresh look."""
WINDOW_DAYS: Final = 3
LAG_DAYS: Final = 2
"""The default window: ``WINDOW_DAYS`` days ending ``LAG_DAYS`` days ago (most sources publish by then)."""
MESSAGE_MAX: Final = 300

Status = Literal["ok", "fail", "not_configured"]

LIVE_ENV: Final[Mapping[str, tuple[str, ...]]] = {
    "ecb_fx": (),  # public reference data, no credential
    "revenuecat": (REVENUECAT_KEY,),
    "app_store_connect": (ASC_ISSUER, ASC_KEY_ID, ASC_KEY_FILE, ASC_VENDOR),
    "google_play": (PLAY_KEY_FILE, PLAY_BUCKET, PLAY_PACKAGE),
    "google_ads": (GADS_CLIENT_ID, GADS_CLIENT_SECRET, GADS_REFRESH, GADS_CUSTOMER),
    "meta_ads": (META_TOKEN, META_ACCOUNT),
    "apple_ads": tuple(f"{APPLE_ADS_PREFIX}{f.upper()}" for f in APPLE_ADS_FIELDS),
    "ga4": (GA4_KEY_FILE, GA4_PROPERTY),
    "bigquery_bridge": (BQ_KEY_FILE, BQ_DATASET),
    "admob": (ADMOB_CLIENT_ID, ADMOB_CLIENT_SECRET, ADMOB_REFRESH, ADMOB_PUBLISHER),
    "applovin_max": (MAX_KEY,),
    "adapty": (ADAPTY_KEY,),
    "superwall": (SUPERWALL_KEY, SUPERWALL_ORG, SUPERWALL_APPS),
    "tiktok_ads": (TIKTOK_TOKEN, TIKTOK_ADVERTISER),
    "appsflyer": (APPSFLYER_TOKEN, APPSFLYER_APPS),
    "adjust": (ADJUST_TOKEN, ADJUST_APPS),
    "tenjin": (TENJIN_TOKEN, TENJIN_APPS),
}
"""Connector id → environment variables that must all be set before a live check sends anything.

Without them a connector would fall back to its documentation sample credential; the live check refuses
instead (``not_configured``). A connector missing from this table is never live-checked."""


@dataclass(frozen=True)
class LiveResult:
    """One connector's live check: what was asked, what came back. Never a credential."""

    connector: str
    status: Status
    api_versions: tuple[str, ...]
    start: str
    end: str
    rows: int | None = None
    seconds: float | None = None
    error_kind: str | None = None
    error: str | None = None
    missing_env: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    """``<stream>: <reason>`` of every stream the read-only guard skips because reading it needs a write."""


def default_window(today: date) -> tuple[date, date]:
    end = today - timedelta(days=LAG_DAYS)
    return end - timedelta(days=WINDOW_DAYS - 1), end


def api_versions(connector: object) -> tuple[str, ...]:
    """The T-08 constants the connector's spec and class carry (deduplicated, sorted)."""
    found = set()
    spec = getattr(connector, "spec", None)
    for value in (getattr(spec, "api_version", None), getattr(connector, "API_VERSION", None)):
        if isinstance(value, str) and value:
            found.add(value)
    return tuple(sorted(found))


def missing_env(connector_id: str, env: Mapping[str, str]) -> tuple[str, ...] | None:
    """The unset required variables; ``None`` when the connector has no live-check entry."""
    required = LIVE_ENV.get(connector_id)
    if required is None:
        return None
    if connector_id == "google_ads" and env.get(GADS_SERVICE_ACCOUNT, "").strip():
        required = (GADS_SERVICE_ACCOUNT, GADS_CUSTOMER)
    return tuple(name for name in required if not env.get(name, "").strip())


def _redactor(env: Mapping[str, str]) -> FixtureRedactor:
    # Every MIA variable value (tokens, ids, key file paths) is scrubbed, plus e-mails, bearer tokens, JWTs.
    return FixtureRedactor(secret_values=[v for k, v in env.items() if k.startswith("MIA_") and v.strip()])


def _failure(exc: BaseException, env: Mapping[str, str]) -> tuple[str, str]:
    """``(error kind, redacted message)`` of a failed check."""
    kind = type(exc).__name__ if isinstance(exc, ConnectorError) else f"unexpected {type(exc).__name__}"
    return kind, _redactor(env).text(str(exc))[:MESSAGE_MAX]


def factory_id(factory: ConnectorFactory) -> str | None:
    """The connector id a factory declares as a class attribute, without building the connector."""
    value = getattr(factory, "id", None)
    return value if isinstance(value, str) and value else None


def choose(ids: Sequence[str], factories: Sequence[ConnectorFactory]) -> list[ConnectorFactory]:
    """The factories of ``ids`` (all when empty), chosen by id without building any connector: a connector
    whose environment is invalid fails its own check, not the selection. ``KeyError`` on an unknown id."""
    if not ids:
        return list(factories)
    by_id = {factory_id(f): f for f in factories}
    unknown = [cid for cid in ids if cid not in by_id]
    if unknown:
        known = ", ".join(sorted(cid for cid in by_id if cid is not None)) or "none yet"
        raise KeyError(f"unknown connector {unknown[0]!r} (known: {known})")
    return [by_id[cid] for cid in ids]


async def live_check_factory(
    factory: ConnectorFactory,
    start: date,
    end: date,
    *,
    env: Mapping[str, str] | None = None,
    transport: Transport | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> LiveResult:
    """Build the connector, then :func:`live_check` it. An unset variable is ``not_configured`` before the
    connector is built; a connector whose constructor rejects its environment (a malformed GA4 property or
    BigQuery dataset) is a ``fail`` of that connector alone."""
    env = os.environ if env is None else env
    cid = factory_id(factory)
    versions = api_versions(factory)
    if cid is not None:
        missing = missing_env(cid, env)
        if missing is None:
            return LiveResult(
                cid,
                "not_configured",
                versions,
                str(start),
                str(end),
                error="no live-check entry for this connector",
            )
        if missing:
            return LiveResult(cid, "not_configured", versions, str(start), str(end), missing_env=missing)
    try:
        connector = factory()
    except Exception as exc:  # a constructor that rejects its environment is a finding too
        kind, message = _failure(exc, env)
        name = cid or str(getattr(factory, "__name__", None) or repr(factory))
        return LiveResult(name, "fail", versions, str(start), str(end), error_kind=kind, error=message)
    return await live_check(connector, start, end, env=env, transport=transport, clock=clock)


async def live_check(
    connector: RecordableConnector,
    start: date,
    end: date,
    *,
    env: Mapping[str, str] | None = None,
    transport: Transport | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> LiveResult:
    """Pull ``[start, end]`` once from the source; nothing is stored. Errors become a ``fail`` result.

    A connector whose ``pull`` has no window (a full snapshot such as the RevenueCat scan) offers a bounded
    ``live_probe(client, start, end)`` instead; the live check calls it in place of ``pull``.

    Every request passes the read-only guard (P4.19): a call that is not a read is refused before it is
    sent (``fail``, ``WriteRefused``), and the streams that need a write are listed in ``skipped``."""
    env = os.environ if env is None else env
    versions = api_versions(connector)

    skipped = tuple(f"{s.stream}: {s.reason}" for s in skipped_streams(connector.id))

    def result(status: Status, **extra: Any) -> LiveResult:
        return LiveResult(connector.id, status, versions, str(start), str(end), skipped=skipped, **extra)

    missing = missing_env(connector.id, env)
    if missing is None:
        return result("not_configured", error="no live-check entry for this connector")
    if missing:
        return result("not_configured", missing_env=missing)
    network = transport is None
    inner: Transport = HttpxTransport() if transport is None else transport
    rate_limit = getattr(connector, "rate_limit", None) or (DEFAULT_RATE_LIMIT if network else None)
    # owner accounts are read-only (P4.19): every request passes the guard before it can leave the process
    guarded = ReadOnlyTransport(inner, connector.id)
    client = make_client(connector.egress_domains, guarded, rate_limit=rate_limit)
    began = clock()
    try:
        probe = getattr(connector, "live_probe", None)
        rows = await (probe(client, start, end) if callable(probe) else connector.pull(client, start, end))
    except Exception as exc:  # every failure is a finding of the live check
        kind, message = _failure(exc, env)
        return result("fail", seconds=round(clock() - began, 3), error_kind=kind, error=message)
    finally:
        if isinstance(inner, HttpxTransport):
            await inner.aclose()
    count = len(rows) if isinstance(rows, Sized) else None
    return result("ok", rows=count, seconds=round(clock() - began, 3))


# --- deprecations ----------------------------------------------------------------------------------------


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def load_deprecations(path: Path) -> list[dict[str, Any]]:
    """The ``apis:`` entries of ``docs/deprecations.yaml`` (``deprecations:check`` validates the file)."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    entries = data.get("apis") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ValueError(f"{path}: top level must be a mapping with an `apis:` list")
    return [e for e in entries if isinstance(e, dict)]


def deprecation_rows(entries: Sequence[Mapping[str, Any]], today: date) -> list[dict[str, Any]]:
    """Every entry with ``days_left``, a state (``none`` = no date, ``ok``, ``maintenance_due``,
    ``shut_down``) and ``review_due`` (the vendor notice was last read more than ``REVIEW_DAYS`` days ago)."""
    rows = []
    for e in entries:
        checked = _as_date(e.get("checked"))
        shutdown = _as_date(e.get("shutdown"))
        days_left = (shutdown - today).days if shutdown is not None else None
        if days_left is None:
            state = "none"
        elif days_left <= 0:
            state = "shut_down"
        elif days_left <= MAINTENANCE_DAYS:
            state = "maintenance_due"
        else:
            state = "ok"
        rows.append(
            {
                "connector": str(e.get("connector", "")),
                "api": str(e.get("api", "")),
                "version": str(e.get("version", "")),
                "owner": str(e.get("owner", "")),
                "checked": str(checked or ""),
                "review_due": checked is None or (today - checked).days > REVIEW_DAYS,
                "shutdown": str(shutdown) if shutdown is not None else None,
                "days_left": days_left,
                "state": state,
                "source": str(e.get("source", "")),
            }
        )
    return rows


def maintenance_items(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One maintenance task per API version within ``MAINTENANCE_DAYS`` of (or past) its shutdown."""
    items = []
    for r in rows:
        if r["state"] not in ("maintenance_due", "shut_down"):
            continue
        items.append(
            {
                "key": f"mia-maintenance:{r['connector']}:{r['version']}:{r['shutdown']}",
                "title": f"Migrate {r['connector']} off {r['api']} {r['version']} before {r['shutdown']}",
                "connector": r["connector"],
                "api": r["api"],
                "version": r["version"],
                "shutdown": r["shutdown"],
                "days_left": r["days_left"],
                "source": r["source"],
            }
        )
    return items


# --- report ----------------------------------------------------------------------------------------------


def health_report(
    results: Sequence[LiveResult],
    deprecations: Sequence[Mapping[str, Any]] | None,
    today: date,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    """The ``connector-health`` document: live results, deprecation dates and maintenance items."""
    rows = deprecation_rows(deprecations, today) if deprecations is not None else []
    counts = {s: sum(1 for r in results if r.status == s) for s in ("ok", "fail", "not_configured")}
    return {
        "format": FORMAT,
        "version": VERSION,
        "generated_at": (generated_at or datetime.now(UTC)).isoformat(timespec="seconds"),
        "today": str(today),
        "summary": {
            **counts,
            "maintenance": sum(1 for r in rows if r["state"] in ("maintenance_due", "shut_down")),
            "review_due": sum(1 for r in rows if r["review_due"]),
        },
        "connectors": [
            {
                **asdict(r),
                "api_versions": list(r.api_versions),
                "missing_env": list(r.missing_env),
                "skipped": list(r.skipped),
            }
            for r in results
        ],
        "deprecations": rows,
        "deprecations_loaded": deprecations is not None,
        "maintenance": maintenance_items(rows),
    }


def healthy(report: Mapping[str, Any]) -> bool:
    """No connector failed and no API version in use is past its shutdown."""
    return report["summary"]["fail"] == 0 and not any(
        r["state"] == "shut_down" for r in report["deprecations"]
    )


def _cell(value: object) -> str:
    return "—" if value in (None, "") else str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(report: Mapping[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"# Connector health — {report['today']}",
        "",
        f"Generated {report['generated_at']} by `mia dev live-check` (R-01). "
        f"ok {s['ok']} · fail {s['fail']} · not configured {s['not_configured']} · "
        f"maintenance {s['maintenance']} · review due {s['review_due']}",
        "",
        "## Live check",
        "",
        "| Connector | Status | API versions | Window | Rows | Seconds | Error |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in report["connectors"]:
        if c["status"] == "fail":
            error = f"{c['error_kind']}: {c['error']}"
        elif c["missing_env"]:
            error = "unset: " + ", ".join(c["missing_env"])
        else:
            error = c["error"]
        lines.append(
            f"| {_cell(c['connector'])} | {c['status']} | {_cell(', '.join(c['api_versions']))} | "
            f"{c['start']} … {c['end']} | {_cell(c['rows'])} | {_cell(c['seconds'])} | {_cell(error)} |"
        )
    skipped = [(c["connector"], s) for c in report["connectors"] for s in c.get("skipped") or []]
    if skipped:
        lines += ["", "## Skipped streams (read-only guard)", ""]
        lines += [f"- {_cell(cid)} — {_cell(s)}" for cid, s in skipped]
    lines += ["", "## Deprecations (`docs/deprecations.yaml`)", ""]
    if not report["deprecations_loaded"]:
        lines.append("The deprecations file was not read.")
    else:
        lines += [
            "| Connector | API | Version | Shutdown | Days left | State | Checked | Review due |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for d in report["deprecations"]:
            cells = [d["connector"], d["api"], d["version"], d["shutdown"], d["days_left"], d["state"]]
            cells += [d["checked"], "yes" if d["review_due"] else "no"]
            lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    lines += ["", "## Maintenance tasks", ""]
    if not report["maintenance"]:
        lines.append(f"None: no announced shutdown within {MAINTENANCE_DAYS} days.")
    for m in report["maintenance"]:
        lines.append(f"- {m['title']} ({m['days_left']} days; {m['source']}) `{m['key']}`")
    return "\n".join(lines) + "\n"
