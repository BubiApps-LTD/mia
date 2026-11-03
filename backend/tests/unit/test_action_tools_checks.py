# SPDX-License-Identifier: AGPL-3.0-only

"""P9.17 acceptance: clipping a proposal to fit the token budget keeps every guardrail check's outcome.

A guardrail check is ``{rule, limit, value, result}``. Cutting it like any nested object kept three keys
and dropped ``result``, so at the small clip levels the agent saw checks with no outcome. Now, at every
clip level down to (0, 0), in ``actions[].guardrails`` and in ``actions_propose``'s ``guardrails[].checks``,
every check is kept with its ``rule`` and ``result`` whole; only ``limit`` and ``value`` are cut. Through
the real proposal service and the fake Apple Ads API, a proposal forced to the (0, 0) level shows them.
"""

import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from mia.connectors.apple_ads.fake import ADGROUP_IOS
from mia.mcp import action_tools
from mia.mcp.action_tools import CLIP_LEVELS, ProposeResult, _clip_actions, _fit, _text
from mia.mcp.budget import BYTES_PER_TOKEN, DEFAULT_BUDGET
from tests.unit import test_apple_ads_writes as apple
from tests.unit.test_action_tools_budget import CALLER, KEYWORDS, fifty, tools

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
