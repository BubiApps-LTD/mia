# SPDX-License-Identifier: AGPL-3.0-only

"""P18.07 (ADR-0053, owner decision M41 option 1): a figure in memory carries a date and a source.

A body line with a number next to a metric word, or a currency amount, must hold ``as of YYYY-MM-DD`` and a
source (``sql:<query_id>``, ``owner said``, ``<source> UI``, ``repo:``); otherwise the ``MemoryService``
pipeline refuses the write with ``memory_figure``, quoting the line, and nothing is written. Dates, versions,
IDs and plain counts of things are not figures.
"""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine

from mia.memory.figures import CURRENCY_CODES, METRIC_WORDS, MemoryFigureError, check_figures, find_figures
from mia.memory.service import MemoryService
from mia.memory.store import NoteContent, WriteMeta
from mia.state import open_state

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
OWNER = WriteMeta(author_kind="owner", actor="panel-session-1", sources=("panel",))
AGENT = WriteMeta(author_kind="agent", actor="token-a", reason="learned", sources=("conversation",))
SUMMARY = "A one line summary of the note"


def _engine(tmp_path: Path) -> Engine:
    path = tmp_path / "state.sqlite"
    engine = open_state(path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO projects (project_id, name, aliases, created_at) VALUES ('proj-a', 'A', '[]', ?)",
            (NOW.isoformat(),),
        )
    return engine


def _topic(body: str) -> NoteContent:
    return NoteContent(kind="topic", title="Topic", summary=SUMMARY, body=body)


@pytest.mark.parametrize(
    "line",
    [
        "ROAS was 1.4 last month",
        "Spend is about $1,200 a day on Meta.",
        "budget 1,250.00 USD per day",
        "D7 retention 32% after the onboarding change",
        "12k installs from the TikTok campaign",
        "ROAS 1.4 as of 2026-11-30 with no source",
        "ROAS 1.4 (sql:q_81f2) with no date",
        "CPI of 0.80 last week",
        "Revenue: €3.2k in November",
        "1. ROAS was 1.4 last month",
        "- 2) 12k installs from TikTok",
    ],
)
def test_an_undated_or_unsourced_figure_is_refused(line: str) -> None:
    assert find_figures(f"Context line.\n{line}") == [(2, line)]
    with pytest.raises(MemoryFigureError) as caught:
        check_figures(_topic(f"Context line.\n{line}"))
    err = caught.value
    assert err.code == "memory_figure"
    assert "line 2" in str(err)
    assert line in str(err)
    assert "as of YYYY-MM-DD" in str(err)


@pytest.mark.parametrize(
    "line",
    [
        "ROAS 1.4 (as of 2026-11-30, sql:q_81f2)",
        "target CPI 0.80 USD (as of 2026-12-01, owner said)",
        "Spend 1,200 USD a day (as of 2026-12-01, Meta UI)",
        "LTV 4.10 USD (as of 2026-10-01, repo:acme/app:docs/pricing.md)",
        "version 2.4.1",
        "released 2026-11-03",
        "3 campaigns paused",
        "Store id 1234567890 and campaign 120210000000000",
        "Query q_81f2 holds the revenue split by country.",
        "Revenue truth is RevenueCat, not the store consoles.",
        "Use the 2 ad networks we connected for installs attribution notes.",
        "Campagne d\u00e9t\u00e9 \u2014 \u65e5\u672c\u8a9e\u306e\u30e1\u30e2",
        "",
    ],
)
def test_dated_and_sourced_figures_and_plain_numbers_pass(line: str) -> None:
    assert find_figures(line) == []
    check_figures(_topic(line))


