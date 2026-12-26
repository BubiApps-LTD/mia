# SPDX-License-Identifier: AGPL-3.0-only

"""P19.06: project memory exported as an Obsidian vault (``mia.memory.export``).

- The vault holds ``<slug>.md`` per active note, ``archive/<slug>.md`` per archived note and runlog month,
  ``index.md`` (the generated index), ``rules.md`` and ``README.md`` (with the rules page): golden file list
  and two golden files (``backend/tests/fixtures/memory/export/``; regenerate with
  ``MIA_REGENERATE_FIXTURES=1``).
- Every ``[[wikilink]]`` outside code resolves to a file of the set (Obsidian resolves by file name).
- The frontmatter parses as flat YAML with the twelve keys, also for a title with quotes, a colon and a line
  separator.
- The zip is byte-identical across two runs, its names sorted and its timestamps fixed.
- ``memory_export`` gives the same files as structured content, paged at 12,000 B, refuses ``portfolio`` and
  another project, and answers ``memory_disabled`` while memory is off.
- ``mia memory export --project <id> --out <file.zip>`` writes the same zip.
"""

import io
import os
import sqlite3
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from sqlalchemy import Engine

from mia.cli import main
from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES
from mia.mcp.memory_tools import MemoryToolService, text_form
from mia.mcp.reader import Caller, ReadError
from mia.memory import settings as memory_settings
from mia.memory.budget import MAX_ANSWER_BYTES, size
from mia.memory.export import (
    FRONTMATTER_KEYS,
    ZIP_TIME,
    VaultFile,
    rules_page,
    vault,
    vault_file_name,
    vault_zip,
)
from mia.memory.kinds import parse_links
from mia.memory.service import MemoryService
from mia.memory.store import MemoryStore, NoteContent, WriteMeta

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "memory" / "export"
REGENERATE = os.environ.get("MIA_REGENERATE_FIXTURES") == "1"
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
TODAY = date(2026, 12, 12)
PROJECT = ADS_PROJECT_ID
OTHER = "prj-other"
OWNER = WriteMeta(author_kind="owner", actor="panel-session-1", sources=("panel",))
AGENT = WriteMeta(
    author_kind="agent", actor="token-a", client_name="Claude Desktop", reason="session", sources=("chat",)
)
TRICKY_TITLE = 'Ads: the "launch" plan\u2028and more'
GOLDEN_FILES = [
    "README.md",
    "ads.md",
    "archive/old-paywall.md",
    "campaign-naming.md",
    "index.md",
    "overview.md",
    "rules.md",
    "runlog.md",
]


def _engine(tmp_path: Path) -> Engine:
    from mia.state import open_state

    path = tmp_path / "state.sqlite"
    engine = open_state(path)
    with sqlite3.connect(path) as conn:
        for project, name in ((PROJECT, PROJECT_NAMES[0]), (OTHER, "Other")):
            conn.execute(
                "INSERT INTO projects (project_id, name, aliases, created_at) VALUES (?, ?, '[]', ?)",
                (project, name, NOW.strftime("%Y-%m-%dT%H:%M:%SZ")),
            )
    return engine


def _seed(engine: Engine) -> None:
    service = MemoryService(engine)
    service.create(
        PROJECT,
        "campaign-naming",
        NoteContent(
            kind="topic",
            title="Campaign naming",
            summary="How campaign names are built across the ad networks",
            body=(
                "# Campaign naming\n\n- `country_network_goal`, e.g. `jp_meta_install`.\n"
                "- Code: `[[not-a-link]]`.\n"
            ),
        ),
        AGENT,
        now=NOW - timedelta(days=2),
    )
    service.create(
        PROJECT,
        "ads",
        NoteContent(
            kind="ads",
            title=TRICKY_TITLE,
            summary="Which networks run and how campaigns are named: see the topic",
            body="# Ads\n\n## Networks\n\nMeta and Apple Ads; names follow [[campaign-naming]].\n",
        ),
        AGENT,
        now=NOW - timedelta(days=2),
    )
    service.create(
        PROJECT,
        "overview",
        NoteContent(
            kind="overview",
            title="Overview",
            summary="A daily puzzle app for adults who play on the commute",
            body="# Overview\n\nDaily puzzles; see [[ads]] and [[campaign-naming]]. Rules: [[rules]].\n",
        ),
        OWNER,
        now=NOW - timedelta(days=3),
    )
    old = service.create(
        PROJECT,
        "old-paywall",
        NoteContent(
            kind="topic",
            title="Old paywall",
            summary="The weekly paywall we ran before the annual one",
            body="# Old paywall\n\nWeekly only, replaced in November; see [[overview]].\n",
        ),
        OWNER,
        now=NOW - timedelta(days=2),
    )
    service.log(PROJECT, "Set up the ads hub", ["ads"], AGENT, now=NOW - timedelta(days=1))
    service.log(PROJECT, "Retiring the old paywall note", ["old-paywall"], OWNER, now=NOW)
    service.archive(PROJECT, "old-paywall", base_revision=old.current_revision, meta=OWNER, now=NOW)
    service.create(  # another project's note never reaches this project's vault (U-09)
        OTHER,
        "overview",
        NoteContent(
            kind="overview", title="Other", summary="Another project's overview note", body="Other\n"
        ),
        OWNER,
        now=NOW,
    )


