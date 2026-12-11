# SPDX-License-Identifier: AGPL-3.0-only

"""P9.14 acceptance: every proposal tool result fits the default token budget (docs/mcp/tools.md).

Dropping the evidence rows and the oldest events is not enough for a large plan: an Apple ``keywords_add``
with fifty 80-character keywords repeats them in ``params``, ``before``, ``diff`` and ``inverse``. Through
the real proposal service and the fake Apple Ads API:

- the fifty-keyword proposal fits the default budget in ``actions_propose``, ``actions_get`` and
  ``actions_cancel``, the action says ``truncated`` and ``notes`` say what was cut; identifiers, status and
  the payload digest stay whole, and the stored proposal keeps every keyword;
- a small proposal is returned unchanged (no ``truncated``, no notes);
- the largest request the service accepts (20 such actions, a 4,000-character non-ASCII rationale, five
  long evidence queries, many events) still fits and validates against the output schemas.
"""

import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import BaseModel

from mia.actions.proposals import MAX_ACTIONS, MAX_EVIDENCE, MAX_RATIONALE
from mia.connectors.apple_ads.fake import ADGROUP_IOS
from mia.mcp.action_tools import (
    ActionArg,
    ActionToolService,
    CancelResult,
    GetResult,
    ProposeResult,
    _fit,
    _text,
)
from mia.mcp.budget import BYTES_PER_TOKEN, DEFAULT_BUDGET
from mia.mcp.reader import Caller, ReadService
from tests.unit import test_apple_ads_writes as apple

LIMIT = DEFAULT_BUDGET * BYTES_PER_TOKEN
CALLER = Caller("tok-all", ("read", "propose"), None)
KEYWORDS = [{"text": f"{n:02d} " + "k" * 77, "match_type": "EXACT", "bid": "1.20"} for n in range(50)]


@pytest.fixture
def site(tmp_path: Path) -> Iterator[apple.Site]:
    with apple.apple_ads_site(tmp_path) as built:
        yield built


def tools(site: apple.Site) -> ActionToolService:
    # No evidence in these proposals, so the reader (the query sandbox) is never reached.
    return ActionToolService(site.proposals, cast(ReadService, None))


def fifty() -> ActionArg:
    return ActionArg(
        source="apple_ads",
        entity=f"adgroup/{ADGROUP_IOS}",
        action_type="keywords_add",
        params={"keywords": KEYWORDS},
    )


async def test_the_fifty_keyword_proposal_fits_the_default_budget_and_says_it_was_cut(
    site: apple.Site,
) -> None:
    service = tools(site)
    stored = await site.proposals.propose(
        apple.PROPOSER,
        apple.PROJECT,
        [apple.act(f"adgroup/{ADGROUP_IOS}", "keywords_add", keywords=KEYWORDS)],
        "Add the long-tail keywords.",
    )
    assert len(_text(stored)) > LIMIT  # the uncut detail is over the budget
    full = stored["actions"][0]

    data = await service.propose(CALLER, apple.PROJECT, [fifty()], "Add the long-tail keywords.", [], "k-50")
    pid = data["proposal_id"]
    results: list[tuple[type[BaseModel], dict[str, Any]]] = [
        (ProposeResult, data),
        (GetResult, await service.get(CALLER, apple.PROJECT, pid)),
        (CancelResult, service.cancel(CALLER, apple.PROJECT, pid, None)),
    ]
    for model, result in results:
        assert len(_text(result)) <= LIMIT, model
        model.model_validate(result)
        (action,) = result["actions"]
        assert action["truncated"] is True
        assert any("truncated true" in n and "panel" in n for n in result["notes"])
        assert len(action["params"]["keywords"]) < len(KEYWORDS)
        assert action["params"]["keywords"][0]["text"].startswith("00 ")  # the first entries are kept
        for key in ("action_id", "payload_digest", "entity", "action_type", "source", "connection_id"):
            assert action[key] == results[0][1]["actions"][0][key]
        assert list(result)[:2] == ["provenance", "untrusted"]
    assert data["actions"][0]["payload_digest"] == full["payload_digest"]  # the same payload, never cut
    record = site.action(data["actions"][0]["action_id"])
    assert len(record.params["keywords"]) == len(KEYWORDS)  # only the answer is cut, never the record


async def test_a_small_proposal_is_returned_whole(site: apple.Site) -> None:
    small = ActionArg(
        source="apple_ads", entity=f"adgroup/{ADGROUP_IOS}", action_type="keywords_add",
        params={"keywords": KEYWORDS[:2]},
    )  # fmt: skip
    data = await tools(site).propose(CALLER, apple.PROJECT, [small], "Two keywords.", [], None)
    assert "truncated" not in data["actions"][0]
    assert data.get("notes", []) == []
    assert len(data["actions"][0]["params"]["keywords"]) == 2


async def test_the_largest_accepted_request_still_fits(site: apple.Site) -> None:
    data = await tools(site).propose(CALLER, apple.PROJECT, [fifty()], "x", [], None)
    one = data["actions"][0]
    stored = await site.proposals.propose(
        apple.PROPOSER,
        apple.PROJECT,
        [apple.act(f"adgroup/{ADGROUP_IOS}", "keywords_add", keywords=KEYWORDS)],
        "y",
    )
    template = stored["actions"][0]
    assert "truncated" not in template
    actions = []
    for n in range(MAX_ACTIONS):
        action = copy.deepcopy(template)
        action["action_id"] = f"{one['action_id']}-{n}"
        action["seq"] = n + 1
        action["warnings"] = [w * 3 for w in action["warnings"]] * 3
        actions.append(action)
    big: dict[str, Any] = {
        **{k: v for k, v in data.items() if k not in ("actions", "guardrails", "notes")},
        "rationale": "ü" * MAX_RATIONALE,  # 6 bytes each once escaped
        "evidence": [
            {"label": "é" * 200, "sql": "SELECT " + "x" * 2_000, "columns": ["a"], "rows": [["b" * 200]] * 20}
            for _ in range(MAX_EVIDENCE)
        ],
        "actions": actions,
        "guardrails": [
            {"action_id": a["action_id"], "checks": a["guardrails"], "reauthentication_required": False}
            for a in actions
        ],
        "notes": [],
        "events": [
            {"action_id": a["action_id"], "at": "2026-10-31T09:00:00Z", "from_status": None,
             "to_status": "pending_approval", "actor": "token:tok-all", "detail": "d" * 300}
            for a in actions for _ in range(10)
        ],
    }  # fmt: skip
    fitted = _fit(copy.deepcopy(big))
    assert len(_text(fitted)) <= LIMIT
    GetResult.model_validate(
        {k: v for k, v in fitted.items() if k not in ("guardrails", "replayed", "validation")}
    )
    assert fitted["actions"][0]["action_id"] == actions[0]["action_id"]
    assert all(a["truncated"] for a in fitted["actions"])
    assert len(fitted["guardrails"]) == len(fitted["actions"])
    assert fitted["events"] == []
