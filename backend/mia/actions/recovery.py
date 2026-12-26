# SPDX-License-Identifier: AGPL-3.0-only

"""Crash recovery of the approval engine and its ``writes:recovery`` harness (P9.03, S-05).

:func:`recover` is what the app runs on startup and periodically: :meth:`ApprovalService.reconcile` settles
the actions a stopped process left in ``dispatching``, every ``unknown`` action and every consumed approval
that never reached a dispatch intent, with live reads only (nothing is sent again).

:func:`make_engine` wires the real :class:`ProposalService` and :class:`ApprovalService` over a real
``state.sqlite`` in ``data_dir`` to the gate's fake ad platform (``apply(entity, value, key)`` /
``live_get(entity)``), so ``backend/tests/gates/test_writes_recovery.py`` runs its crash and lost-response
scenarios against the code the app runs. It touches no real account.
"""

import hashlib
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol

import anyio

from mia.actions.approval import ApprovalError, ApprovalService
from mia.actions.dispatch import DispatchRequest
from mia.actions.manual import Outcome
from mia.actions.proposals import ActionInput, ProposalError, ProposalService, Proposer
from mia.actions.spec import Change, WriteSpec
from mia.connectors.base.live import EntityNotFoundError, LiveEntity
from mia.state import SqliteRecordStore, open_state, state_path
from mia.state.connections import write_credential_record_id
from mia.state.projects import ProjectStore
from mia.vault import MasterKey, Vault

log = logging.getLogger(__name__)


async def recover(service: ApprovalService) -> list[Outcome]:
    """Reconcile every action whose outcome is not known; logs (never raises) a failing run."""
    try:
        outcomes = await service.reconcile()
    except Exception:
        log.exception("reconciling the write actions failed; the next run tries again")
        return []
    for outcome in outcomes:
        log.info("write action %s reconciled: %s", outcome.action_id, outcome.status)
    return outcomes


# --- the writes:recovery harness ------------------------------------------------------------------------

SOURCE: Final = "meta_ads"
CONNECTION: Final = "conn-recovery"
PROJECT: Final = "recovery"
CAMPAIGN: Final = "c1"
FIELD: Final = "state"
SESSION: Final = "gate-session"
KEY: Final = hashlib.sha256(b"mia writes:recovery harness").digest()
PROPOSER: Final = Proposer("tok-recovery", None)


class Platform(Protocol):
    def apply(self, entity: str, value: str, idempotency_key: str) -> None: ...
    def live_get(self, entity: str) -> str: ...


class _SetValue:
    """A fake spec: ``set_status`` with ``params.value`` written to the opaque live field ``state``."""

    source = SOURCE
    action_type = "set_status"
    params = frozenset({"value"})

    def plan(self, kind: str, params: Mapping[str, Any], live: LiveEntity) -> Change:
        return Change((FIELD,), {FIELD: str(params["value"])}, "set_status", {"value": live.fields[FIELD]})


class Harness:
    """The gate's ``Engine`` protocol over the real services."""

    def __init__(self, platform: Platform, data_dir: Path) -> None:
        self.platform = platform
        self.engine = open_state(state_path(data_dir))
        projects = ProjectStore(self.engine)
        if projects.snapshot().project(PROJECT) is None:
            projects.create_project("Recovery", project_id=PROJECT)
            projects.add_connection(CONNECTION, source=SOURCE, level="account", display_name="Fake")
            projects.bind(PROJECT, CONNECTION, "campaign", CAMPAIGN)
            # D-13: the "Enable writes" step's result, a separate write credential for the connection.
            Vault(MasterKey.generate(), SqliteRecordStore(self.engine)).put(
                write_credential_record_id(CONNECTION), "{}"
            )
        specs: dict[tuple[str, str], WriteSpec] = {(SOURCE, "set_status"): _SetValue()}
        self.proposals = ProposalService(lambda: self.engine, self._live, lambda s, c: None, specs=specs)
        rules = self.proposals.guardrails()
        rules.set_master_switch(True, actor="gate")
        rules.set_enabled(SOURCE, "set_status", True, actor="gate")
        self.approvals = ApprovalService(
            lambda: self.engine, self._live, lambda s, c: None, self._dispatch, lambda: KEY, specs=specs
        )
        self._refused: dict[str, str] = {}

    async def _live(self, connection_id: str, source: str, entity: str) -> LiveEntity:
        kind, _, name = entity.partition("/")
        if connection_id != CONNECTION or kind != "adset":
            raise EntityNotFoundError(entity)
        fields = {"campaign_id": CAMPAIGN, "status": "ACTIVE", FIELD: self.platform.live_get(name)}
        return LiveEntity(entity, fields, datetime.now(UTC))

    async def _dispatch(self, request: DispatchRequest) -> None:
        self.platform.apply(
            request.entity.partition("/")[2], str(request.params["value"]), request.idempotency_key
        )

    def approve(self, entity: str, value: str) -> str:
        action = ActionInput(SOURCE, f"adset/{entity}", "set_status", {"value": value})

        async def run() -> dict[str, Any]:
            return await self.proposals.propose(PROPOSER, PROJECT, [action], "gate scenario")

        try:
            proposal = anyio.run(run)
        except ProposalError as exc:  # e.g. an action on the entity has an unknown outcome
            refused = f"refused-{len(self._refused) + 1}"
            self._refused[refused] = str(exc)
            return refused
        return self.approvals.approve(proposal["actions"][0]["action_id"], session_id=SESSION)

    def execute(self, approval_id: str) -> str:
        if approval_id in self._refused:
            return "refused"
        try:
            return anyio.run(self.approvals.execute, approval_id).status
        except ApprovalError:
            return "blocked"

    def recover(self) -> None:
        anyio.run(recover, self.approvals)

    def status(self, approval_id: str) -> str:
        if approval_id in self._refused:
            return "refused"
        with self.engine.connect() as conn:
            status = str(
                conn.exec_driver_sql(
                    "SELECT a.status FROM proposal_actions a JOIN action_approvals p USING (action_id) "
                    "WHERE p.approval_id = ?",
                    (approval_id,),
                ).scalar_one()
            )
        return "reconciled_not_applied" if status == "reconciled_failed" else status


def make_engine(platform: Platform, data_dir: Path) -> Harness:
    """The approval engine on ``data_dir`` against ``platform`` (the gate's fake ad API)."""
    return Harness(platform, data_dir)