def _vault(engine: Engine) -> list[VaultFile]:
    return vault(MemoryStore(engine), PROJECT, PROJECT_NAMES[0], today=TODAY)


def _frontmatter(content: str) -> dict[str, Any]:
    assert content.startswith("---\n")
    head, _body = content[4:].split("\n---\n", 1)
    loaded = yaml.safe_load(head)
    assert isinstance(loaded, dict)
    return loaded


def _golden(name: str, actual: str) -> None:
    path = FIXTURES / name.replace("/", "__")
    if REGENERATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(actual, encoding="utf-8")
    assert actual == path.read_text(encoding="utf-8"), name


def test_golden_file_list_and_two_golden_files(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    _seed(engine)
    files = _vault(engine)
    by_path = {f.path: f.content for f in files}
    assert [f.path for f in files] == GOLDEN_FILES
    _golden("ads.md", by_path["ads.md"])
    _golden("index.md", by_path["index.md"])
    assert by_path["rules.md"] == rules_page()
    assert by_path["README.md"].startswith(f"# Project memory of {PROJECT_NAMES[0]}\n")
    assert by_path["README.md"].endswith(rules_page())
    assert "Another project's" not in "".join(by_path.values())
    # the body follows the frontmatter exactly as stored
    stored = MemoryStore(engine).get(PROJECT, "campaign-naming")
    assert by_path["campaign-naming.md"].endswith("\n---\n" + stored.body)


def test_every_wikilink_resolves_inside_the_set(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    _seed(engine)
    files = _vault(engine)
    names = {f.path.rsplit("/", 1)[-1].removesuffix(".md") for f in files}
    linked = {target for f in files for target, _heading in parse_links(f.content)}
    assert {"ads", "campaign-naming", "rules", "overview", "old-paywall", "index"} <= linked
    assert "not-a-link" not in linked  # code spans are literal text
    assert linked - names == set()


def test_the_frontmatter_parses_as_flat_yaml(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    _seed(engine)
    notes = {f.path: f.content for f in _vault(engine) if f.path not in ("index.md", "rules.md", "README.md")}
    for path, content in notes.items():
        front = _frontmatter(content)
        assert list(front) == list(FRONTMATTER_KEYS), path
        assert all(v is None or isinstance(v, str | int | bool) for v in front.values()), path
    ads = _frontmatter(notes["ads.md"])
    assert ads["title"] == TRICKY_TITLE
    assert ads["kind"] == "ads"
    assert ads["status"] == "active"
    assert ads["confirmed"] is False  # an agent's write is unconfirmed
    assert ads["author"] == "agent (Claude Desktop)"
    assert ads["revision"] == 1
    old = _frontmatter(notes["archive/old-paywall.md"])
    assert (old["status"], old["confirmed"], old["author"], old["revision"]) == ("archived", True, "owner", 2)
    runlog = _frontmatter(notes["runlog.md"])
    assert runlog["kind"] == "runlog"
    assert runlog["revision"] == 2


def test_the_zip_is_byte_identical_across_two_runs(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    _seed(engine)
    first = vault_zip(_vault(engine))
    second = vault_zip(_vault(engine))
    assert first == second
    with zipfile.ZipFile(io.BytesIO(first)) as archive:
        infos = archive.infolist()
        assert [i.filename for i in infos] == GOLDEN_FILES
        assert {i.date_time for i in infos} == {ZIP_TIME}
        assert {(i.external_attr >> 16) & 0o777 for i in infos} == {0o644}
        assert archive.read("ads.md").decode("utf-8") == {f.path: f.content for f in _vault(engine)}["ads.md"]
    assert vault_file_name(PROJECT) == f"mia-memory-{PROJECT}.zip"
    assert vault_file_name("a/../b c") == "mia-memory-a-..-b-c.zip"


def test_an_empty_project_exports_index_rules_and_readme(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    files = _vault(engine)
    assert [f.path for f in files] == ["README.md", "index.md", "rules.md"]


# --- memory_export ------------------------------------------------------------------------------------------

ALL = Caller("tok-all", ("read",), None)
OTHER_ONLY = Caller("tok-other", ("read",), (OTHER,))
NO_READ = Caller("tok-sync", ("sync",), None)


def _unescape(text: str) -> str:
    out: list[str] = []
    i = 0
    simple = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\"}
    while i < len(text):
        ch = text[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        nxt = text[i + 1]
        if nxt in simple:
            out.append(simple[nxt])
            i += 2
        elif nxt == "u":
            out.append(chr(int(text[i + 2 : i + 6], 16)))
            i += 6
        else:  # \U
            out.append(chr(int(text[i + 2 : i + 10], 16)))
            i += 10
    return "".join(out)


def _large(engine: Engine) -> None:
    service = MemoryService(engine)
    for number in range(12):
        line = f"- fact {number}: a line with a backslash \\ and a tab\t, repeated for size.\n"
        service.create(
            PROJECT,
            f"topic-{number:02d}",
            NoteContent(
                kind="topic",
                title=f"Topic number {number} about subject {chr(97 + number) * 3}",
                summary=f"Notes on subject {chr(97 + number) * 6} number {number}",
                body=f"# Topic {number}\n\n" + line * 45,
            ),
            OWNER,
            now=NOW,
            distinct_from=[f"topic-{n:02d}" for n in range(number)],
        )


def test_memory_export_pages_a_large_vault(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    _seed(engine)
    _large(engine)
    tools = MemoryToolService(lambda: engine, clock=lambda: NOW)
    expected = {f.path: f.content for f in _vault(engine)}
    assert sum(size(c) for c in expected.values()) > 4 * MAX_ANSWER_BYTES
    parts: dict[str, list[tuple[int, int, str]]] = {}
    cursor: str | None = None
    pages = 0
    while True:
        page = tools.export(ALL, PROJECT, cursor)
        pages += 1
        assert size(text_form(page)) <= MAX_ANSWER_BYTES
        assert page.provenance.startswith(
            f"provenance: Obsidian vault export of the project memory of {PROJECT}"
        )
        assert page.untrusted.fields == ["files[].content"]
        assert page.file_count == len(expected)
        assert page.total_bytes == sum(size(c) for c in expected.values())
        for item in page.files:
            assert "\n" not in item.content  # escaped to one line (S-08)
            parts.setdefault(item.path, []).append((item.part, item.parts, item.content))
        cursor = page.next_cursor
        if cursor is None:
            break
    assert pages > 4
    rebuilt = {}
    for path, chunks in parts.items():
        assert [c[0] for c in chunks] == list(range(1, chunks[0][1] + 1)), path
        rebuilt[path] = _unescape("".join(c[2] for c in chunks))
    assert rebuilt == expected


def test_memory_export_refusals(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    _seed(engine)
    tools = MemoryToolService(lambda: engine, clock=lambda: NOW)
    with pytest.raises(ReadError, match="per project"):
        tools.export(ALL, "portfolio", None)
    with pytest.raises(ReadError, match="unknown project"):
        tools.export(OTHER_ONLY, PROJECT, None)
    with pytest.raises(Exception, match="read"):
        tools.export(NO_READ, PROJECT, None)
    with pytest.raises(ReadError, match="cursor"):
        tools.export(ALL, PROJECT, "x")
    memory_settings.update(engine, PROJECT, enabled=False)
    with pytest.raises(ReadError, match="memory_disabled"):
        tools.export(ALL, PROJECT, None)


# --- mia memory export --------------------------------------------------------------------------------------


def test_cli_writes_the_same_zip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    engine = _engine(tmp_path)
    _seed(engine)
    out = tmp_path / "out" / "vault.zip"
    code = main(["memory", "export", "--project", PROJECT, "--out", str(out), "--data-dir", str(tmp_path)])
    assert code == 0, capsys.readouterr().err
    assert "8 files" in capsys.readouterr().out
    with zipfile.ZipFile(out) as archive:
        assert archive.namelist() == GOLDEN_FILES
        written = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
    today = datetime.now(UTC).date()
    assert written == {
        f.path: f.content for f in vault(MemoryStore(engine), PROJECT, PROJECT_NAMES[0], today=today)
    }
    code = main(["memory", "export", "--project", "prj-nope", "--out", str(out), "--data-dir", str(tmp_path)])
    assert code == 1
    assert "unknown project" in capsys.readouterr().err
