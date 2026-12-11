# SPDX-License-Identifier: AGPL-3.0-only

"""P9.17 acceptance: clipping a proposal to fit the token budget keeps every guardrail check's outcome.

A guardrail check is ``{rule, limit, value, result}``. Cutting it like any nested object kept three keys
and dropped ``result``, so at the small clip levels the agent saw checks with no outcome. Now, at every
clip level down to (0, 0), in ``actions[].guardrails`` and in ``actions_propose``'s ``guardrails[].checks``,
every check is kept with its ``rule`` and ``result`` whole; only ``limit`` and ``value`` are cut. Through
the real proposal service and the fake Apple Ads API, a proposal forced to the (0, 0) level shows them.

P17.25 acceptance: ``actions_get`` carries the panel review's guardrail results,
``reauthentication_required``, ``approve_all_eligible``, ``undo_available`` and ``manual_link``;
``actions_cancel`` takes a reason kept in the audit log and closes a ``manual_required`` step as
``cancelled`` without any platform request, through ``mia.actions.manual``, which imports neither the
approval service nor the executor (``writes:guard``).
"""

import ast
import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from mia.actions import manual as manual_module
from mia.actions.links import platform_link
from mia.actions.store import ProposalStore
from mia.connectors.apple_ads.fake import ADGROUP_IOS
from mia.mcp import action_tools
from mia.mcp.action_tools import (
    CLIP_LEVELS,
    ActionToolService,
    CancelResult,
    GetResult,
    ProposeResult,
    _clip_actions,
    _fit,
    _text,
)
from mia.mcp.budget import BYTES_PER_TOKEN, DEFAULT_BUDGET
from mia.mcp.reader import ReadService
from tests.unit import test_apple_ads_writes as apple
from tests.unit.test_action_tools_budget import CALLER, KEYWORDS, fifty, tools
from tests.unit.test_approval_service import DECREASE_S1, PAUSE_C1, TWO_FIELDS_S1
from tests.unit.test_panel_actions_api import INCREASE_C3, PASSWORD, Panel, _allow_increase, panel  # noqa: F401 - the fixture

LIMIT = DEFAULT_BUDGET * BYTES_PER_TOKEN
CHECKS = [
    {"rule": f"rule_{n}_" + "r" * 30, "limit": "L" * 120, "value": "V" * 120, "result": "pass"}
    for n in range(6)
]


@pytest.fixture
def site(tmp_path: Path) -> Iterator[apple.Site]:
    with apple.apple_ads_site(tmp_path) as built:
        yield built


def assert_outcomes(checks: list[dict[str, Any]], originals: list[dict[str, Any]]) -> None:
    assert len(checks) == len(originals)  # whole checks are kept
    for check, original in zip(checks, originals, strict=True):
        assert check["rule"] == original["rule"]
        assert check["result"] == original["result"]
        assert set(check) == set(original)


@pytest.mark.parametrize(("items", "chars"), CLIP_LEVELS)
def test_every_clip_level_keeps_each_check_rule_and_result(items: int, chars: int) -> None:
    actions = [
        {"action_id": f"a{n}", "params": {"x": "p" * 500}, "guardrails": copy.deepcopy(CHECKS)}
        for n in range(3)
    ]
    data: dict[str, Any] = {
        "actions": actions,
        "guardrails": [{"action_id": a["action_id"], "checks": copy.deepcopy(CHECKS)} for a in actions],
    }
    _clip_actions(data, actions, items, chars)
    for action in data["actions"]:
        assert action["truncated"] is True
        assert_outcomes(action["guardrails"], CHECKS)
        for check in action["guardrails"]:
            assert len(check["limit"]) <= max(chars, 1)
            assert len(check["value"]) <= max(chars, 1)
    for summary in data["guardrails"]:
        assert_outcomes(summary["checks"], CHECKS)