@pytest.mark.parametrize(
    "line",
    [
        "1. Revenue comes from RevenueCat.",
        "2) Installs are reported by the store consoles.",
        "   10. Spend lives in the Meta connector.",
        "- 3. Retention is read from Firebase.",
        "> 1. Revenue comes from RevenueCat.",
        "1.",
    ],
)
def test_markdown_list_numbering_is_not_a_figure(line: str) -> None:
    """P18.19 (P18 review): the number of an ordered Markdown list item holds no value."""
    assert find_figures(f"Context line.\n{line}") == []
    check_figures(_topic(f"Context line.\n{line}"))


@pytest.mark.parametrize(
    "line",
    [
        "- > 1. Revenue comes from RevenueCat.",
        "* > 2) Installs are reported by the store consoles.",
        "> - > 3. Spend lives in the Meta connector.",
        "  - >> 4. Retention is read from Firebase.",
        "+ > - 5. Churn is read from RevenueCat.",
    ],
)
def test_ordered_list_numbers_inside_quoted_bullets_are_not_figures(line: str) -> None:
    """P18.25 (P18 review P18-R0-3): a bullet before the quote marker still leaves a list number."""
    assert find_figures(f"Context line.\n{line}") == [], line
    check_figures(_topic(f"Context line.\n{line}"))


@pytest.mark.parametrize(
    "line",
    [
        "- > 1. Revenue was 1200 yesterday.",
        "- > Revenue 1200 yesterday.",
        "-1. Revenue grew.",
        "- > 1.5 Revenue grew.",
    ],
)
def test_a_quoted_bullet_still_checks_the_rest_of_the_line(line: str) -> None:
    """P18.25: only the list number is dropped; a value after it, or a signed number, is still read."""
    assert find_figures(line) == [(1, line)]


@pytest.mark.parametrize(
    "line",
    [
        "ROAS 1.4 (as of 2026-02-30, sql:q_81f2)",
        "ROAS 1.4 (as of 2026-13-01, owner said)",
        "ROAS 1.4 (as of 0000-00-00, Meta UI)",
        "ROAS 1.4 (as of 2026-11-30, sql:)",
        "ROAS 1.4 (as of 2026-11-30, sql: q_81f2)",
        "ROAS 1.4 (as of 2026-11-30, sql:,)",
        "ROAS 1.4 (as of 2026-11-30, repo:)",
    ],
)
def test_an_impossible_date_or_an_empty_source_reference_is_refused(line: str) -> None:
    """P18.20 (P18 review): the date is a real calendar date and ``sql:`` names a query id."""
    assert find_figures(line) == [(1, line)]
    with pytest.raises(MemoryFigureError):
        check_figures(_topic(line))


@pytest.mark.parametrize(
    "line",
    [
        "ROAS 1.4 (as of 2024-02-29, sql:q-81f2a0)",
        "ROAS 1.4 (as of 2026-12-31, sql:q_81f2)",
    ],
)
def test_a_real_date_and_a_named_query_pass(line: str) -> None:
    assert find_figures(line) == []


@pytest.mark.parametrize(
    "line",
    [
        "ROAS was `1.4` last month",
        "Spend is about `$1,200` a day on Meta.",
        "`ROAS 1.4` last month",
        "budget `1,250.00 USD` per day",
        "`12k` installs from the TikTok campaign",
        "D7 retention `32%` after the onboarding change",
    ],
)
def test_a_figure_in_inline_code_is_refused(line: str) -> None:
    """P18.21 (P18 review): backticks do not hide a figure; the span is read as plain text."""
    assert find_figures(f"Context line.\n{line}") == [(2, line)]
    with pytest.raises(MemoryFigureError):
        check_figures(_topic(f"Context line.\n{line}"))


@pytest.mark.parametrize(
    "line",
    [
        "Revenue for app `123456789` comes from App Store Connect.",
        "Installs of app ``1450123456`` come from the Play Console.",
        "Spend on Google Ads customer `5551234567` is pulled daily.",
        "Revenue for app ` 123456789 ` comes from App Store Connect.",
    ],
)
def test_a_bare_digit_id_in_inline_code_is_not_a_figure(line: str) -> None:
    """P18 review r1: a code span holding only digits is an ID (an app or account id), not a value."""
    assert find_figures(line) == []
    check_figures(_topic(line))


