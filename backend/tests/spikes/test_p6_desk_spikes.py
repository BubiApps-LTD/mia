# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P6.01 (desk spikes SP-14, SP-15, SP-17, ADR-0030).

A desk spike produces documentation, not code. This suite keeps its record from silently going missing:

- the spike table has an outcome row for SP-14, SP-15 and SP-17 that links an existing record;
- ADR-0030 is indexed in ``ARCHITECTURE.md`` and states one decision per spike;
- every connector the spikes inform (Superwall, Adapty, AppsFlyer, Adjust, Tenjin) carries a
  "Spike outcome" section that names its spike, cites at least one official https source and is stamped
  by P6.01 or a later task;
- the points the documentation could not settle are tied to a manual task and an account-check task, so
  no fact is marked verified without evidence.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPIKES = ROOT / "docs" / "reference" / "spikes.md"
ADR = ROOT / "docs" / "architecture" / "adr" / "0030-p6-desk-spikes-superwall-mmp-plan-access-skan.md"
CONNECTORS = {
    "superwall": "SP-14",
    "adapty": "SP-15",
    "adjust": "SP-15",
    "tenjin": "SP-15",
    "appsflyer": "SP-17",
}
SPIKE_IDS = ("SP-14", "SP-15", "SP-17")
STAMP = re.compile(r"^> Last updated: \d{4}-\d\d-\d\d — P(\d+)\.(\d\d)", re.M)


def _stamped_by_p6_01_or_later(text: str) -> bool:
    """The doc's stamp names P6.01 or any later task (a later phase may refresh the doc again)."""
    stamp = STAMP.search(text)
    return stamp is not None and (int(stamp.group(1)), int(stamp.group(2))) >= (6, 1)


@pytest.mark.parametrize(
    ("stamp", "ok"),
    [
        ("> Last updated: 2026-10-31 — P6.01 · Source: x", True),
        ("> Last updated: 2026-11-01 — P6.03 · Source: x", True),
        ("> Last updated: 2026-11-02 — P7.14 · Source: x", True),
        ("> Last updated: 2026-11-09 — P12.02 · Source: x", True),
        ("> Last updated: 2026-10-30 — P5.09 · Source: x", False),
        ("> Last updated: 2026-10-30 — P0.01 · Source: x", False),
        ("no stamp", False),
    ],
)
def test_stamp_check_accepts_p6_01_and_later(stamp: str, ok: bool) -> None:
    assert _stamped_by_p6_01_or_later(f"# Doc\n\n{stamp}\n") is ok


def _outcome_rows() -> dict[str, str]:
    text = SPIKES.read_text(encoding="utf-8")
    _, _, outcomes = text.partition("## Outcomes")
    rows: dict[str, str] = {}
    for line in outcomes.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and re.fullmatch(r"SP-\d\d", cells[0]):
            rows[cells[0]] = line
    return rows


@pytest.mark.parametrize("spike", SPIKE_IDS)
def test_spike_has_outcome_row_with_existing_record(spike: str) -> None:
    rows = _outcome_rows()
    assert spike in rows, f"{spike} has no outcome row in {SPIKES}"
    links = re.findall(r"\]\(([^)#]+)", rows[spike])
    assert links, f"{spike} outcome row links no record"
    for link in links:
        assert (SPIKES.parent / link).resolve().is_file(), f"{spike} record {link} does not exist"


def test_adr_is_indexed_and_covers_each_spike() -> None:
    assert ADR.is_file()
    text = ADR.read_text(encoding="utf-8")
    assert "Status: Accepted" in text
    decision = text.partition("## Decision")[2].partition("## Alternatives")[0]
    for spike in SPIKE_IDS:
        assert spike in decision, f"ADR-0030 decision does not cover {spike}"
    assert ADR.name in (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(("connector", "spike"), sorted(CONNECTORS.items()))
def test_connector_doc_records_spike_outcome(connector: str, spike: str) -> None:
    text = (ROOT / "docs" / "connectors" / f"{connector}.md").read_text(encoding="utf-8")
    # stamped by P6.01 or any later task that builds on the outcome (P6.02 Adapty, P7.14 paywalls, ...)
    assert _stamped_by_p6_01_or_later(text), "stamp before P6.01"
    section = text.partition("## Spike outcome")[2]
    assert section, f"{connector}.md has no 'Spike outcome' section"
    assert spike in section
    assert re.search(r"https://\S+", section), f"{connector}.md outcome cites no official source"
    assert "ADR-0030" in section or "0030-" in section


def test_open_points_go_to_a_manual_task() -> None:
    """The open points stay tied to a manual task and an account-check task.

    ADR-0033 closed that manual task as not pursued and skipped the account-check task, so the connectors
    ship docs-verified; the tie must still be on record either as an OPEN row with a blocked task, or as a
    CLOSED row that cites ADR-0033 with the task skipped (``[~]``) in the archive.
    """
    todo = (ROOT / "TODO.md").read_text(encoding="utf-8")
    archive = (ROOT / "docs" / "todo" / "archive.md").read_text(encoding="utf-8")
    row = r"^\| (M\d\d) \| [^\n]*SP-14[^\n]*SP-15[^\n]*SP-17[^\n]*\| (P6\.\d\d) \| (OPEN|CLOSED)\b([^\n]*)\|$"
    manual = re.search(row, todo, re.M)
    assert manual, "no manual task carries the SP-14/15/17 account checks"
    mid, task, status, note = manual.groups()
    if status == "OPEN":
        assert re.search(rf"^- \[ \] ⏸{mid} ⛓P6\.01 \*\*{re.escape(task)} — ", todo, re.M), (
            f"{task} is not a blocked account-check task waiting on {mid}"
        )
        return
    assert "ADR-0033" in note, f"{mid} is closed without the ADR-0033 decision"
    skipped = re.search(rf"^- \[~\] ⛓P6\.01 \*\*{re.escape(task)} — [^\n]*", archive, re.M)
    assert skipped, f"{task} is not recorded as a skipped account-check task"
    assert mid in skipped.group(0), f"{task} is skipped without naming {mid}"
    assert "ADR-0033" in skipped.group(0), f"{task} is skipped without citing ADR-0033"
