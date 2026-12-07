# SPDX-License-Identifier: AGPL-3.0-only

"""P12.02 (R-01): ``mia dev live-check`` and the ``connector-health`` report."""

import json
from datetime import date
from pathlib import Path

import pytest

from mia.cli import main
from mia.connectors.base.http import HttpClient, Request, Response
from mia.connectors.livecheck import (
    LIVE_ENV,
    MAINTENANCE_DAYS,
    default_window,
    deprecation_rows,
    health_report,
    healthy,
    live_check,
    load_deprecations,
    maintenance_items,
    missing_env,
    render_markdown,
)
from mia.connectors.registry import CONNECTORS

TOKEN = "live-canary-token-8d3f1a"  # noqa: S105 - a fake canary
REPO = Path(__file__).resolve().parents[3]


class OkSource:
    def __init__(self) -> None:
        self.seen: list[Request] = []

    async def __call__(self, request: Request) -> Response:
        self.seen.append(request)
        body = {"data": [{"day": "2026-10-27"}, {"day": "2026-10-28"}]}
        return Response(200, json.dumps(body).encode(), {"Content-Type": "application/json"})


class LiveFake:
    id = "live_fake"
    API_VERSION = "v9"
    egress_domains = frozenset({"api.live.example"})

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        body = await client.get("https://api.live.example/v9/report", params={"start": str(start)})
        data = body["data"]
        assert isinstance(data, list)
        return [(r["day"], "row") for r in data]


class BrokenFake(LiveFake):
    id = "broken_fake"

    async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
        raise ValueError(f"field `spend` vanished; sent with token {TOKEN} for ops@bubiapps.example")


@pytest.fixture(autouse=True)
def _live_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(LIVE_ENV, "live_fake", ("MIA_LIVE_FAKE_TOKEN",))
    monkeypatch.setitem(LIVE_ENV, "broken_fake", ("MIA_LIVE_FAKE_TOKEN",))


def test_every_registered_connector_has_live_check_variables() -> None:
    ids = {factory().id for factory in CONNECTORS}
    assert ids <= set(LIVE_ENV), sorted(ids - set(LIVE_ENV))
    for cid, names in LIVE_ENV.items():
        assert all(n.startswith("MIA_") for n in names), cid


def test_default_window_ends_two_days_ago() -> None:
    assert default_window(date(2026, 10, 31)) == (date(2026, 10, 27), date(2026, 10, 29))


async def test_unconfigured_connector_sends_nothing() -> None:
    source = OkSource()
    result = await live_check(LiveFake(), date(2026, 10, 27), date(2026, 10, 29), env={}, transport=source)
    assert result.status == "not_configured"
    assert result.missing_env == ("MIA_LIVE_FAKE_TOKEN",)
    assert source.seen == []


async def test_configured_connector_reports_rows_and_version() -> None:
    env = {"MIA_LIVE_FAKE_TOKEN": TOKEN}
    result = await live_check(
        LiveFake(), date(2026, 10, 27), date(2026, 10, 29), env=env, transport=OkSource()
    )
    assert (result.status, result.rows, result.api_versions) == ("ok", 2, ("v9",))
    assert result.error is None


async def test_failure_is_reported_with_kind_and_without_secrets() -> None:
    env = {"MIA_LIVE_FAKE_TOKEN": TOKEN}
    result = await live_check(
        BrokenFake(), date(2026, 10, 27), date(2026, 10, 29), env=env, transport=OkSource()
    )
    assert result.status == "fail"
    assert result.error_kind == "unexpected ValueError"
    assert result.error is not None
    assert "spend" in result.error
    assert TOKEN not in result.error
    assert "ops@bubiapps.example" not in result.error


async def test_egress_outside_the_allowlist_is_a_failure() -> None:
    class Escaping(LiveFake):
        id = "live_fake"

        async def pull(self, client: HttpClient, start: date, end: date) -> list[tuple[str, str]]:
            await client.get("https://elsewhere.example/v9/report")
            return []

    result = await live_check(
        Escaping(),
        date(2026, 10, 27),
        date(2026, 10, 29),
        env={"MIA_LIVE_FAKE_TOKEN": TOKEN},
        transport=OkSource(),
    )
    assert (result.status, result.error_kind) == ("fail", "EgressRefused")


def _entry(version: str, shutdown: str | None) -> dict[str, object]:
    return {
        "connector": "meta_ads",
        "api": "Marketing API",
        "version": version,
        "owner": "maintainer",
        "checked": "2026-10-30",
        "shutdown": shutdown,
        "source": "https://vendor.example/changelog",
    }