@pytest.mark.parametrize(
    "line",
    [
        "Revenue was `1,200` yesterday",
        "Revenue was 1200 for app `123456789`",
        "ROAS was `1.4` for app `123456789`",
        "Spend `1200 USD` per day",
    ],
)
def test_a_formatted_value_in_code_next_to_a_code_id_is_still_a_figure(line: str) -> None:
    assert find_figures(line) == [(1, line)]


@pytest.mark.parametrize(
    "line",
    [
        "Installs yesterday: `1200`",
        "Installs yesterday: ``1200``",
        "Installs yesterday: ` 1200 `",
        "Revenue `1200` yesterday",
        "`1200` installs yesterday",
        "App `123456789` installs yesterday: `1200`",
        "Trials grew to `45` this week",
    ],
)
def test_a_bare_integer_in_code_after_a_metric_is_a_figure(line: str) -> None:
    """P18.23 (P18 review r1): a bare-digit code span is an ID only after a word naming the thing it ids."""
    assert find_figures(line) == [(1, line)]
    with pytest.raises(MemoryFigureError):
        check_figures(_topic(line))


@pytest.mark.parametrize(
    "line",
    [
        "Revenue for app id `123456789` comes from App Store Connect.",
        "Revenue for App ID: `123456789` comes from App Store Connect.",
        "Spend on account #`5551234567` is pulled daily.",
        "Installs of project `42` come from the Play Console.",
        "Installs yesterday: `1200` (as of 2026-12-21, Play Console UI)",
        "Paused `3` campaigns",
    ],
)
def test_a_code_id_after_its_noun_and_a_dated_code_figure_pass(line: str) -> None:
    assert find_figures(line) == []
    check_figures(_topic(line))


@pytest.mark.parametrize(
    "line",
    [
        "ROAS `1.4` (as of 2026-11-30, sql:q_81f2)",
        "ROAS 1.4 (as of 2026-11-30, `sql:q_81f2`)",
        "Query `q_81f2` holds the revenue split by country.",
        "Campaign `meta-us-installs-2025-10` is paused.",
        "Pinned the SDK to `v2.4.1` for revenue events.",
        "Revenue lives in `fact_revenue_daily`.",
        "Paused `3` campaigns",
        "``",
    ],
)
def test_ids_and_dated_figures_in_inline_code_pass(line: str) -> None:
    assert find_figures(line) == []
    check_figures(_topic(line))


@pytest.mark.parametrize(
    "line",
    [
        "Paid 500 AED for the campaign.",
        "Paid 2,000 SAR for the launch week.",
        "Budget of 1.5k VND per day",
        "We paid NGN 40,000 for the creator post.",
        "Paid ₦40k to the agency in November",
        "Paid ₱900 per creator",
        "Paid ₫50,000 for the test",
        "Paid ฿300 a day",
    ],
)
def test_any_iso_4217_code_or_currency_sign_makes_a_figure(line: str) -> None:
    """P18.22 (P18 review): a currency outside the most common few is still a currency amount."""
    assert find_figures(f"Context line.\n{line}") == [(2, line)]
    with pytest.raises(MemoryFigureError):
        check_figures(_topic(f"Context line.\n{line}"))


@pytest.mark.parametrize(
    "line",
    [
        "Paid 50,000₫ for the test.",
        "Paid 50.000 € for the launch week",
        "Spent 1.200,50€ on creators",
        "Paid 300฿ a day",
        "Budget 40k₦ per creator",
        "Paid 900 ₱ per post",
        "Paid $ 120 to the agency",
        "Charged 25%€ per seat",
    ],
)
def test_a_currency_sign_after_the_amount_or_spaced_from_it_makes_a_figure(line: str) -> None:
    """P18.24 (P18 review P18-R0-2): a trailing or spaced sign is still a currency amount."""
    assert find_figures(f"Context line.\n{line}") == [(2, line)]
    with pytest.raises(MemoryFigureError):
        check_figures(_topic(f"Context line.\n{line}"))


