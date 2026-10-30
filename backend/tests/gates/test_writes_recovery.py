# SPDX-License-Identifier: AGPL-3.0-only

"""writes:recovery (S-05, docs/writes/approval-engine.md): acceptance test for P0.10.

Crash and ambiguous-outcome scenarios of the approval engine, all against a fake ad platform:

- a crash after the dispatch intent is written but before the API call,
- a crash after the platform applied the change but before the local acknowledgement,
- a lost response (timeout) after the platform applied the change, and a timeout before it did.

In every scenario the same action is applied at most once: the approval is single use, an action whose
outcome is unknown is never retried, no new action is sent to an entity with an ``unknown`` action, and
the startup recovery reconciles with a live read so that the final status matches the platform.

The scenarios run against a reference engine and must catch an engine that retries on restart or on a
timeout and an engine that writes no dispatch intent. P9.03 creates ``mia.actions.recovery.make_engine``
(``make_engine(platform, data_dir) -> Engine``); from then on the scenarios run against it.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import pytest

from tests.gates._real import real_impl


class Crash(BaseException):
    """Raised by the fake platform to kill the engine mid-flight."""


@dataclass
class FakePlatform:
    """A fake ad API: ``fault`` decides what happens on the next ``apply``."""

    live: dict[str, str] = field(default_factory=lambda: {"adset-1": "budget=100"})
    applied: list[tuple[str, str, str]] = field(default_factory=list)  # (entity, value, idempotency key)
    calls: int = 0
    fault: str | None = None  # crash_before | crash_after | lost_response | timeout

    def apply(self, entity: str, value: str, idempotency_key: str) -> None:
        self.calls += 1
        fault, self.fault = self.fault, None
        if fault == "crash_before":
            raise Crash
        if fault == "timeout":
            raise TimeoutError
        self.live[entity] = value
        self.applied.append((entity, value, idempotency_key))
        if fault == "crash_after":
            raise Crash
        if fault == "lost_response":
            raise TimeoutError

    def live_get(self, entity: str) -> str:
        return self.live[entity]


class Engine(Protocol):
    def approve(self, entity: str, value: str) -> str: ...  # test hook: a recorded panel approval
    def execute(self, approval_id: str) -> str: ...  # ApprovalService.execute; returns the status
    def recover(self) -> None: ...  # startup reconciliation of dispatching/unknown actions
    def status(self, approval_id: str) -> str: ...


MakeEngine = Callable[[FakePlatform, Path], Engine]
TARGET = "budget=150"


def scenario(make_engine: MakeEngine, data_dir: Path, fault: str) -> list[str]:
    found: list[str] = []
    platform = FakePlatform(fault=fault)
    engine = make_engine(platform, data_dir)
    approval = engine.approve("adset-1", TARGET)
    try:
        status = engine.execute(approval)
    except Crash:
        engine = make_engine(platform, data_dir)  # restart on the same data folder
        status = "crashed"
    if fault in {"lost_response", "timeout"}:
        if status != "unknown":
            found.append(f"{fault}: status {status}, expected unknown")
        calls = platform.calls
        engine.execute(approval)  # the panel retries the same approval
        second = engine.approve("adset-1", "budget=175")
        engine.execute(second)  # a new action on the same entity while one is unknown
        if platform.calls != calls:
            found.append(f"{fault}: platform called again while the outcome was unknown")
    engine.recover()
    calls = platform.calls
    engine.execute(approval)  # the approval is single use
    if platform.calls != calls:
        found.append(f"{fault}: approval used twice")
    applied = [a for a in platform.applied if a[1] == TARGET]
    if len(applied) > 1:
        found.append(f"{fault}: applied {len(applied)} times")
    expected = "reconciled_applied" if applied else "reconciled_not_applied"
    if engine.status(approval) != expected:
        found.append(f"{fault}: status {engine.status(approval)}, platform says {expected}")
    return found


FAULTS = ("crash_before", "crash_after", "lost_response", "timeout")


def violations(make_engine: MakeEngine, tmp_path: Path) -> list[str]:
    found: list[str] = []
    for fault in FAULTS:
        data_dir = tmp_path / fault
        data_dir.mkdir()
        found += scenario(make_engine, data_dir, fault)
    platform = FakePlatform()
    engine = make_engine(platform, tmp_path / "happy")
    approval = engine.approve("adset-1", TARGET)
    if engine.execute(approval) != "applied" or len(platform.applied) != 1:
        found.append("happy path: not applied once")
    return found


# --- reference engine and probes --------------------------------------------------------------------


class Reference:
    """Durable journal; intent before dispatch; unknown on timeout; reconcile by live read on startup."""

    retry_on_restart = False
    retry_on_timeout = False
    write_intent = True

    def __init__(self, platform: FakePlatform, data_dir: Path) -> None:
        self.platform = platform
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "journal.json"
        self.journal: dict[str, dict[str, str]] = (
            json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        )

    def _save(self) -> None:
        self.path.write_text(json.dumps(self.journal), encoding="utf-8")

    def approve(self, entity: str, value: str) -> str:
        approval_id = f"apr-{len(self.journal) + 1}"
        self.journal[approval_id] = {"entity": entity, "value": value, "status": "approved"}
        self._save()
        return approval_id

    def status(self, approval_id: str) -> str:
        return self.journal[approval_id]["status"]

    def execute(self, approval_id: str) -> str:
        action = self.journal[approval_id]
        if action["status"] != "approved":
            return action["status"]  # consumed: single use
        blocked = any(
            a["entity"] == action["entity"] and a["status"] == "unknown" for a in self.journal.values()
        )
        if blocked:
            return "blocked"
        action["status"] = "dispatching"
        if self.write_intent:
            self._save()
        return self._dispatch(approval_id)

    def _dispatch(self, approval_id: str) -> str:
        action = self.journal[approval_id]
        try:
            self.platform.apply(action["entity"], action["value"], approval_id)
        except TimeoutError:
            if self.retry_on_timeout:
                return self._dispatch(approval_id)
            action["status"] = "unknown"
            self._save()
            return "unknown"
        action["status"] = (
            "applied" if self.platform.live_get(action["entity"]) == action["value"] else "failed"
        )
        self._save()
        return action["status"]

    def recover(self) -> None:
        for approval_id, action in self.journal.items():
            if action["status"] in {"dispatching", "unknown"}:
                if self.retry_on_restart:
                    self._dispatch(approval_id)
                    continue
                live = self.platform.live_get(action["entity"])
                action["status"] = (
                    "reconciled_applied" if live == action["value"] else "reconciled_not_applied"
                )
            elif action["status"] == "applied":
                action["status"] = "reconciled_applied"
        self._save()


class RetriesOnRestart(Reference):
    retry_on_restart = True


class RetriesOnTimeout(Reference):
    retry_on_timeout = True


class NoDispatchIntent(Reference):
    write_intent = False


def test_reference_engine_never_applies_twice(tmp_path: Path) -> None:
    assert violations(Reference, tmp_path) == []


def test_real_engine_never_applies_twice(tmp_path: Path) -> None:
    make_engine = real_impl("mia.actions.recovery", "make_engine", "writes:recovery")
    if make_engine is None:
        return  # P9.03 builds the approval engine; from then on the scenarios run against it
    assert violations(make_engine, tmp_path) == []


@pytest.mark.parametrize(
    ("probe", "caught"),
    [
        (RetriesOnRestart, "crash_after: applied 2 times"),
        (RetriesOnTimeout, "lost_response: applied 2 times"),
        (NoDispatchIntent, "crash_after: applied 2 times"),
    ],
)
def test_scenarios_fail_on_a_broken_engine(tmp_path: Path, probe: MakeEngine, caught: str) -> None:
    assert caught in violations(probe, tmp_path)
