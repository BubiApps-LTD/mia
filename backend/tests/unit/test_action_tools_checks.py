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

P17.26 acceptance: ``actions_undo_propose`` turns an applied action's stored inverse into a new
``pending_approval`` proposal with the token as proposer and no approval; ``action_verify_manual`` reads a
manual step back and marks it ``applied`` only when every field holds, otherwise it stays
``manual_required``. Neither sends anything to the fake platform.
"""

import ast
import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from mia.actions import catalog
from mia.actions import manual as manual_module
from mia.actions.links import platform_link
from mia.actions.proposals import ProposalError
from mia.actions.store import ProposalStore
from mia.connectors.apple_ads.fake import ADGROUP_IOS
from mia.mcp import action_tools
from mia.mcp.action_tools import (
    CLIP_LEVELS,
    ActionArg,
    ActionToolService,
    CancelResult,
    GetResult,
    ListResult,
    ProposeResult,
    UndoResult,
    VerifyResult,
    _clip_actions,
    _fit,
    _text,
)
from mia.mcp.budget import BYTES_PER_TOKEN, DEFAULT_BUDGET
from mia.mcp.reader import Caller, ReadError, ReadService
from mia.state.schema import action_approvals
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


# --- P17.26: undo proposals and manual-step verification over MCP -----------------------------------------


def _approval_count(panel: Panel) -> int:  # noqa: F811
    with panel.engine.connect() as conn:
        return len(conn.execute(action_approvals.select()).all())


async def test_undo_proposes_and_verify_reads_back_without_writing(panel: Panel) -> None:  # noqa: F811
    mcp = ActionToolService(panel.proposals, cast(ReadService, None))
    first = await panel.propose(PAUSE_C1, TWO_FIELDS_S1)
    pause, manual = (a["action_id"] for a in first["actions"])
    assert panel.post(f"/api/actions/{pause}/approve", {}).json()["status"] == "applied"
    panel.platform.fault = "manual"
    assert panel.post(f"/api/actions/{manual}/approve", {"password": PASSWORD}).json()["status"] == (
        "manual_required"
    )
    sent, approvals = len(panel.platform.sent), _approval_count(panel)

    # undo: a new pending proposal from the stored inverse, proposed by the token, with no approval
    undo = await mcp.undo(CALLER, "p1", pause)
    UndoResult.model_validate(undo)
    assert undo["replayed"] is False
    assert undo["undo_of"] == pause
    assert undo["proposal_id"] != first["proposal_id"]
    (inverse,) = undo["actions"]
    assert inverse["status"] == "pending_approval"
    assert (inverse["action_type"], inverse["params"]) == ("set_status", {"status": "active"})
    assert inverse["diff"] == [{"field": "status", "before": "PAUSED", "after": "ACTIVE"}]
    assert catalog.UNDO_NOTICE in undo["rationale"]
    assert _events(panel, inverse["action_id"])[0][2] == "token:tok-all"
    assert panel.platform.entities["campaign/c1"]["status"] == "PAUSED"  # the undo itself applied nothing
    again = await mcp.undo(CALLER, "p1", pause)  # the still-pending undo is replayed
    assert (again["proposal_id"], again["replayed"]) == (undo["proposal_id"], True)
    with pytest.raises(ProposalError, match="only an applied"):
        await mcp.undo(CALLER, "p1", inverse["action_id"])
    with pytest.raises(ProposalError, match="unknown action"):
        await mcp.undo(CALLER, "p2", pause)  # another project's view does not see it (U-09)

    # verify: a mismatch keeps the step open and is audited, a match marks it applied
    not_yet = await mcp.verify_manual(CALLER, "p1", manual)
    VerifyResult.model_validate(not_yet)
    assert (not_yet["status"], not_yet["verified"]) == ("manual_required", False)
    assert "shows no change yet" in not_yet["detail"]
    assert panel.status(manual) == "manual_required"
    panel.platform.entities["adset/s1"]["daily_budget"] = "41.00"
    panel.platform.entities["adset/s1"]["countries"] = "DE,FR"  # the user applied it in the platform UI
    done = await mcp.verify_manual(CALLER, "p1", manual)
    assert (done["status"], done["verified"]) == ("applied", True)
    assert panel.status(manual) == "applied"
    trail = _events(panel, manual)
    assert trail[-2][:3] == ("manual_required", "manual_required", "token:tok-all")
    assert trail[-1][:3] == ("manual_required", "applied", "token:tok-all")
    # P17 review: the client lost that answer and repeats the call; the same applied result comes back,
    # nothing is read or written again and the audit trail is unchanged
    reads = len(panel.platform.reads)
    again = await mcp.verify_manual(CALLER, "p1", manual)
    VerifyResult.model_validate(again)
    assert again == done
    assert len(panel.platform.reads) == reads
    assert _events(panel, manual) == trail
    with pytest.raises(ProposalError, match="the action is applied; only a manual step"):
        await mcp.verify_manual(CALLER, "p1", pause)  # applied through the API, never a manual step

    # neither tool wrote to the platform nor created an approval (U-02)
    assert len(panel.platform.sent) == sent
    assert _approval_count(panel) == approvals
    assert {"actions_undo_propose", "action_verify_manual"} <= set(action_tools.ACTIONS_TOOLS)


async def test_actions_list_get_and_propose_say_demo_sandbox_like_the_panel(panel: Panel) -> None:  # noqa: F811
    """P24.54 (R-MCP): actions_list, actions_get and actions_propose carry the panel's demo_sandbox."""
    from mia.state.demo import mark_demo_connections

    mcp = ActionToolService(panel.proposals, cast(ReadService, None), engine=lambda: panel.engine)
    decrease = ActionArg(
        source="meta_ads", entity="adset/s1", action_type="set_daily_budget", params={"amount": "30.00"}
    )

    async def flags() -> tuple[bool, bool, bool, bool]:
        proposed = await mcp.propose(CALLER, "p1", [decrease], "why", [], None)
        ProposeResult.model_validate(proposed)
        pid = proposed["proposal_id"]
        got = await mcp.get(CALLER, "p1", pid)
        GetResult.model_validate(got)
        listed = mcp.list_actions(CALLER, "p1", None, None)
        ListResult.model_validate(listed)
        (brief,) = [a for p in listed["proposals"] if p["proposal_id"] == pid for a in p["actions"]]
        review = panel.client.get(f"/api/actions/proposals/{pid}").json()
        assert got["actions"][0]["demo_sandbox"] is review["actions"][0]["demo_sandbox"]
        return (
            proposed["actions"][0]["demo_sandbox"],
            got["actions"][0]["demo_sandbox"],
            brief["demo_sandbox"],
            review["actions"][0]["demo_sandbox"],
        )

    assert await flags() == (False, False, False, False)  # a real connection
    mark_demo_connections(panel.engine, ["conn-meta"])
    assert await flags() == (True, True, True, True)