def test_deprecation_states_and_the_sixty_day_maintenance_trigger() -> None:
    today = date(2026, 10, 31)
    entries = [
        _entry("v1", None),
        _entry("v2", "2026-12-31"),  # 61 days: not yet
        _entry("v3", "2026-12-30"),  # 60 days: maintenance opens
        _entry("v4", "2026-10-31"),  # today: shut down
    ]
    rows = deprecation_rows(entries, today)
    assert [(r["version"], r["days_left"], r["state"]) for r in rows] == [
        ("v1", None, "none"),
        ("v2", MAINTENANCE_DAYS + 1, "ok"),
        ("v3", MAINTENANCE_DAYS, "maintenance_due"),
        ("v4", 0, "shut_down"),
    ]
    assert not any(r["review_due"] for r in rows)
    stale = deprecation_rows([{**_entry("v1", None), "checked": "2026-08-01"}], today)
    assert stale[0]["review_due"]  # 91 days since the vendor notice was read
    items = maintenance_items(rows)
    assert [i["key"] for i in items] == [
        "mia-maintenance:meta_ads:v3:2026-12-30",
        "mia-maintenance:meta_ads:v4:2026-10-31",
    ]
    assert items[0]["title"] == "Migrate meta_ads off Marketing API v3 before 2026-12-30"


async def test_report_is_unhealthy_on_a_failure_or_a_past_shutdown() -> None:
    env = {"MIA_LIVE_FAKE_TOKEN": TOKEN}
    ok = await live_check(LiveFake(), date(2026, 10, 27), date(2026, 10, 29), env=env, transport=OkSource())
    bad = await live_check(
        BrokenFake(), date(2026, 10, 27), date(2026, 10, 29), env=env, transport=OkSource()
    )
    today = date(2026, 10, 31)
    assert healthy(health_report([ok], [_entry("v2", "2026-12-31")], today))
    assert not healthy(health_report([ok, bad], [], today))
    assert not healthy(health_report([ok], [_entry("v4", "2026-10-31")], today))
    report = health_report([ok, bad], [_entry("v3", "2026-12-30")], today)
    assert report["format"] == "mia-connector-health"
    assert report["summary"] == {"ok": 1, "fail": 1, "not_configured": 0, "maintenance": 1, "review_due": 0}
    text = render_markdown(report)
    assert "| live_fake | ok | v9 |" in text
    assert "mia-maintenance:meta_ads:v3:2026-12-30" in text
    assert TOKEN not in text


def test_repo_deprecations_file_loads() -> None:
    entries = load_deprecations(REPO / "docs" / "deprecations.yaml")
    assert entries
    assert all({"connector", "version", "shutdown"} <= set(e) for e in entries)


def test_cli_writes_the_connector_health_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MIA_LIVE_FAKE_TOKEN", TOKEN)
    deps = tmp_path / "deprecations.yaml"
    deps.write_text(
        "apis:\n  - {connector: live_fake, api: Fake API, version: v9, owner: maintainer,"
        " checked: 2026-10-30, shutdown: 2026-12-01, source: 'https://vendor.example/n'}\n",
        encoding="utf-8",
    )
    out_json, out_md = (
        tmp_path / "health" / "connector-health.json",
        tmp_path / "health" / "connector-health.md",
    )
    argv = ["dev", "live-check", "--today", "2026-10-31", "--deprecations", str(deps)]
    argv += ["--json", str(out_json), "--markdown", str(out_md)]
    assert main(argv, connectors=[LiveFake], transport=OkSource()) == 0
    report = json.loads(out_json.read_text(encoding="utf-8"))
    assert report["connectors"][0]["start"] == "2026-10-27"
    assert report["maintenance"][0]["key"] == "mia-maintenance:live_fake:v9:2026-12-01"
    assert "Connector health — 2026-10-31" in out_md.read_text(encoding="utf-8")
    printed = capsys.readouterr().out
    assert "ok" in printed
    assert "MAINTENANCE Migrate live_fake" in printed
    assert TOKEN not in out_json.read_text(encoding="utf-8") + printed