@pytest.mark.parametrize(
    "line",
    [
        "Paid 50,000₫ for the test (as of 2026-12-01, owner said).",
        "Paid 300 ฿ a day (as of 2026-12-01, Meta UI)",
        "Rewrote the € and $ labels in 3 screens",
        "Release 3.2 replaced the ₫ sign",
    ],
)
def test_sourced_trailing_sign_amounts_and_signs_without_an_amount_pass(line: str) -> None:
    assert find_figures(line) == []


@pytest.mark.parametrize(
    "line",
    [
        "Paid 500 AED for the campaign (as of 2026-12-01, owner said).",
        "We paid NGN 40,000 (as of 2026-12-01, Meta UI)",
        "Paused 3 ADS groups and 2 API keys",
        "Region 3 in the MENA rollout",
    ],
)
def test_sourced_amounts_and_non_currency_codes_pass(line: str) -> None:
    assert find_figures(line) == []


def test_the_currency_list_is_iso_4217() -> None:
    for code in ("AED", "SAR", "VND", "NGN", "EGP", "PHP", "THB", "UAH", "KZT", "USD", "EUR"):
        assert code in CURRENCY_CODES
    for word in ("API", "SDK", "MCP", "ADS", "XXX", "XTS"):
        assert word not in CURRENCY_CODES


def test_the_word_list_is_the_adr_list() -> None:
    for word in ("installs", "spend", "revenue", "roas", "cpi", "ltv", "retention", "mrr", "ecpm"):
        assert word in METRIC_WORDS


def test_every_write_path_refuses_and_changes_nothing(tmp_path: Path) -> None:
    service = MemoryService(_engine(tmp_path))
    bad = "Notes.\nROAS was 1.4 last month"
    for meta in (AGENT, OWNER):
        with pytest.raises(MemoryFigureError):
            service.create("proj-a", "meta-results", _topic(bad), meta, now=NOW)
    assert service.store.list("proj-a", include_archived=True) == []

    good = "Notes.\nROAS 1.4 (as of 2026-11-30, sql:q_81f2)"
    note = service.create("proj-a", "meta-results", _topic(good), AGENT, now=NOW)
    with pytest.raises(MemoryFigureError):
        service.update(
            "proj-a", "meta-results", _topic(bad), base_revision=note.current_revision, meta=OWNER, now=NOW
        )
    assert service.store.get("proj-a", "meta-results").body == good
    with pytest.raises(MemoryFigureError):
        service.log("proj-a", "ROAS was 1.4 on Meta", (), AGENT, now=NOW)
    service.log("proj-a", "Paused 3 campaigns on Meta", (), AGENT, now=NOW)


def test_an_old_runlog_entry_does_not_block_a_new_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P18 review r1: a runlog written before the figure check still takes new entries; only the new
    entry is checked."""
    service = MemoryService(_engine(tmp_path))
    with monkeypatch.context() as patched:  # the entry an older MIA logged before P18.07
        patched.setattr("mia.memory.service.check_figures", lambda content: None)
        service.log("proj-a", "ROAS was 1.4 last month", (), AGENT, now=NOW)

    note = service.log("proj-a", "Paused the Meta campaign", (), AGENT, now=NOW)
    assert "ROAS was 1.4 last month" in note.body
    assert "Paused the Meta campaign" in note.body
    with pytest.raises(MemoryFigureError) as refused:
        service.log("proj-a", "CPI of 0.80 last week", (), AGENT, now=NOW)
    assert "CPI of 0.80" in str(refused.value)
    assert "ROAS was 1.4" not in str(refused.value)
