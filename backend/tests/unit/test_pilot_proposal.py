# SPDX-License-Identifier: AGPL-3.0-only

"""P11.01 pilot app proposal: the table in ``docs/product/pilot-apps.md`` meets the M06 selection rules.

Rules (TODO P11.01, blueprint M-06): 2-3 proposed apps; every proposed app uses RevenueCat and Firebase
and has ad spend; at least one ships on iOS and Android; at least one earns ad revenue; every source the
pilot needs is a connector MIA ships, so P11.03 can connect it.
"""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DOC = REPO / "docs" / "product" / "pilot-apps.md"
CONNECTORS = REPO / "backend" / "mia" / "connectors"


def _table(heading: str) -> list[dict[str, str]]:
    lines = DOC.read_text(encoding="utf-8").splitlines()
    start = lines.index(heading)
    block: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if line.startswith("|"):
            block.append(line)
    assert len(block) > 2, f"no table under {heading!r}"
    header = [cell.strip() for cell in block[0].strip("|").split("|")]
    out = []
    for line in block[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        assert len(cells) == len(header), line
        out.append(dict(zip(header, cells, strict=True)))
    return out


def _yes(cell: str) -> bool:
    return cell.lower().startswith("yes")


def test_proposal_has_two_or_three_apps_that_meet_the_selection_rules() -> None:
    apps = _table("## Proposed pilot apps")
    assert 2 <= len(apps) <= 3
    for app in apps:
        assert _yes(app["RevenueCat"]), app["App"]
        assert _yes(app["Firebase"]), app["App"]
        assert _yes(app["Ad spend"]), app["App"]
    assert any("iOS" in app["Platforms"] and "Android" in app["Platforms"] for app in apps)
    assert any(_yes(app["Ad revenue"]) for app in apps)


def test_every_pilot_source_is_a_shipped_connector() -> None:
    shipped = {path.name for path in CONNECTORS.iterdir() if (path / "__init__.py").exists()}
    for app in _table("## Proposed pilot apps"):
        sources = [s.strip().strip("`") for s in app["MIA connectors"].split(",")]
        assert sources, app["App"]
        missing = set(sources) - shipped
        assert not missing, f"{app['App']}: {sorted(missing)}"


def _manual_row(key: str) -> str:
    """The manual table row of ``key``: open rows live in TODO.md, closed ones in the archive (P14.00)."""
    rows = [
        line
        for path in (REPO / "TODO.md", REPO / "docs" / "todo" / "archive.md")
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith(f"| {key} |")
    ]
    assert len(rows) == 1, rows
    return rows[0]


def test_proposal_stays_open_until_the_owner_confirms_m06() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert "M06" in text
    m06 = _manual_row("M06")
    assert "pilot-apps.md" in m06
    if "DONE" in m06:
        # the owner confirmed the list: the proposal names the confirmation
        assert "confirmed the list in **M06**" in text


def _runlog_rows() -> list[list[str]]:
    sources = [REPO / "RUNLOG.md", *sorted((REPO / "docs" / "run-log").glob("*.md"))]
    rows = []
    for path in sources:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("| 20"):
                rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def test_runlog_row_carries_the_commit_time_and_stays_in_order() -> None:
    rows = _runlog_rows()
    p11 = next(row for row in rows if row[2] == "P11.01")
    # A phase is recorded again when a follow-up task lands later (P10.08 re-recorded
    # FAZ P10 after P11 had started), so P11.01 is ordered against the first P10 record.
    p10 = min((row for row in rows if row[2] == "FAZ P10"), key=lambda row: row[0])
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z", p11[0]), p11[0]
    assert p11[0] >= p10[0], f"P11.01 row {p11[0]} is earlier than the first FAZ P10 row {p10[0]}"
    stamp = re.search(r"^> Last updated: (\d{4}-\d{2}-\d{2})", DOC.read_text(encoding="utf-8"), re.M)
    assert stamp, "no Last updated stamp"
    assert stamp.group(1) >= p11[0][:10], f"stamp {stamp.group(1)} predates the P11.01 row {p11[0]}"


def _sources(cell: str) -> set[str]:
    return set(re.findall(r"`([a-z0-9_]+)`", cell))


def test_apple_ads_is_in_the_pilot_for_simple_kashbok() -> None:
    """P11.24: the owner gave Apple Ads API access on 2026-11-05, so Simple Kashbok pilots ``apple_ads``,
    Q-05 is no longer stated as unsupported, Apple Ads leaves the docs-verified list (ADR-0033 note) and
    ``docs/connectors/apple-ads.md`` replaces its "Not verified yet" lists with the real-account check."""
    confirmed = {app["App"]: app for app in _table("## Confirmed pilot (2026-11-04)")}
    kashbok = confirmed["Simple Kashbok"]
    assert "apple_ads" in _sources(kashbok["Sources in the pilot"])
    assert "apple_ads" not in _sources(kashbok["Not in the pilot"])
    shipped = {path.name for path in CONNECTORS.iterdir() if (path / "__init__.py").exists()}
    for app in confirmed.values():
        missing = _sources(app["Sources in the pilot"]) - shipped
        assert not missing, f"{app['App']}: {sorted(missing)}"
    todo = (REPO / "TODO.md").read_text(encoding="utf-8")
    p1105 = next(line for line in todo.splitlines() if "**P11.05 —" in line)
    unsupported = [part for part in re.split(r"[.;] ", p1105) if "unsupported" in part]
    assert unsupported, p1105
    assert not any("Apple Ads" in part or "Q-05" in part for part in unsupported), p1105
    readme = (REPO / "docs" / "connectors" / "README.md").read_text(encoding="utf-8")
    docs_verified = next(line for line in readme.splitlines() if "**docs-verified**" in line)
    assert "Apple Ads" not in docs_verified.split("**docs-verified**", 1)[1], docs_verified
    adr_dir = REPO / "docs" / "architecture" / "adr"
    adr = (adr_dir / "0033-internal-pilot-first-and-docs-verified-connectors.md").read_text(encoding="utf-8")
    assert "## Note 2026-11-05: Apple Ads joins the pilot" in adr
    connector_doc = (REPO / "docs" / "connectors" / "apple-ads.md").read_text(encoding="utf-8")
    assert "not verified" not in connector_doc.lower(), "apple-ads.md still has a 'Not verified yet' list"
    assert "**Real-account check (SP-10, P11.19\u2013P11.24, read-only, 2026-11-05):**" in connector_doc