def test_cli_exits_one_on_a_failed_connector(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MIA_LIVE_FAKE_TOKEN", TOKEN)
    argv = ["dev", "live-check", "broken_fake", "--deprecations", "none", "--json", str(tmp_path / "h.json")]
    assert main(argv, connectors=[LiveFake, BrokenFake], transport=OkSource()) == 1
    report = json.loads((tmp_path / "h.json").read_text(encoding="utf-8"))
    assert [c["connector"] for c in report["connectors"]] == ["broken_fake"]


def test_cli_unknown_connector(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["dev", "live-check", "nope", "--deprecations", "none"], connectors=[LiveFake]) == 1
    assert "unknown connector" in capsys.readouterr().err


# --- P12 review r1 ------------------------------------------------------------------------------------------


def test_tenjin_live_check_needs_the_app_ids() -> None:
    # Without MIA_TENJIN_APP_IDS the pull raises AuthError: the check is not configured, not a failure.
    from mia.connectors.tenjin.connector import ENV_APPS, ENV_TOKEN

    assert set(LIVE_ENV["tenjin"]) == {ENV_TOKEN, ENV_APPS}
    assert missing_env("tenjin", {ENV_TOKEN: TOKEN}) == (ENV_APPS,)


def test_google_ads_live_check_accepts_service_account_or_oauth() -> None:
    from mia.connectors.google_ads.connector import ENV_CUSTOMER, ENV_SERVICE_ACCOUNT

    assert missing_env("google_ads", {ENV_SERVICE_ACCOUNT: "/srv/sa.json"}) == (ENV_CUSTOMER,)
    assert missing_env("google_ads", {ENV_SERVICE_ACCOUNT: "/srv/sa.json", ENV_CUSTOMER: "1234567890"}) == ()


async def test_revenuecat_live_check_does_not_scan_every_customer(monkeypatch: pytest.MonkeyPatch) -> None:
    # The full scan reads every customer and three lists per customer; the live check reads one page of
    # each list and the sub-lists of the first customer only, whatever the size of the customer base.
    from mia.connectors.revenuecat import RevenueCatConnector
    from mia.connectors.revenuecat.fake import FakeRevenueCatApi, contract_world

    monkeypatch.setenv("MIA_REVENUECAT_SECRET_KEY", TOKEN)
    world = contract_world()
    api = FakeRevenueCatApi(world, page_size=2)
    env = {"MIA_REVENUECAT_SECRET_KEY": TOKEN}
    result = await live_check(
        RevenueCatConnector(), date(2026, 10, 27), date(2026, 10, 29), env=env, transport=api
    )
    assert result.status == "ok", result
    assert result.rows
    customer_calls = [u for u in api.seen if "/customers/" in u]
    assert customer_calls, "the first customer's subscriptions, purchases and attributes are read"
    assert all("contract-user-0" in u for u in customer_calls), customer_calls
    assert not any("starting_after" in u for u in api.seen), "no list is followed past its first page"
    # per project: customers, apps, products, the first customer's four lists (P14.11: events) and the
    # transactions of its first App Store or Play Store subscription
    assert len(api.seen) <= 1 + 8 * len(world)


def test_cli_reports_a_connector_whose_environment_is_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A malformed GA4 property or BigQuery dataset fails construction; that connector is a failure of the
    # report, the others are still checked and the report is still written.
    from mia.connectors.bigquery_bridge import BigQueryBridgeConnector
    from mia.connectors.ga4 import Ga4Connector

    monkeypatch.setenv("MIA_LIVE_FAKE_TOKEN", TOKEN)
    monkeypatch.setenv("MIA_GA4_PROPERTY", "G-ABC123")
    monkeypatch.setenv("MIA_GA4_SERVICE_ACCOUNT_FILE", str(tmp_path / "sa.json"))
    monkeypatch.setenv("MIA_BIGQUERY_DATASET", "my_dataset")
    monkeypatch.delenv("MIA_BIGQUERY_SERVICE_ACCOUNT_FILE", raising=False)
    out = tmp_path / "h.json"
    argv = [
        "dev",
        "live-check",
        "--deprecations",
        "none",
        "--json",
        str(out),
        "--markdown",
        str(tmp_path / "h.md"),
    ]
    factories = [LiveFake, Ga4Connector, BigQueryBridgeConnector]
    assert main(argv, connectors=factories, transport=OkSource()) == 1
    report = json.loads(out.read_text(encoding="utf-8"))
    by_id = {c["connector"]: c for c in report["connectors"]}
    assert by_id["live_fake"]["status"] == "ok"
    assert (by_id["ga4"]["status"], by_id["ga4"]["error_kind"]) == ("fail", "AuthError")
    assert by_id["bigquery_bridge"]["status"] == "not_configured"
    assert by_id["bigquery_bridge"]["missing_env"] == ["MIA_BIGQUERY_SERVICE_ACCOUNT_FILE"]
    assert (tmp_path / "h.md").exists()
    # Naming one connector does not build (and trip over) the others.
    argv = ["dev", "live-check", "live_fake", "--deprecations", "none", "--json", str(out)]
    assert main(argv, connectors=factories, transport=OkSource()) == 0
