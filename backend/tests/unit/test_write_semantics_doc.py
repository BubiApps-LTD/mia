# SPDX-License-Identifier: AGPL-3.0-only

"""P11.07: the write semantics table in docs/writes/action-catalog.md covers every platform x action type
MIA ships, with the catalog's entity kinds, and names validation, staleness and read-back for each."""

import re
from pathlib import Path

from mia.actions.catalog import ENTITY_KINDS, PLATFORMS
from mia.actions.platforms import WRITE_SPECS

DOC = Path(__file__).resolve().parents[3] / "docs" / "writes" / "action-catalog.md"
HEADER = "| Platform | Action | Entities | Validation | Staleness (re-read) | Read-back (applied when) |"


def _rows() -> list[list[str]]:
    lines = DOC.read_text(encoding="utf-8").splitlines()
    start = lines.index("## Write semantics per platform and action type")
    at = lines.index(HEADER, start)
    rows = []
    for line in lines[at + 2 :]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))])
    return rows


def _ticked(cell: str) -> tuple[str, ...]:
    return tuple(re.findall(r"`([^`]+)`", cell))


def test_every_shipped_spec_has_exactly_one_row() -> None:
    rows = _rows()
    pairs = [(_ticked(r[0])[0], _ticked(r[1])[0]) for r in rows]
    assert len(pairs) == len(set(pairs)), "a platform x action row appears twice"
    expected = {(platform, action) for action, by in ENTITY_KINDS.items() for platform in by}
    assert set(pairs) == expected
    assert set(pairs) == set(WRITE_SPECS), "the doc and the shipped write specs differ"
    assert {p for p, _ in pairs} == set(PLATFORMS)


def test_entities_match_the_catalog() -> None:
    for row in _rows():
        platform, action = _ticked(row[0])[0], _ticked(row[1])[0]
        assert set(_ticked(row[2])) == set(ENTITY_KINDS[action][platform]), (platform, action)


def test_every_row_states_validation_staleness_and_read_back() -> None:
    for row in _rows():
        assert len(row) == 6, row
        validation, stale, read_back = row[3], row[4], row[5]
        assert all((validation, stale, read_back)), row
        assert "`status`" in stale, f"status is always re-read: {row[:2]}"
        assert _ticked(read_back), f"read-back names the expected fields: {row[:2]}"