async def test_a_proposal_clipped_to_the_last_level_still_shows_every_check_result(
    site: apple.Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = await tools(site).propose(
        CALLER, apple.PROJECT, [fifty()], "Add the long-tail keywords.", [], None
    )
    stored = await site.proposals.propose(
        apple.PROPOSER,
        apple.PROJECT,
        [apple.act(f"adgroup/{ADGROUP_IOS}", "keywords_add", keywords=KEYWORDS)],
        "y",
    )
    template = stored["actions"][0]
    assert template["guardrails"]
    assert all(c["result"] == "pass" for c in template["guardrails"])
    actions = []
    for n in range(4):
        action = copy.deepcopy(template)
        action["action_id"] = f"{data['actions'][0]['action_id']}-{n}"
        action["seq"] = n + 1
        action["guardrails"] = action["guardrails"] + copy.deepcopy(CHECKS)
        actions.append(action)
    big: dict[str, Any] = {
        **{k: v for k, v in data.items() if k not in ("actions", "guardrails", "notes")},
        "actions": actions,
        "guardrails": [
            {"action_id": a["action_id"], "checks": a["guardrails"], "reauthentication_required": False}
            for a in actions
        ],
        "notes": [],
    }
    originals = copy.deepcopy(actions)
    # Only the last clip level is tried, so the answer is the (0, 0) cut of every action.
    monkeypatch.setattr(action_tools, "CLIP_LEVELS", (CLIP_LEVELS[-1],))
    fitted = _fit(copy.deepcopy(big))
    assert len(_text(fitted)) <= LIMIT
    ProposeResult.model_validate(fitted)
    assert len(fitted["actions"]) == len(originals)  # no action had to be left out
    for action, original in zip(fitted["actions"], originals, strict=True):
        assert action["truncated"] is True
        assert action["params"] == {}  # the (0, 0) level was applied
        assert_outcomes(action["guardrails"], original["guardrails"])
    for summary, original in zip(fitted["guardrails"], originals, strict=True):
        assert_outcomes(summary["checks"], original["guardrails"])


# --- P17.25: the review detail, a cancel reason and manual-step dismissal ---------------------------------

REVIEW_FIELDS = (
    "guardrails",
    "reauthentication_required",
    "approve_all_eligible",
    "undo_available",
    "manual_link",
)
MANUAL_SOURCE = Path(manual_module.__file__).read_text(encoding="utf-8")
LINK_C1 = "https://adsmanager.facebook.com/adsmanager/manage/campaigns?act=42&selected_campaign_ids=c1"


def _events(panel: Panel, action_id: str) -> list[tuple[str | None, str, str, str | None]]:  # noqa: F811
    return [
        (e.from_status, e.to_status, e.actor, e.detail)
        for e in ProposalStore(panel.engine).events([action_id])
    ]


async def test_actions_get_matches_the_review_and_cancel_takes_a_reason_and_manual_steps(
    panel: Panel,  # noqa: F811
) -> None:
    async def ui_link(connection_id: str, source: str, entity: str, campaign_id: str) -> str | None:
        return platform_link(source, "42", entity, campaign_id)

    panel.approvals._ui_link = ui_link
    panel.proposals._ui_link = ui_link
    mcp = ActionToolService(panel.proposals, cast(ReadService, None))

    first = await panel.propose(PAUSE_C1, TWO_FIELDS_S1)
    manual, applied = (a["action_id"] for a in first["actions"])
    panel.platform.fault = "manual"
    assert panel.post(f"/api/actions/{manual}/approve", {}).json()["status"] == "manual_required"
    assert panel.post(f"/api/actions/{applied}/approve", {"password": PASSWORD}).json()["status"] == "applied"
    _allow_increase(panel)
    second = await panel.propose(DECREASE_S1, INCREASE_C3)
    eligible, risky = (a["action_id"] for a in second["actions"])

    for proposal in (first, second):
        pid = proposal["proposal_id"]
        review = panel.client.get(f"/api/actions/proposals/{pid}").json()
        got = await mcp.get(CALLER, "p1", pid)
        GetResult.model_validate(got)
        panel_view = {a["action_id"]: {f: a[f] for f in REVIEW_FIELDS} for a in review["actions"]}
        mcp_view = {a["action_id"]: {f: a.get(f) for f in REVIEW_FIELDS} for a in got["actions"]}
        assert mcp_view == panel_view
    # the five fields carry the real values, not only matching defaults
    assert panel_view[eligible]["approve_all_eligible"] is True
    assert panel_view[risky]["reauthentication_required"] is True
    assert panel_view[risky]["approve_all_eligible"] is False
    assert all(c["result"] == "pass" for c in panel_view[eligible]["guardrails"])
    first_view = {a["action_id"]: a for a in (await mcp.get(CALLER, "p1", first["proposal_id"]))["actions"]}
    assert first_view[manual]["manual_link"] == LINK_C1
    assert first_view[applied]["undo_available"] is True
    assert first_view[applied]["manual_link"] is None

    # a reason, for one of two pending actions
    done = mcp.cancel(CALLER, "p1", second["proposal_id"], [eligible], "the budget is fine after all")
    CancelResult.model_validate(done)
    assert done["cancelled"] == [eligible]
    assert panel.status(eligible) == "cancelled"
    assert panel.status(risky) == "pending_approval"
    assert _events(panel, eligible)[-1] == (
        "pending_approval",
        "cancelled",
        "token:tok-all",
        "the budget is fine after all",
    )

    # a manual step is closed as cancelled and the platform gets no request
    sent, reads = len(panel.platform.sent), len(panel.platform.reads)
    closed = mcp.cancel(CALLER, "p1", first["proposal_id"], [manual], "applied differently by hand")
    assert closed["cancelled"] == [manual]
    assert panel.status(manual) == "cancelled"
    assert panel.status(applied) == "applied"  # an applied action is never cancelled
    assert _events(panel, manual)[-1] == (
        "manual_required",
        "cancelled",
        "token:tok-all",
        "applied differently by hand",
    )
    assert (len(panel.platform.sent), len(panel.platform.reads)) == (sent, reads)
    again = mcp.cancel(CALLER, "p1", first["proposal_id"], [manual], None)  # repeatable, changes nothing
    assert again["cancelled"] == []

    # writes:guard: the shared module reaches neither the approval service nor the executor
    tree = ast.parse(MANUAL_SOURCE)
    imported = {
        f"{n.module}.{a.name}" if isinstance(n, ast.ImportFrom) else a.name
        for n in ast.walk(tree)
        if isinstance(n, ast.Import | ast.ImportFrom)
        for a in n.names
    }
    assert not {m for m in imported if m and ("approval" in m or "executor" in m)}
