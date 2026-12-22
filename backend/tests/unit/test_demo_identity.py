# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P0.14: deterministic demo identity seed and the known-truths file format; P22.01: the
coined demo app names live in one place and the working names are gone from every living file."""

import dataclasses
import hashlib
import json
import re
import shutil
import subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mia.demo.identity import (
    AD_NETWORKS,
    ADS_PROJECT_ID,
    DEFAULT_SEED,
    PROJECT_NAMES,
    REFUND_PROJECT_ID,
    STORY_PROJECT_ID,
    DemoIdentity,
    build_identity,
    check_project_rows,
    product_prefix,
    project_slug,
    repository_name,
)
from mia.demo.memory import DEMO_MEMORY_PROJECT
from mia.demo.truths import VERSION as TRUTHS_VERSION
from mia.demo.truths import (
    CohortRevenueTruth,
    InstallsTruth,
    KnownTruths,
    KnownTruthsError,
    PayingUsersTruth,
    SpendTruth,
    dumps_known_truths,
    loads_known_truths,
)


@pytest.fixture(scope="module")
def identity() -> DemoIdentity:
    return build_identity()


def test_same_seed_gives_byte_identical_output() -> None:
    assert build_identity(DEFAULT_SEED).to_json() == build_identity(DEFAULT_SEED).to_json()


def test_default_seed_is_pinned() -> None:
    # The generator, golden files and eval pack depend on these exact IDs; a change must be deliberate.
    # Re-derived for the coined names of P22.01 (names, slugs, bundle IDs changed; numeric IDs did not).
    digest = hashlib.sha256(build_identity().to_json().encode()).hexdigest()
    assert digest == "98c42b191c03a442e6395db684ae069fac691a13343a4134cd9c088dfb0ea36e"


@settings(max_examples=20, deadline=None)
@given(st.integers(min_value=0, max_value=2**32 - 1))
def test_any_seed_is_deterministic_and_valid(seed: int) -> None:
    first = build_identity(seed)
    assert first.to_json() == build_identity(seed).to_json()
    first.validate()


def test_different_seeds_give_different_source_ids() -> None:
    a = {c.campaign_id for c in build_identity(1).campaigns}
    b = {c.campaign_id for c in build_identity(2).campaigns}
    assert a != b


def test_three_projects_each_with_ios_and_android_app(identity: DemoIdentity) -> None:
    assert len(identity.projects) == 3
    for project in identity.projects:
        platforms = sorted(a.platform for a in identity.apps if a.project_id == project.project_id)
        assert platforms == ["android", "ios"]


def test_four_ad_networks_with_accounts_and_campaigns(identity: DemoIdentity) -> None:
    assert AD_NETWORKS == ("apple_ads", "google_ads", "meta_ads", "tiktok_ads")
    for network in AD_NETWORKS:
        accounts = [a for a in identity.ad_accounts if a.source == network]
        assert accounts, network
        assert any(c.source == network for c in identity.campaigns), network
    assert len({a.currency for a in identity.ad_accounts}) >= 2
    assert len({a.timezone for a in identity.ad_accounts}) >= 2


def test_account_level_connection_spans_several_projects(identity: DemoIdentity) -> None:
    spans = {
        c.connection_id: {b.project_id for b in identity.bindings if b.connection_id == c.connection_id}
        for c in identity.connections
        if c.level == "account"
    }
    assert any(len(projects) >= 2 for projects in spans.values())


def test_campaigns_map_to_apps_only_through_source_keys(identity: DemoIdentity) -> None:
    apps_by_key = identity.apps_by_source_key()
    unassigned = [c for c in identity.campaigns if c.promoted_key is None]
    assert unassigned, "the seed keeps at least one campaign that cannot be assigned automatically"
    for campaign in identity.campaigns:
        if campaign.promoted_key is None:
            continue
        app = apps_by_key[(campaign.source, campaign.promoted_key)]
        if campaign.source == "apple_ads":
            assert app.platform == "ios"


def test_ids_are_unique(identity: DemoIdentity) -> None:
    for ids in (
        [p.project_id for p in identity.projects],
        [a.app_id for a in identity.apps],
        [(a.source, a.account_id) for a in identity.ad_accounts],
        [(c.source, c.campaign_id) for c in identity.campaigns],
        [c.connection_id for c in identity.connections],
    ):
        assert len(ids) == len(set(ids))


def test_validate_rejects_dangling_reference(identity: DemoIdentity) -> None:
    bad = dataclasses.replace(identity.campaigns[0], account_id="missing-account")
    broken = dataclasses.replace(identity, campaigns=(bad, *identity.campaigns[1:]))
    with pytest.raises(ValueError, match="unknown ad account"):
        broken.validate()


def test_json_has_no_floats(identity: DemoIdentity) -> None:
    def walk(value: object) -> None:
        assert not isinstance(value, float)
        if isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)

    walk(json.loads(identity.to_json()))


def _truths(identity: DemoIdentity) -> KnownTruths:
    campaign = next(c for c in identity.campaigns if c.promoted_key is not None)
    account = next(a for a in identity.ad_accounts if a.account_id == campaign.account_id)
    app = identity.apps[0]
    return KnownTruths(
        seed=identity.seed,
        spend=(
            SpendTruth(
                source_date=date(2026, 1, 1),
                source_tz=account.timezone,
                source=campaign.source,
                account_id=account.account_id,
                campaign_id=campaign.campaign_id,
                country="US",
                currency=account.currency,
                amount=Decimal("12.345000000"),
                installs_claimed=None,
            ),
        ),
        installs=(InstallsTruth(install_date=date(2026, 1, 1), app_id=app.app_id, country="DE", count=7),),
        cohort_revenue=(
            CohortRevenueTruth(
                cohort_date=date(2026, 1, 1),
                app_id=app.app_id,
                day_offset=7,
                country="US",
                currency="USD",
                amount=Decimal("3.990000000"),
            ),
        ),
        paying_users=(
            PayingUsersTruth(project_id=identity.projects[0].project_id, users=5, users_with_attribution=3),
        ),
        stories={
            "recipe": {
                "project_id": STORY_PROJECT_ID,
                "rates": {"ios": {"trial_start_rate": "0.100"}},
                "versions": [{"platform": "ios", "version": "4.10.0", "from_date": "2026-05-11"}],
                "products": [
                    {"plan": "annual", "store": "play_store", "store_identifier": "x_annual:annual-p1y"}
                ],
                "daily": [
                    {"install_date": "2026-05-11", "platform": "ios", "installs": 3, "trial_starts": 1}
                ],
            },
            "refunds": {"project_id": REFUND_PROJECT_ID, "offering_change_date": "2026-09-01"},
        },
    )


def test_known_truths_round_trip(identity: DemoIdentity) -> None:
    truths = _truths(identity)
    text = dumps_known_truths(truths, identity)
    assert loads_known_truths(text, identity) == truths
    doc = json.loads(text)
    assert doc["format"] == "mia-demo-known-truths"
    assert doc["computed_by_mia"] is False
    assert doc["spend"][0]["amount"] == "12.345000000"
    assert doc["spend"][0]["installs_claimed"] is None  # a privacy-suppressed claim stays null, not 0
    del doc["spend"][0]["installs_claimed"]
    with pytest.raises(KnownTruthsError, match="installs_claimed"):
        loads_known_truths(json.dumps(doc), identity)


def test_known_truths_format_doc_matches_writer(identity: DemoIdentity) -> None:
    """P11.12: the 'Known-truths format (P0.14)' bullet describes the version the writer emits."""
    testing_md = Path(__file__).resolve().parents[3] / "docs" / "connectors" / "testing.md"
    bullet = next(
        line
        for line in testing_md.read_text(encoding="utf-8").splitlines()
        if line.startswith("- **Known-truths format (P0.14):**")
    )
    doc = json.loads(dumps_known_truths(_truths(identity), identity))
    assert f'"version": {TRUTHS_VERSION}' in bullet
    for key in doc:
        assert f'"{key}"' in bullet, key
    for section in ("spend", "installs", "cohort_revenue", "paying_users"):
        for key in doc[section][0]:
            assert f"`{key}`" in bullet, f"{section}.{key}"


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("spend", 0, "amount"), 12.345, "decimal string"),
        (("spend", 0, "amount"), "1.0000000001", "9 fraction digits"),
        (("spend", 0, "campaign_id"), "nope", "unknown campaign"),
        (("installs", 0, "app_id"), "app-missing", "unknown app"),
        (("installs", 0, "count"), -1, "non-negative"),
        (("spend", 0, "country"), "usa", "alpha-2"),
        (("cohort_revenue", 0, "country"), "", "alpha-2"),
        (("cohort_revenue", 0, "currency"), "usd", "currency"),
        (("computed_by_mia",), True, "computed_by_mia"),
        (("version",), 99, "version"),
        (("version",), 3, "version: expected 4"),
        (
            ("stories", "recipe", "rates", "ios", "trial_start_rate"),
            0.1,
            r"stories\.recipe\.rates\.ios\.trial_start_rate: expected a decimal string",
        ),
        (
            ("stories", "recipe", "rates", "ios", "trial_start_rate"),
            "1.2",
            r"stories\.recipe\.rates\.ios\.trial_start_rate: .*\[0, 1\]",
        ),
        (
            ("stories", "refunds", "offering_change_date"),
            "2026-02-30",
            r"stories\.refunds\.offering_change_date: not a YYYY-MM-DD date",
        ),
        (
            ("stories", "recipe", "products", 0, "store_identifier"),
            "",
            r"stories\.recipe\.products\[0\]\.store_identifier: must not be empty",
        ),
        (
            ("stories", "recipe", "daily", 0, "installs"),
            -1,
            r"stories\.recipe\.daily\[0\]\.installs: must be non-negative",
        ),
        (("stories",), [], r"stories: expected dict"),
        (("spend", 0, "installs_claimed"), -1, "non-negative"),
        (("spend", 0, "installs_claimed"), "3", "expected int"),
        (("paying_users", 0, "project_id"), "nope", "unknown project"),
        (("paying_users", 0, "users"), -1, "non-negative"),
        (("paying_users", 0, "users_with_attribution"), 6, "more than users"),
    ],
)
def test_known_truths_rejects_invalid(
    identity: DemoIdentity, path: tuple[str | int, ...], value: object, message: str
) -> None:
    doc = json.loads(dumps_known_truths(_truths(identity), identity))
    target = doc
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(KnownTruthsError, match=message):
        loads_known_truths(json.dumps(doc), identity)


# --- P22.01: coined names -------------------------------------------------------------------------------

_REPO = Path(__file__).resolve().parents[3]
_NAMES_DOC = _REPO / "docs" / "research" / "public-readiness-2026-12" / "demo-names.md"
_RETIRED = _REPO / "backend" / "tests" / "fixtures" / "retired_demo_names.json"
# Paths that keep the working names as written, each with its reason.
_HISTORY_PATHS = (
    ("docs/run-log/", "append-only run log"),
    ("RUNLOG.md", "append-only run log"),
    ("docs/todo/", "append-only task archive and status notes"),
    ("docs/research/panel-ux-2026-11/", "dated research record"),
    ("docs/research/public-readiness-2026-12/", "dated research record"),
    ("backend/tests/fixtures/retired_demo_names.json", "the retired names are this test's input"),
)


def _chosen_rows() -> list[dict[str, str]]:
    lines = _NAMES_DOC.read_text(encoding="utf-8").splitlines()
    start = lines.index("## Chosen names")
    table = [line for line in lines[start:] if line.startswith("|")]
    header = [cell.strip() for cell in table[0].strip("|").split("|")]
    rows = []
    for line in table[2:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) != len(header):
            break
        rows.append(dict(zip(header, cells, strict=True)))
    return [row for row in rows if row.get("Verdict") == "chosen"]


def test_demo_names_are_the_cleared_names(identity: DemoIdentity) -> None:
    rows = _chosen_rows()
    assert [row["Name"] for row in rows] == list(PROJECT_NAMES)
    assert [p.name for p in identity.projects] == list(PROJECT_NAMES)
    for row in rows:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["Search date"]), row
        assert f"term={row['Name']}&entity=software" in row["App Store query"], row
        for country in ("US", "DE", "TR", "BR", "JP"):
            assert country in row["App Store query"], (row["Name"], country)
        assert row["Google Play query"] == f'`"{row["Name"]}" site:play.google.com`', row
        assert row["Web query"] == f'`"{row["Name"]}"`', row


def _retired_patterns() -> list[re.Pattern[str]]:
    names = json.loads(_RETIRED.read_text(encoding="utf-8"))["names"]
    assert len(names) == 3
    return [re.compile(r"[ _-]?".join(re.escape(w) for w in name.split()), re.IGNORECASE) for name in names]


def test_working_names_are_gone_from_living_files() -> None:
    patterns = _retired_patterns()
    git = shutil.which("git")
    assert git is not None, "git is needed to list the tracked files"
    files = (
        subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, "ls-files", "-z"], cwd=_REPO, check=True, capture_output=True
        )
        .stdout.decode()
        .split("\0")
    )
    offenders = []
    for rel in files:
        if not rel or any(rel == p or (p.endswith("/") and rel.startswith(p)) for p, _ in _HISTORY_PATHS):
            continue
        path = _REPO / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for pattern in patterns:
            if pattern.search(text):
                offenders.append(f"{rel}: {pattern.pattern}")
    assert offenders == []


_CALLER_ROOTS = ("backend/tests/", "panel/src/", "panel/e2e/", "infra/smoke/")
"""The tests and fixtures that use a demo project's name: they import or read the constants of
``mia.demo.identity`` instead of spelling it, so a rename is ``_PROJECTS`` plus a fixture refresh (P22.01)."""
_NAME_GOLDENS = {
    "backend/tests/fixtures/memory/brief.md": "golden of test_memory_index, refreshed on a rename",
    "backend/tests/fixtures/memory/index.md": "golden of test_memory_index, refreshed on a rename",
    "backend/tests/fixtures/memory/export/index.md": "golden of test_memory_export, refreshed on a rename",
    "backend/tests/fixtures/demo_cli/end-2026-09-30.txt": (
        "golden of test_demo_cli (what `mia demo` prints), refreshed on a rename with MIA_REGENERATE_GOLDEN=1"
    ),
}


def _name_patterns() -> list[re.Pattern[str]]:
    patterns = [
        re.compile(r"[ _-]?".join(re.escape(w) for w in name.split()), re.IGNORECASE)
        for name in PROJECT_NAMES
    ]
    prefixes = [product_prefix(pid) for pid in (ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID)]
    return patterns + [re.compile(re.escape(prefix), re.IGNORECASE) for prefix in prefixes]


def test_callers_use_the_name_constants() -> None:
    patterns = _name_patterns()
    git = shutil.which("git")
    assert git is not None, "git is needed to list the tracked files"
    files = (
        subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, "ls-files", "-z", *_CALLER_ROOTS], cwd=_REPO, check=True, capture_output=True
        )
        .stdout.decode()
        .split("\0")
    )
    assert any(rel.endswith("test_demo_identity.py") for rel in files)
    offenders: list[str] = []
    for rel in files:
        if not rel or rel in _NAME_GOLDENS:
            continue
        path = _REPO / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        offenders.extend(f"{rel}: {p.pattern}" for p in patterns if p.search(text))
    assert offenders == []


def test_name_goldens_hold_the_current_names() -> None:
    # The exempt goldens are rendered from the constants; a stale one fails its own test, and this one.
    for rel in _NAME_GOLDENS:
        assert PROJECT_NAMES[0] in (_REPO / rel).read_text(encoding="utf-8"), rel


def test_retired_names_are_spelled_in_every_form() -> None:
    patterns = _retired_patterns()
    for pattern in patterns:
        words = pattern.pattern.split("[ _-]?")
        for joiner in (" ", "-", "_", ""):
            assert pattern.search(joiner.join(w.replace("\\", "").lower() for w in words))


_GOOD = ("quill-harbor", "Quill Harbor", "quill_premium", "USD", "UTC")


@pytest.mark.parametrize(
    ("row", "rule"),
    [
        (("レシピ-notes", "レシピ Notes", "recipe_premium", "USD", "UTC"), "ASCII letters only"),
        (("riddle", "Riddle", "riddle_premium", "USD", "UTC"), "two words required"),
        (("thirteenchars-tile", "Thirteenchars Tile", "x_premium", "USD", "UTC"), "longer than 12 letters"),
        (("", "", "x_premium", "USD", "UTC"), "empty"),
        (("mia-recipes", "MIA Recipes", "mia_premium", "USD", "UTC"), "must not hold MIA"),
        (("official-tiles", "Official Tiles", "o_premium", "USD", "UTC"), "forbidden word"),
        (("quill-harbor", "Quill Harbor", "other_premium", "EUR", "UTC"), "duplicate slug"),
        (("pebble-tiles", "Pebble Tiles", "Pebble-Premium", "USD", "UTC"), "product prefix"),
        (("pebble-tile", "Pebble Tiles", "pebble_premium", "USD", "UTC"), "slug must be"),
    ],
)
def test_project_rows_refuse_bad_names(row: tuple[str, str, str, str, str], rule: str) -> None:
    with pytest.raises(ValueError, match=rule):
        check_project_rows([_GOOD, row])


def test_project_rows_accept_the_fixed_names() -> None:
    check_project_rows([(project_slug(name), name, "x_premium", "USD", "UTC") for name in PROJECT_NAMES])


def test_derived_ids_follow_the_name(identity: DemoIdentity) -> None:
    assert [p.project_id for p in identity.projects] == [ADS_PROJECT_ID, REFUND_PROJECT_ID, STORY_PROJECT_ID]
    assert DEMO_MEMORY_PROJECT == ADS_PROJECT_ID
    for project, name in zip(identity.projects, PROJECT_NAMES, strict=True):
        slug = project_slug(name)
        assert project.project_id == f"prj-{slug}"
        apps = [a for a in identity.apps if a.project_id == project.project_id]
        bundle = next(a.bundle_id for a in apps if a.platform == "ios")
        package = next(a.play_package for a in apps if a.platform == "android")
        assert bundle == package == "com.demostudio." + slug.replace("-", "")
        assert bundle is not None
        assert re.fullmatch(r"[a-z0-9.]+", bundle)
        prefix = product_prefix(project.project_id)
        assert re.fullmatch(r"[a-z0-9_]+", prefix)
        assert prefix.startswith(slug.split("-")[0] + "_")
        repo = repository_name(slug)
        assert re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+", repo)
        assert repo == f"demo-studio/{slug}"
    with pytest.raises(ValueError, match="not a fixed demo project"):
        product_prefix("prj-bench-app-04")
