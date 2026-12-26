# SPDX-License-Identifier: AGPL-3.0-only

"""P12.15: every connector declares how far it was verified, and every place that shows it agrees.

ADR-0033 ships the connectors BubiApps has no account for as **docs-verified**: built and tested against
the official API documentation only. Each ``connector.yaml`` declares ``verification: account`` or
``verification: docs``; the source catalog's "Verified" column, the README, the site's source pages and the
panel's source card show the same label, and a connector-report issue form collects real-account
differences without a credential. P25.06: the README's account line names the account-verified sources.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from mia import sitegen
from mia.connectors.base.spec import Category, ConnectorSpec, SpecError, Verification, parse_spec
from mia.connectors.registry import CONNECTORS

REPO = Path(__file__).resolve().parents[3]
CONNECTORS_DIR = REPO / "backend" / "mia" / "connectors"
EXAMPLE = REPO / "backend" / "tests" / "fixtures" / "connectors" / "example" / "connector.yaml"

# ADR-0033 (with its 2026-11-05 note: Apple Ads moved to a real account)
DOCS_VERIFIED = {
    "admob",
    "meta_ads",
    "tiktok_ads",
    "adapty",
    "superwall",
    "appsflyer",
    "adjust",
    "tenjin",
    "bigquery_bridge",
}


def _specs() -> list[ConnectorSpec]:
    specs = [getattr(factory(), "spec", None) for factory in CONNECTORS]
    return [s for s in specs if isinstance(s, ConnectorSpec)]


def _example() -> dict[str, Any]:
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def test_every_connector_yaml_declares_its_verification_level() -> None:
    files = sorted(CONNECTORS_DIR.glob("*/connector.yaml"))
    assert len(files) == len(_specs()), "a connector.yaml without a registered connector, or the reverse"
    for path in files:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert raw.get("verification") in {"account", "docs"}, f"{path} declares no verification level"


def test_the_docs_verified_set_is_the_adr_0033_set() -> None:
    declared = {s.id: s.verification for s in _specs()}
    assert {i for i, v in declared.items() if v is Verification.DOCS} == DOCS_VERIFIED
    assert all(v is Verification.ACCOUNT for i, v in declared.items() if i not in DOCS_VERIFIED)


def test_a_missing_or_unknown_level_is_refused() -> None:
    missing = _example()
    del missing["verification"]
    with pytest.raises(SpecError) as caught:
        parse_spec(missing, "test.yaml")
    assert any(p.startswith("connector") and "verification" in p for p in caught.value.problems)
    unknown = {**_example(), "verification": "maybe"}
    with pytest.raises(SpecError) as caught:
        parse_spec(unknown, "test.yaml")
    assert any(p.startswith("verification:") for p in caught.value.problems)


def _catalog_levels() -> dict[str, str]:
    """``connector id → Verified cell`` from the source catalog's summary table."""
    text = (REPO / "docs" / "connectors" / "README.md").read_text(encoding="utf-8")
    header = next(line for line in text.splitlines() if line.startswith("| # | Source |"))
    cells = [c.strip() for c in header.strip("|").split("|")]
    column = cells.index("Verified")
    out: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"^\| C-\d\d \| \[[^\]]+\]\(([a-z0-9-]+)\.md\)", line)
        if match:
            row = [c.strip() for c in line.strip("|").split("|")]
            out[match.group(1).replace("-", "_")] = row[column]
    return out


def test_the_catalog_column_matches_the_declarations() -> None:
    expected = {s.id: sitegen.VERIFIED[s.verification] for s in _specs()}
    assert _catalog_levels() == expected


def test_the_readme_names_exactly_the_docs_verified_sources() -> None:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    line = next((x for x in text.splitlines() if x.startswith("Docs-verified")), None)
    assert line is not None, "README has no docs-verified line"
    assert "connector-report.yml" in line, "the README line must point at the connector report form"
    listed = {name.strip().rstrip(".") for name in line.split("):", 1)[1].split(". ")[0].split(",")}
    assert listed == {s.display_name for s in _specs() if s.verification is Verification.DOCS}


def test_the_readme_names_exactly_the_account_checked_sources() -> None:
    # P25.06 (J-25): the account line names the account-verified sources; ECB exchange rates are reference
    # data, not a source, and the README counts them nowhere
    text = (REPO / "README.md").read_text(encoding="utf-8")
    line = next((x for x in text.splitlines() if x.startswith("Checked on a real account:")), None)
    assert line is not None, "README has no 'Checked on a real account:' line"
    listed = {name.strip().rstrip(".") for name in line.split(":", 1)[1].split(". ")[0].split(",")}
    assert listed == {
        s.display_name
        for s in _specs()
        if s.verification is Verification.ACCOUNT and s.category is not Category.REFERENCE
    }


def test_the_site_labels_every_source() -> None:
    pages = sitegen.source_guides()
    for spec in _specs():
        page = pages[f"sources/{spec.id.replace('_', '-')}.md"]
        assert f"**Verified:** {sitegen.VERIFIED[spec.verification]}" in page
        assert (":::note[Docs-verified]" in page) is (spec.verification is Verification.DOCS), spec.id
    index = pages["sources/index.md"]
    assert "| Source | Category | Credential | Verified |" in index
    assert index.count("| docs-verified |") == len(DOCS_VERIFIED)


def test_the_connector_report_form_asks_for_evidence_and_never_a_credential() -> None:
    form = yaml.safe_load((REPO / ".github" / "ISSUE_TEMPLATE" / "connector-report.yml").read_text("utf-8"))
    fields = {item["id"]: item for item in form["body"] if "id" in item}
    assert {"connector", "api-version", "live-check", "response-shape", "checks"} <= set(fields)
    assert "mia dev live-check" in fields["live-check"]["attributes"]["description"]
    options = fields["connector"]["attributes"]["options"]
    for spec in _specs():
        if spec.verification is Verification.DOCS:
            assert any(o.startswith(spec.display_name.split(" (")[0]) for o in options), spec.id
    intro = " ".join(i["attributes"]["value"] for i in form["body"] if i["type"] == "markdown")
    assert "Never paste a credential" in intro
    assert all(c.get("required") for c in fields["checks"]["attributes"]["options"])
