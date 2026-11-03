# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P0.14: deterministic demo identity seed and the known-truths file format."""

import dataclasses
import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from mia.demo.identity import (
    AD_NETWORKS,
    DEFAULT_SEED,
    DemoIdentity,
    build_identity,
)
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
    digest = hashlib.sha256(build_identity().to_json().encode()).hexdigest()
    assert digest == "492c1ef243c188925368763046ec0218bf0b8b22dffbc86e00ed18f125436647"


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