# --- P24.79: a refused proposal names the next human page -------------------------------------------------

READ_ONLY = Caller("tok-read", ("read",), None)
ORIGIN = "http://127.0.0.1:8790"  # no public URL set: the loopback panel (MIA_LOCAL_URL default)


def _no_scope(tool: str) -> str:
    return (
        f"this token has no propose scope; {tool} needs propose. The local agent of agent-header never holds "
        f"it. Ask the human to open {ORIGIN}/agents?section=connect&permissions=propose (human_step_link "
        'step=propose_access), confirm the token with "Suggest ad changes" there and put it in your client '
        'in place of the agent-header line. Proposals also need "Allow ad account changes" and the action '
        f"type turned on at {ORIGIN}/actions/guardrails (human_step_link step=guardrails)."
    )


async def test_a_token_without_propose_is_told_the_token_page_and_guardrails(
    site: apple.Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MIA_LOCAL_URL", raising=False)
    mcp = ActionToolService(site.proposals, cast(ReadService, None), engine=lambda: site.engine)
    with pytest.raises(ReadError) as refused:
        await mcp.propose(READ_ONLY, apple.PROJECT, [fifty()], "why", [], None)
    assert str(refused.value) == _no_scope("actions_propose")
    with pytest.raises(ReadError) as link:
        mcp.review_link(READ_ONLY, cast(Any, None), apple.PROJECT, "act-x", False)
    assert str(link.value) == _no_scope("actions_review_link")
    with pytest.raises(ReadError) as cancel:
        mcp.cancel(READ_ONLY, apple.PROJECT, "prp-x", None)
    assert str(cancel.value) == _no_scope("actions_cancel")
    with pytest.raises(ReadError) as undo:
        await mcp.undo(READ_ONLY, apple.PROJECT, "act-x")
    assert str(undo.value) == _no_scope("actions_undo_propose")
    with pytest.raises(ReadError) as verify:
        await mcp.verify_manual(READ_ONLY, apple.PROJECT, "act-x")
    assert str(verify.value) == _no_scope("action_verify_manual")


async def test_writes_off_and_a_disabled_type_name_the_guardrails_page(
    site: apple.Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MIA_LOCAL_URL", raising=False)
    mcp = ActionToolService(site.proposals, cast(ReadService, None), engine=lambda: site.engine)
    rules = site.proposals.guardrails()
    rules.set_master_switch(False, actor="test")
    with pytest.raises(ReadError) as off:
        await mcp.propose(CALLER, apple.PROJECT, [fifty()], "why", [], None)
    assert str(off.value) == (
        "proposal refused, nothing recorded: action 1: writes are off: the write master switch is off (the "
        "user turns it on in the panel). The human "
        'turns on "Allow ad account changes" and the action type keywords_add for apple_ads on MIA\'s '
        f"Guardrails page {ORIGIN}/actions/guardrails (human_step_link step=guardrails); then call "
        "actions_propose again."
    )
    caps = mcp.capabilities(CALLER, apple.PROJECT)
    why = {
        a["action_type"]: a["why_not_enabled"]
        for p in caps["platforms"]
        if p["platform"] == "apple_ads"
        for a in p["actions"]
    }
    assert why["keywords_add"] == (
        'writes are off: the human turns on "Allow ad account changes" on MIA\'s Guardrails page '
        "/actions/guardrails"
    )

    rules.set_master_switch(True, actor="test")
    rules.set_enabled("apple_ads", "keywords_add", False, actor="test")
    with pytest.raises(ReadError) as disabled:
        await mcp.propose(CALLER, apple.PROJECT, [fifty()], "why", [], None)
    assert str(disabled.value) == (
        "proposal refused, nothing recorded: action 1: keywords_add on apple_ads is not enabled (the user "
        "enables it in the panel). The human turns on "
        "the action type keywords_add for apple_ads on MIA's Guardrails page "
        f"{ORIGIN}/actions/guardrails (human_step_link step=guardrails)."
    )
    caps = mcp.capabilities(CALLER, apple.PROJECT)
    why = {
        a["action_type"]: a["why_not_enabled"]
        for p in caps["platforms"]
        if p["platform"] == "apple_ads"
        for a in p["actions"]
    }
    assert why["keywords_add"] == (
        "not enabled for this platform: the human turns it on on MIA's Guardrails page /actions/guardrails"
    )
