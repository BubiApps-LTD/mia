# SPDX-License-Identifier: AGPL-3.0-only

"""P11.01 pilot app proposal: the table in ``docs/product/pilot-apps.md`` meets the M06 selection rules.

Rules (TODO P11.01, blueprint M-06): 2-3 proposed apps; every proposed app uses RevenueCat and Firebase
and has ad spend; at least one ships on iOS and Android; at least one earns ad revenue; every source the
pilot needs is a connector MIA ships, so P11.03 can connect it.
"""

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


def test_proposal_stays_open_until_the_owner_confirms_m06() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert "M06" in text
    todo = (REPO / "TODO.md").read_text(encoding="utf-8")
    m06 = next(line for line in todo.splitlines() if line.startswith("| M06 |"))
    assert "pilot-apps.md" in m06
