# SPDX-License-Identifier: AGPL-3.0-only

"""FastAPI application factory: the panel API under ``/api`` (P2.01), the MCP endpoint at ``/mcp`` (P3.01,
ADR-0027) and the built panel SPA for every other GET (P2.01, ADR-0005)."""

import asyncio
import contextlib
import json
import logging
import secrets
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import anyio.to_thread
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from mcp.server.auth.provider import TokenVerifier
from sqlalchemy import Engine
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Scope

from mia import __version__
from mia.actions.approval import KEY_BYTES as APPROVAL_KEY_BYTES
from mia.actions.approval import ApprovalService
from mia.actions.dispatch import DispatchRejectedError, DispatchRequest
from mia.actions.proposals import ProposalService
from mia.actions.recovery import recover
from mia.backup import daily_backup
from mia.connectors.base.live import LiveEntity
from mia.connectors.base.spec import ConnectorSpec
from mia.connectors.pulls import ConnectionPulls, named_lake_accounts, shipped_connectors
from mia.connectors.registry import connector_by_id
from mia.connectors.stale_auth import AuthRecovery, RecheckBackoff, recheck_auth_errors_loop
from mia.datadir import ensure_layout, service_lock
from mia.demo.sandbox import DemoSandbox
from mia.lake.erasure import erase_pending_in_service
from mia.lake.maintenance import close_windows, maintenance_handler
from mia.manage.confirm import CONFIRMED_OPERATIONS
from mia.manage.connections import card_connectors
from mia.manage.ops import (
    COMPACT_VERSIONS,
    PERSON_PURGE,
    BackupJobs,
    MaintenanceJobs,
    compact_versions_operation,
    person_purge_operation,
)
from mia.manage.projects import refresh_after_delete
from mia.manage.publish import published_of
from mia.manage.settings import BackupSchedule
from mia.manage.setup import DemoLoader, load_demo
from mia.manage.write_credentials import store_write_credential
from mia.mcp.action_tools import ActionToolService
from mia.mcp.admin_tools import (
    ActivityToolService,
    AuditToolService,
    OAuthToolService,
    OpsToolService,
    SettingsToolService,
    TokenToolService,
)
from mia.mcp.audit import AuditLog
from mia.mcp.connection_tools import ConnectionToolService
from mia.mcp.ga4_tool import REFRESH_LOCK, Ga4QueryService, refresh_warehouse
from mia.mcp.human_tools import HumanStepService
from mia.mcp.memory_tools import MemoryToolService
from mia.mcp.memory_write_tools import MemoryWriteToolService
from mia.mcp.project_tools import ProjectToolService
from mia.mcp.reader import ReadService, generation_path
from mia.mcp.repo_tools import RepoToolService
from mia.mcp.server import MCP_PATH, apply_public_url, build_server, mount_app
from mia.mcp.setup_tools import SetupToolService
from mia.mcp.source_tools import SourceToolService
from mia.mcp.sync_tool import SyncRequestService
from mia.mcp.tokens import (
    BANNER_LOGGER,
    StateTokenVerifier,
    first_start_banner,
    local_origin,
    sweep_expired_tokens,
    try_demo,
)
from mia.mcp.unassigned_tools import UnassignedToolService
from mia.memory.screen import vault_matcher
from mia.oauth.registry import client_lookup
from mia.oauth.server import OAuthTokenVerifier, protect_mcp
from mia.oauth.server import router as oauth_router
from mia.panel_api import key_mismatch_error, validation_error
from mia.panel_api import router as panel_router
from mia.panel_api.admin_setup_page import shell_router as admin_setup_shell_router
from mia.panel_api.confirm_page import shell_router as confirm_shell_router
from mia.panel_api.connect_page import shell_router as connect_shell_router
from mia.panel_api.logs import LogBuffer, configure_logging
from mia.panel_api.proxy import parse_trusted_proxies, trust_proxies
from mia.panel_api.proxy import trusted_proxies as configured_trusted_proxies
from mia.panel_api.reveal_page import shell_router as reveal_shell_router
from mia.panel_api.review_page import shell_router as review_shell_router
from mia.panel_api.security import LoginRateLimiter, PanelAuth
from mia.panel_api.spa import mount_spa
from mia.panel_api.spa import panel_dir as configured_panel_dir
from mia.repos import REPO_BUCKET, RepoSync
from mia.repos.read import RepoReader
from mia.runtime import raise_nofile
from mia.scheduler import BucketPolicy, Handler, Job, JobKind, JobQueue, Scheduler, StreamPlan
from mia.state import data_dir as configured_data_dir
from mia.state import open_state, state_path
from mia.state.builtin import ensure_builtin_connections
from mia.state.connections import credential_record_id, write_credential_record_id
from mia.state.demo import DEMO_CREDENTIAL_REFUSAL, demo_connections
from mia.state.human_links import SWEEP_EVERY as HUMAN_LINK_SWEEP_EVERY
from mia.state.human_links import sweep_expired
from mia.state.records import SqliteRecordStore
from mia.state.settings import dispatch_limits, public_url, read_deny
from mia.state.setup import mark_master_key_generated, setup_completed
from mia.supervisor import QueryWorkerSupervisor
from mia.upgrade import check_for_update, models_changed, prepare_startup
from mia.vault import (
    MASTER_KEY_PATH_ENV,
    REDACTOR,
    KeyMismatchError,
    Vault,
    install_log_redaction,
    load_master_key,
    preflight_master_key,
)
from mia.vault import master_key_path as configured_master_key_path
from mia.warehouse.publish_state import PUBLISH_BACKOFF, PublishDeferredError
from mia.warehouse.publisher import Publisher

__all__ = ["ADD_BUILTINS", "MASTER_KEY_PATH_ENV", "RUN_SCHEDULER", "create_app"]

log = logging.getLogger(__name__)

RUN_SCHEDULER = True
"""Whether ``create_app()`` runs the in-process scheduler by default; the test suite switches it off so no
test reaches github.com, and a test of the wiring passes ``scheduler=True``."""
ADD_BUILTINS = True
"""Whether a scheduler-running app adds the built-in connections at start (P14.06); the test suite switches it
off so no wiring test reaches the ECB, and the built-in wiring test switches it on with an offline ECB."""
SCHEDULER_POLL: Final = timedelta(seconds=30)
PUBLISH_POLL: Final = timedelta(seconds=5)
"""How often the warehouse publisher checks whether the lake has unpublished writes to publish (P11.33)."""
RECONCILE_EVERY: Final = timedelta(minutes=5)
BACKUP_CHECK_EVERY: Final = timedelta(hours=1)
"""How often the scheduler checks whether the daily local backup is due (P10.05)."""
UPDATE_CHECK_EVERY: Final = timedelta(hours=24)
"""How often the opt-in update check asks for the newest release while it is on (P10.06, U-05); the
service looks every ``BACKUP_CHECK_EVERY`` whether the last answer is that old."""
"""How often actions of unknown outcome are reconciled with a live read (P9.03); also once on startup."""
APPROVAL_KEY_RECORD: Final = "writes.approval_key"
SCHEDULER_STOP_WAIT: Final = 30.0  # seconds a stopping app waits for running jobs (T-02: the rest re-run)


def _resets_publish_backoff(handle: Handler) -> Handler:
    """A lake maintenance run can remove the cause of a failing publish (for example too many files), so the
    next rebuild is tried at once (P11.32)."""

    async def run(job: Job) -> None:
        try:
            await handle(job)
        finally:
            PUBLISH_BACKOFF.reset()

    return run


def dispatch_policy(pulls: ConnectionPulls) -> Callable[[str, JobKind], BucketPolicy]:
    """The scheduler's job-dispatch policy (P11.36): ``REPO_BUCKET`` for repo syncs only; every other job of
    a connection follows its connector's ``dispatch`` policy (``CONNECTOR_DISPATCH`` by default)."""

    def policy(source_id: str, kind: JobKind) -> BucketPolicy:
        return REPO_BUCKET if kind is JobKind.REPO_SYNC else pulls.dispatch_policy(source_id)

    return policy


async def healthz_green(app: ASGIApp) -> bool:
    """Call the app's own ``/healthz`` in process (no socket, U-05) and say whether it answered 200."""
    status: list[int] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            status.append(int(message["status"]))

    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/healthz",
        "raw_path": b"/healthz",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"127.0.0.1")],
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 8790),
    }
    await app(scope, receive, send)
    return status == [200]


async def announce_first_start(app: ASGIApp, engine: Engine) -> None:
    """Log the first-start banner (P21.02) while ``setup.completed_at`` is unset, after a green ``/healthz``.

    The banner never holds a token (M33 option 2); the log redactor stays as a second fence. A failure here
    never stops the service: the banner is a hint, the panel and ``mia setup-token`` stay the way in.
    """
    try:
        if await anyio.to_thread.run_sync(setup_completed, engine):
            return
        if not await healthz_green(app):
            log.warning("the /healthz self-check did not pass; no first-start banner")
            return
        logging.getLogger(BANNER_LOGGER).info(first_start_banner(local_origin(), demo=try_demo()))
    except Exception:
        log.exception("printing the first-start banner failed")


def create_app(
    *,
    master_key_path: Path | None = None,
    data_dir: Path | None = None,
    token_verifier: TokenVerifier | None = None,
    panel_dir: Path | None = None,
    trusted_proxies: str | None = None,
    scheduler: bool | None = None,
) -> FastAPI:
    """Build the MIA ASGI application; ``data_dir`` defaults to ``$MIA_DATA_DIR`` or ``/data``.

    ``token_verifier`` checks MCP bearer tokens (S-03); the default checks the panel-issued tokens hashed in
    ``state.sqlite`` (P3.02) and admits nothing before the state is open. ``panel_dir`` is the built SPA
    (default ``$MIA_PANEL_DIR``); without one only the API, ``/healthz`` and ``/mcp`` are served.
    ``trusted_proxies`` (default ``$MIA_TRUSTED_PROXIES``, empty) lists the reverse proxies whose forwarded
    client address and scheme are honoured (P2.15); a malformed entry stops startup. ``scheduler`` (default
    ``RUN_SCHEDULER``) runs the in-process scheduler (ADR-0004) with the hourly repo syncs (P8.02) and the
    saved connections' pulls (P11.13) and the daily lake maintenance (P11.30). ``$MIA_LOCAL_URL`` (P20.03)
    is the host-side loopback address of the panel and ``/mcp``; a value that is not a plain-http loopback
    origin with a port stops startup.
    """
    install_log_redaction()  # S-01: every log record of the process is scrubbed of known secrets
    configure_logging()  # P11.48: quiet httpx/httpcore and format stderr with UTC time, level and logger
    key_path = master_key_path if master_key_path is not None else configured_master_key_path()
    # P24.78: a key file uid 10001 cannot read stops here, before any other startup line, with one log
    # line and exit 78 (EX_CONFIG): no traceback, and the restart after the chown starts MIA.
    preflight_master_key(key_path)
    raise_nofile()  # P11.29: before the query worker is spawned, so it inherits the raised limit
    proxies = (
        parse_trusted_proxies(trusted_proxies)
        if trusted_proxies is not None
        else configured_trusted_proxies()
    )
    local_origin()  # P20.03 (S-09): a MIA_LOCAL_URL that is not a plain-http loopback origin stops startup
    try_demo()  # P21.02: a MIA_TRY other than demo or empty stops startup
    app_state: dict[str, Engine] = {}
    # P10.01: OAuth access tokens (bound to the public URL's /mcp resource) next to the panel bearer tokens.
    verifier = OAuthTokenVerifier(
        token_verifier if token_verifier is not None else StateTokenVerifier(lambda: app_state.get("engine")),
        lambda: app_state.get("engine"),
    )
    folder = data_dir if data_dir is not None else configured_data_dir()
    workers: dict[str, QueryWorkerSupervisor] = {}
    workers_lock = threading.Lock()

    def worker() -> QueryWorkerSupervisor | None:
        # The query worker (T-01) starts on the first warehouse read and stops with the app.
        if "engine" not in app_state:
            return None
        with workers_lock:
            if "query" not in workers:
                workers["query"] = QueryWorkerSupervisor(
                    folder / "lake",
                    folder / "tmp" / "query",
                    generation_path(lambda: app_state.get("engine"), folder),
                )
            return workers["query"]

    login_limiter = LoginRateLimiter()
    log_buffer = LogBuffer()
    reader = ReadService(lambda: app_state.get("engine"), worker)
    # P16.05: the writer's credential recovery memory (re-test backoff, test log, 401 strikes), which the
    # panel's Test and connection_test record into and sync_status reads (one process, ADR-0004)
    recovery = AuthRecovery()
    reader.configure_recovery(lambda: recovery)
    # P11 review r1: the demo load starts the query worker and caches the new generation's metadata
    # before it says "done", so the panel's first reads after the wizard do not wait on either
    # P22.06: the demo ad connections run on in-process fake platforms; only this module wires the sandbox
    sandbox = DemoSandbox(lambda: app_state.get("engine"))

    def load_demo_with_sandbox(path: Path, engine: Engine) -> int:
        # P22.06 (D-13): the panel's or setup_step's demo load holds the master key, so it seals each demo ad
        # connection's sandbox write record; master switch and enablement stay off (S-05)
        generation = load_demo(path, engine)
        key = getattr(getattr(app_ref.get("app"), "state", None), "master_key", None)
        if key is not None:
            vault = Vault(key.key, SqliteRecordStore(engine))
            for connection_id, values in sandbox.write_credentials().items():
                store_write_credential(vault, connection_id, values)
        return generation

    demo_loader = DemoLoader(folder, load=load_demo_with_sandbox, warm=reader.generation_meta)

    def audit() -> AuditLog | None:
        # P3.12: every MCP tool call is written to state.sqlite -> mcp_calls once the state is open.
        engine = app_state.get("engine")
        return AuditLog(engine) if engine is not None else None

    def sealed_values(record: str) -> dict[str, str]:
        engine, loaded = app_state.get("engine"), getattr(app_ref.get("app"), "state", None)
        key = getattr(loaded, "master_key", None)
        if engine is None or key is None:
            raise LookupError("MIA is starting")
        vault = Vault(key.key, SqliteRecordStore(engine))
        if not vault.exists(record):
            raise LookupError(record)
        values = json.loads(vault.get(record).reveal())
        out = {str(k): str(v) for k, v in values.items()} if isinstance(values, dict) else {}
        for value in out.values():
            REDACTOR.register(value)
        return out

    def credential(connection_id: str) -> dict[str, str]:
        # A connection's read credential for source_query_ga4 (P5.02), repo sync (P8.02) and the live reads
        # of the write engine; never returned (U-08, S-01). P22 review r1: a demo connection runs on the demo
        # sandbox, so a key an earlier version saved for it reads as no key and never reaches the provider.
        engine = app_state.get("engine")
        if engine is not None and connection_id in demo_connections(engine):
            raise LookupError(DEMO_CREDENTIAL_REFUSAL)
        return sealed_values(credential_record_id(connection_id))

    def write_credential(connection_id: str) -> dict[str, str]:
        # D-13 (P9.05): only the dispatcher sends a write, and only with the connection's separate write
        # credential, saved by the panel's "Enable writes" step; without it nothing is sent.
        return sealed_values(write_credential_record_id(connection_id))

    app_ref: dict[str, FastAPI] = {}
    # P11.33: the one warehouse publisher of the writer; every publish goes through it (and the refresh lock)
    publisher = Publisher(lambda engine: refresh_warehouse(folder, engine), folder / "lake")
    # P17.29: rebuild and compaction jobs of this, the writer, process; the version drop (U-04) runs only from
    # MIA's confirm page (P16.22)
    maintenance = MaintenanceJobs()
    CONFIRMED_OPERATIONS[COMPACT_VERSIONS] = compact_versions_operation(maintenance, folder, REFRESH_LOCK)

    def forget_erased() -> None:
        # P17.30: what a stopped service loses before `mia purge`: kept MCP result pages, the panel's log
        # buffer and the query worker with its open generation (the erasure emptied tmp/)
        reader.forget_results()
        log_buffer.clear()
        with workers_lock:
            query = workers.get("query")
        if query is not None:
            query.reset()

    # P17.30: the erasure (V-01 exception) runs only from MIA's confirm page, in this, the writer, process
    CONFIRMED_OPERATIONS[PERSON_PURGE] = person_purge_operation(folder, REFRESH_LOCK, forget_erased)
    # P17 review r2: the erasure a pull owes for the rows the lake held of an id it linked to an erased person
    # runs the same way, in the publisher's worker thread (never on the event loop)
    publisher.erase_pending = lambda engine: erase_pending_in_service(
        folder, engine, lock=REFRESH_LOCK, forget=forget_erased
    )
    ga4 = Ga4QueryService(
        lambda: app_state.get("engine"),
        reader,
        folder / "lake",
        credential,
        publisher.publish,
    )
    # P8.02: repo sync into <data>/repos; sync_request runs one repository's sync now. The token comes from
    # the GitHub connection's vault record (U-08) and reaches git only through its scrubbed environment.
    repo_sync = RepoSync(lambda: app_state.get("engine"), folder / "repos", credential)

    # P8.03: the repo read tools over those clones; the owner's deny list additions come from settings.
    def deny_extra() -> list[str]:
        engine = app_state.get("engine")
        return read_deny(engine) if engine is not None else []

    run_scheduler = RUN_SCHEDULER if scheduler is None else scheduler
    # P24.39: the daily local backup runs only with the scheduler; the Settings page and settings_get say so.
    # The panel's Back up now and backup_create share one BackupJobs: one backup per generation.
    backup_schedule: BackupSchedule = "daily" if run_scheduler else "off"
    backup_jobs = BackupJobs()

    def plan_repo_syncs(queue: JobQueue, now: datetime) -> int:
        # A failing tick (state busy, unreadable clone folder) is logged; the next tick plans again.
        try:
            return repo_sync.plan(queue, now)
        except Exception:
            log.exception("planning the repo syncs failed")
            return 0

    shipped: dict[str, object] = {}

    def pull_connectors() -> dict[str, object]:
        # P11.13: the panel's connectors (``app.state.source_connectors`` in tests), else the shipped ones.
        configured = getattr(getattr(app_ref.get("app"), "state", None), "source_connectors", None)
        if configured is not None:
            return dict(configured)
        if not shipped:
            shipped.update(shipped_connectors())
        return shipped

    def planned_pulls(pulls: ConnectionPulls) -> Callable[[], list[StreamPlan]]:
        def plans() -> list[StreamPlan]:
            # A failing tick (state busy) plans nothing; queued work still runs and the next tick plans again.
            try:
                return pulls.plans()
            except Exception:
                log.exception("planning the connector pulls failed")
                return []

        return plans

    async def run_scheduler_loop(running: Scheduler, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await running.run(stop, poll=SCHEDULER_POLL)
            except Exception:
                log.exception("the scheduler stopped on an error; restarting")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), SCHEDULER_POLL.total_seconds())

    repo_reader = RepoReader(repo_sync, deny=deny_extra)

    # P9.01: write proposals read the entity's live state through its connection's connector (the
    # credential stays in the vault, U-08) and check the campaign's project in the published link.
    async def on_sandbox(connection_id: str, source: str) -> bool:
        # P22.06: a demo ad connection (P21.04 marker) reads and writes only its fake platform; every other
        # connection keeps the vault credential and the network path, so a real one never reaches a fake
        if not await anyio.to_thread.run_sync(sandbox.handles, connection_id):
            return False
        if sandbox.ad_connections()[connection_id] != source:
            raise LookupError(f"{connection_id} is not a {source} connection")
        return True

    async def read_connector(connection_id: str, source: str, entity: str) -> Any:
        cls = type(connector_by_id(source))
        if await on_sandbox(connection_id, source):
            values = sandbox.read_credential(connection_id, entity)
            return cls(values, transport=sandbox.transport(connection_id))  # type: ignore[call-arg]
        values = await anyio.to_thread.run_sync(credential, connection_id)
        return cls(values)  # type: ignore[call-arg]

    async def live_read(connection_id: str, source: str, entity: str) -> LiveEntity:
        connector = await read_connector(connection_id, source, entity)
        result: LiveEntity = await connector.live_get(entity)
        return result

    def panel_base() -> str | None:
        engine = app_state.get("engine")
        return public_url(engine) if engine is not None else None

    # P9.10/P17.25: a manual_required action links to its entity in the platform UI; the account ID comes from
    # the connection's read credential (never shown itself, U-08).
    async def ui_link(connection_id: str, source: str, entity: str, campaign_id: str) -> str | None:
        connector = await read_connector(connection_id, source, f"campaign/{campaign_id}")
        link = getattr(connector, "ui_link", None)
        found = None if link is None else link(entity, campaign_id)
        return found if isinstance(found, str) else None

    proposals = ProposalService(
        lambda: app_state.get("engine"),
        live_read,
        reader.campaign_assignment,
        panel_base=panel_base,
        ui_link=ui_link,
    )

    # P9.03: approved actions are sent through the connector's ``apply_write`` (the platform write tasks
    # P9.06-P9.09 add it); the approval HMAC key is a vault record created on first use (S-01).
    async def dispatch(request: DispatchRequest) -> None:
        try:
            values = await anyio.to_thread.run_sync(write_credential, request.connection_id)
        except LookupError:
            raise DispatchRejectedError("writes are not enabled for this connection") from None
        cls = type(connector_by_id(request.source))
        try:
            demo = await on_sandbox(request.connection_id, request.source)
        except LookupError as exc:
            raise DispatchRejectedError(f"nothing was sent: {exc}") from None
        if demo:  # D-13 still holds: the write record exists; the fake takes the entity's account credential
            values = sandbox.read_credential(request.connection_id, request.entity)
            connector = cls(values, transport=sandbox.transport(request.connection_id))  # type: ignore[call-arg]
        else:
            connector = cls(values)  # type: ignore[call-arg]
        apply_write = getattr(connector, "apply_write", None)
        if apply_write is None:
            raise DispatchRejectedError(f"{request.source} has no write support in this version")
        await apply_write(request)

    approval_key_lock = threading.Lock()

    def approval_key() -> bytes:
        engine, loaded = app_state.get("engine"), getattr(app_ref.get("app"), "state", None)
        key = getattr(loaded, "master_key", None)
        if engine is None or key is None:
            raise LookupError("MIA is starting")
        vault = Vault(key.key, SqliteRecordStore(engine))
        with approval_key_lock:
            if not vault.exists(APPROVAL_KEY_RECORD):
                vault.put(APPROVAL_KEY_RECORD, secrets.token_hex(APPROVAL_KEY_BYTES))
            return bytes.fromhex(vault.get(APPROVAL_KEY_RECORD).reveal())

    approvals = ApprovalService(
        lambda: app_state.get("engine"),
        live_read,
        reader.campaign_assignment,
        dispatch,
        approval_key,
        ui_link=ui_link,
        # P24 review r2: a rejection text is screened against every stored credential, as memory notes are
        matchers=lambda: (REDACTOR,) if (v := sync_vault()) is None else (REDACTOR, vault_matcher(v)),
    )

    async def backup_loop(stop: asyncio.Event) -> None:
        # P10.05: a local backup when the newest in <data dir>/backups is a day old; keeps backup.keep.
        while not stop.is_set():
            try:
                await anyio.to_thread.run_sync(daily_backup, folder)
            except Exception:
                log.exception("the daily backup failed; it is tried again within the hour")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), BACKUP_CHECK_EVERY.total_seconds())

    async def update_check_loop(engine: Engine, stop: asyncio.Event) -> None:
        # P10.06: off by default; with updates.check off no request is made (U-05). One request a day.
        while not stop.is_set():
            try:
                await check_for_update(engine, every=UPDATE_CHECK_EVERY)
            except Exception:
                log.exception("the update check failed; it is tried again within the hour")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), BACKUP_CHECK_EVERY.total_seconds())

    async def model_rebuild(engine: Engine) -> None:
        # P10.06: the models changed with the upgrade; the old generation keeps serving until the rebuilt
        # one is published (the pointer switch is atomic, ADR-0022).
        try:
            n = await anyio.to_thread.run_sync(publisher.publish, engine)
            log.info("the warehouse was rebuilt with this version's models: generation %s", n)
        except PublishDeferredError as exc:
            log.warning("the background rebuild after the upgrade was skipped: %s", exc)
        except Exception:
            # P11.32: refresh_warehouse recorded the failure (sync_status and the panel say publishing fails)
            log.exception("the background rebuild after the upgrade failed; the old generation keeps serving")

    async def reconcile_loop(stop: asyncio.Event) -> None:
        # S-05: on startup and then periodically, actions whose outcome is unknown are settled by a live
        # read; nothing is sent again.
        while not stop.is_set():
            await recover(approvals)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), RECONCILE_EVERY.total_seconds())

    async def human_link_sweep_loop(engine: Engine, stop: asyncio.Event) -> None:
        # P16.23 (S-01, U-08): on start and then every few minutes, the sealed vault record of an expired
        # single-use link is deleted and an expired link row goes once its outcome is a day old.
        while not stop.is_set():
            try:
                await anyio.to_thread.run_sync(sweep_expired, engine)
            except Exception:
                log.exception("sweeping the expired human links failed; it is tried again shortly")
            try:
                # P21.03: an expired MCP token (a helper token) leaves the list seven days after its expiry
                await anyio.to_thread.run_sync(sweep_expired_tokens, engine)
            except Exception:
                log.exception("sweeping the expired MCP tokens failed; it is tried again shortly")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), HUMAN_LINK_SWEEP_EVERY.total_seconds())

    def _app_attr(name: str) -> Any:
        return getattr(getattr(app_ref.get("app"), "state", None), name, None)

    def sync_vault() -> Vault | None:
        engine = app_state.get("engine")
        key = getattr(getattr(app_ref.get("app"), "state", None), "master_key", None)
        if engine is None or key is None:
            return None
        return Vault(key.key, SqliteRecordStore(engine))

    def sync_specs() -> dict[str, ConnectorSpec]:
        configured = getattr(getattr(app_ref.get("app"), "state", None), "connector_specs", None)
        if configured is not None:
            return dict(configured)
        return {
            cid: spec
            for cid, c in pull_connectors().items()
            if isinstance(spec := getattr(c, "spec", None), ConnectorSpec)
        }

    def panel_specs() -> dict[str, ConnectorSpec]:
        """The panel's declared connectors (``mia.panel_api.connections.connector_specs``)."""
        configured = _app_attr("connector_specs")
        if configured is not None:
            return dict(configured)
        return {cid: c.spec for cid, c in card_connectors(_app_attr("source_connectors")).items()}

    def _publish_after_delete(engine: Engine) -> None:
        """The panel's background publish after a project deletion, in a worker thread (P17.12)."""
        data = _app_attr("data_dir")
        if not isinstance(data, Path):
            return
        threading.Thread(
            target=refresh_after_delete,
            args=(data, engine, _app_attr("publisher")),
            name="mia-publish-after-delete",
            daemon=True,
        ).start()

    # P11.47: sync_status names the streams that never sync (binding wait, no-op stream) from these
    reader.configure_sources(sync_specs, pull_connectors)
    mcp_server = build_server(
        verifier,
        reader,
        audit,
        ga4,
        SyncRequestService(
            repo_sync,
            vault=sync_vault,
            specs=sync_specs,
            connectors=pull_connectors,
            publisher=publisher,
            # P16.21: the same clock as connection_test (``app.state.clock`` in tests), so a scenario's
            # requested pull is due on the scenario's day
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
        ),
        # P17.14: the Repos tab tools read the GitHub token from the vault and ask GitHub like the panel
        RepoToolService(repo_reader, vault=sync_vault, github=lambda: _app_attr("github_api")),
        # P17.27: the proposal tools use the service the panel's Actions page uses (``app.state.proposals``)
        # and keep the single-use review links of actions_review_link in state.sqlite
        ActionToolService(
            lambda: given if isinstance(given := _app_attr("proposals"), ProposalService) else proposals,
            reader,
            engine=lambda: app_state.get("engine"),
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
        ),
        ConnectionToolService(
            lambda: app_state.get("engine"),
            vault=sync_vault,
            connectors=lambda: card_connectors(_app_attr("source_connectors")),
            pulls_connectors=lambda: _app_attr("pulls_connectors") is True,
            recovery=lambda: recovery,
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
            # P17.03: connections_list / connection_get read what the panel's Connections page reads
            specs=panel_specs,
            published=lambda: published_of(_app_attr("read_service")),
        ),
        # P16.13: the setup wizard's steps without a secret, through the same loader the panel uses
        setup=SetupToolService(
            lambda: app_state.get("engine"),
            master_key=lambda: loaded.key if (loaded := _app_attr("master_key")) is not None else None,
            loader=lambda: loader if isinstance(loader := _app_attr("demo_loader"), DemoLoader) else None,
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
        ),
        # P17.01: the panel page of a human-only step; performs nothing
        human=HumanStepService(
            lambda: app_state.get("engine"),
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
        ),
        # P17.02: the panel's source cards, through the same mia.manage.sources.cards
        sources=SourceToolService(
            lambda: app_state.get("engine"),
            vault=sync_vault,
            connectors=lambda: card_connectors(_app_attr("source_connectors")),
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
        ),
        # P17.11: project_create / project_update, through the panel's mia.manage.projects
        projects=ProjectToolService(
            lambda: app_state.get("engine"),
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
            # P17.12: project_delete reads the same accounts and publishes without the project like the panel
            named_accounts=lambda: _app_attr("named_lake_accounts"),
            after_delete=lambda engine: _publish_after_delete(engine),
        ),
        # P17.17: the Unassigned page's list and assignment, through the panel's mia.manage.unassigned and
        # the same query worker (T-01)
        unassigned=UnassignedToolService(
            lambda: app_state.get("engine"),
            query_worker=lambda: getter() if callable(getter := _app_attr("query_worker")) else None,
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
        ),
        # P17.18: the Settings page's read and its safe changes, through the panel's mia.manage.settings
        settings=SettingsToolService(
            lambda: app_state.get("engine"),
            data_dir=lambda: _app_attr("data_dir"),
            master_key=lambda: _app_attr("master_key"),
            totp_enabled=lambda: None if (auth := _app_attr("panel_auth")) is None else auth.totp_enabled(),
            backup_schedule=backup_schedule,
        ),
        # P17.19: the Settings > Logs view and the MCP tab's recent calls, through mia.manage.audit
        audit_tools=AuditToolService(lambda: app_state.get("engine"), logs=lambda: log_buffer),
        # P24.03: the Activity page's stream and export, through mia.manage.activity
        activity_tools=ActivityToolService(lambda: app_state.get("engine"), vault=sync_vault),
        # P17.20: the Agents page's token list, revoke and bundle, through mia.manage.tokens
        # P17.21: mcp_token_create seals its request under a token reveal link (the vault)
        token_tools=TokenToolService(
            lambda: app_state.get("engine"),
            vault=sync_vault,
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
        ),
        # P17.22: the Agents page's OAuth section, through mia.manage.oauth_clients
        oauth_tools=OAuthToolService(lambda: app_state.get("engine")),
        # P17.28: mia doctor --json and mia backup (local) as a job of this, the writer, process;
        # P17.29: mia rebuild-warehouse (through the publisher) and mia compact under the refresh lock
        ops_tools=OpsToolService(
            lambda: app_state.get("engine"),
            data_dir=lambda: _app_attr("data_dir"),
            key_path=lambda: key_path,
            jobs=backup_jobs,
            backup_schedule=backup_schedule,
            maintenance=maintenance,
            publish=publisher.publish,
            lock=REFRESH_LOCK,
            vault=sync_vault,
        ),
        # P18.11: the memory read tools over the project memory store
        memory=MemoryToolService(
            lambda: app_state.get("engine"),
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
        ),
        # P18.13: the memory write tools through MemoryService, screening against every vault record
        memory_writes=MemoryWriteToolService(
            lambda: app_state.get("engine"),
            vault=sync_vault,
            clock=lambda: clock() if callable(clock := _app_attr("clock")) else datetime.now(UTC),
        ),
        # P16.09: requestState is sealed under a key derived from the master key, so it survives a restart
        state_key=lambda: loaded.key.material() if (loaded := _app_attr("master_key")) is not None else None,
        # P21.04: the setup principal's demo reads check the install's state on every call
        state_engine=lambda: app_state.get("engine"),
    )
    # P10.01: a 401 from /mcp names the RFC 9728 metadata once the public HTTPS URL is set.
    mcp_app = protect_mcp(mount_app(mcp_server), lambda: app_state.get("engine"))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # P10 review rx: the service holds the data folder's service lock (shared) from before the startup
        # upgrade until it has stopped, so `mia restore` (exclusive) is refused while it runs; a start
        # during a restore waits for the restore to finish.
        with contextlib.ExitStack() as held:
            await anyio.to_thread.run_sync(held.enter_context, service_lock(folder))
            async with serve(app):
                yield

    @asynccontextmanager
    async def serve(app: FastAPI) -> AsyncIterator[None]:
        # S-01: load the master key on startup; the key file is generated on first start. A missing,
        # unreadable or malformed key stops startup instead of running without a vault.
        app.state.master_key = load_master_key(key_path, state_file=state_path(data_dir))
        app.state.master_key_path = key_path  # P24.09: the doctor report of GET /api/system/doctor
        # P10.06: version check, pre-upgrade backup, lake format and migrations before the state opens; a
        # failed migration puts state.sqlite back and stops startup with the rollback instructions.
        app.state.upgrade = await anyio.to_thread.run_sync(prepare_startup, folder)
        # P14.29: a compose install never runs `mia init`; the writer creates the layout folders (0700)
        # so that `mia doctor` is clean on a fresh install and a missing folder means real damage.
        await anyio.to_thread.run_sync(ensure_layout, folder)
        # T-05: state.sqlite is created or upgraded to the head revision before serving; a database
        # written by a newer version stops startup (no downgrade).
        app.state.state_engine = open_state(state_path(data_dir))
        app_state["engine"] = app.state.state_engine
        if app.state.master_key.generated:
            # P2.03: the setup wizard offers the generated key file for a one-time download.
            mark_master_key_generated(app.state.state_engine, app.state.master_key.key.key_id)
        # S-06: the panel's password, sessions and TOTP; the login rate limit lives as long as the app.
        app.state.panel_auth = PanelAuth(
            app.state.state_engine, app.state.master_key.key, limiter=login_limiter
        )
        app.state.demo_loader = demo_loader
        app.state.demo_sandbox = sandbox  # P22.06: the demo ad connections' fake platforms
        app.state.approvals = approvals  # the panel's Actions page (P9.04) approves and executes through it
        app.state.proposals = proposals  # ... and reviews, undoes (a new proposal) and sets the guardrails
        # KARAR review r2: deleting a project reads the accounts its connections' credentials name (U-08)
        app.state.named_lake_accounts = named_lake_accounts(
            app.state.state_engine, credential, pull_connectors
        )
        # P2.09: the Settings page shows the newest records of this process (already redacted, S-01).
        log_buffer.install()
        stop = asyncio.Event()
        loop_task: asyncio.Task[None] | None = None
        backup_task: asyncio.Task[None] | None = None
        update_task: asyncio.Task[None] | None = None
        rebuild_task: asyncio.Task[None] | None = None
        publish_task: asyncio.Task[None] | None = None
        recheck_task: asyncio.Task[None] | None = None
        # Whether this process's scheduler pulls connectors: only then does a passed connection test plan
        # the first sync (P13.31).
        app.state.pulls_connectors = False
        if run_scheduler:
            # ADR-0004: the scheduler runs in this process. It runs only the kinds it has a handler for: the
            # repo syncs (P8.02: first clone, hourly fetch, removal of clones no project binds any more) and
            # the connections' pulls (P11.13: scheduled, "Sync now", backfill and gap fill; P11.14: backfill
            # queued on the first plan, daily gap scan), published by the warehouse publisher; the credential
            # is decrypted here, in the writer (T-01, U-06, U-08).
            # P14.06: the shipped sources that need no credential (ECB rates) are built-in connections,
            # added before the scheduler plans its first tick (also on an upgraded install). The planner and
            # the pull handler wait for ``builtin_pulls_on`` (P24.85): until the install holds a real source
            # the connection is neither planned nor pulled, so an empty or demo-only install calls no host.
            # The throwaway demo container (MIA_TRY=demo) gets none, like any demo install (P21 review r1).
            try:
                if ADD_BUILTINS and not try_demo():
                    ensure_builtin_connections(app.state.state_engine, pull_connectors())
            except Exception:
                log.exception("adding the built-in connections failed; the next start tries again")
            pulls = ConnectionPulls(app.state.state_engine, folder / "lake", credential, pull_connectors)
            handlers: dict[JobKind, Handler] = {
                JobKind.REPO_SYNC: repo_sync.handle,
                **pulls.handlers(),
                # P11.30 (V-08): daily compaction, retention and release of replaced files, under the
                # warehouse refresh lock; queued on the first tick and then once a day
                JobKind.LAKE_MAINTENANCE: _resets_publish_backoff(
                    maintenance_handler(
                        folder / "lake",
                        app.state.state_engine,
                        close_after_days=lambda: close_windows(pull_connectors().values()),
                        lock=REFRESH_LOCK,
                    )
                ),
            }
            app.state.pulls_connectors = JobKind.PULL in handlers
            max_concurrency, max_background = dispatch_limits(app.state.state_engine)
            repo_scheduler = Scheduler(
                JobQueue(app.state.state_engine),
                handlers,
                plans=planned_pulls(pulls),
                coverage=pulls,  # P11.14: the daily gap scan of each connection's own days
                held=pulls.held(),
                planners=[plan_repo_syncs],
                # P11.36: a connection's jobs follow its connector's dispatch policy; repo syncs keep theirs
                policy=dispatch_policy(pulls),
                max_concurrency=max_concurrency,
                max_background=max_background,
                only_handled=True,
                stopped=pulls.on_stopped,  # P11.39: a permanent error holds only the affected stream
                history_paused=pulls.history_paused(),  # P11.55: a paused history import's chunks wait
            )
            loop_task = asyncio.create_task(run_scheduler_loop(repo_scheduler, stop))
            # P11.66, P15.03: an auth_error connection whose last stop is a 401 or an optional 403 is tested
            # again with its saved credential (on start, then with backoff) and pulled again once it passes
            # P16.05: sync_status shows this loop's backoff and the pulls' 401 strikes
            recovery.backoff = RecheckBackoff()
            recovery.strikes = pulls.auth_strikes
            recheck_task = asyncio.create_task(
                recheck_auth_errors_loop(
                    app.state.state_engine,
                    credential,
                    pull_connectors,
                    pulls.build,
                    stop,
                    backoff=recovery.backoff,
                )
            )
            # P11.33: the pulls only mark the lake dirty; the publisher publishes the coalesced writes when
            # the pull queue is idle, at the latest after the cap, and after a "Sync now" once its pulls end
            publisher.held = pulls.held()
            publisher.history_paused = pulls.history_paused()
            publish_task = asyncio.create_task(publisher.run(app.state.state_engine, stop, PUBLISH_POLL))
            backup_task = asyncio.create_task(backup_loop(stop))
            update_task = asyncio.create_task(update_check_loop(app.state.state_engine, stop))
            if models_changed(app.state.state_engine):
                rebuild_task = asyncio.create_task(model_rebuild(app.state.state_engine))
        reconcile_task = asyncio.create_task(reconcile_loop(stop))
        sweep_task = asyncio.create_task(human_link_sweep_loop(app.state.state_engine, stop))
        try:
            # Host/Origin validation admits the configured public URL next to the loopback hosts.
            apply_public_url(mcp_server, public_url(app.state.state_engine))
            # A mounted app's own lifespan never runs: the MCP session manager runs here (ADR-0027).
            async with mcp_server.session_manager.run():
                # P21.02: once per start while setup is open, after a green /healthz, the client lines
                await announce_first_start(app, app.state.state_engine)
                yield
        finally:
            stop.set()
            with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(reconcile_task, SCHEDULER_STOP_WAIT)
            if loop_task is not None:
                # Jobs still running after the wait go back to the queue on the next start (T-02).
                with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                    await asyncio.wait_for(loop_task, SCHEDULER_STOP_WAIT)
            for task in (backup_task, update_task, rebuild_task, publish_task, recheck_task, sweep_task):
                if task is not None:
                    with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                        await asyncio.wait_for(task, SCHEDULER_STOP_WAIT)
            log_buffer.uninstall()
            demo_loader.join()  # a demo load started by the wizard finishes before the state closes
            app_state.pop("engine", None)
            running = workers.pop("query", None)
            if running is not None:
                running.stop()
            app.state.state_engine.dispose()

    # No /docs, /redoc or /openapi.json at runtime: the OpenAPI document is generated into the repo instead
    # (mia.panel_api.openapi) and feeds the panel's TypeScript client.
    app = FastAPI(
        title="MIA", version=__version__, lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None
    )
    app_ref["app"] = app
    app.state.mcp_server = mcp_server
    # "Sync now" asks the publisher for a publish; a project deletion publishes through it (P11.33)
    app.state.publisher = publisher
    app.state.ga4_query = ga4  # source_query_ga4 publishes its answer through the same publisher
    # P2.07: the panel's fixed warehouse reads (Unassigned) go through the same query worker (T-01).
    app.state.query_worker = worker
    # P2.08: the Data page reads through the MCP read service: the same compiler and sandbox (S-02, U-09).
    app.state.read_service = reader
    app.state.auth_recovery = recovery  # P16.05: the panel's Test records its outcome for sync_status
    app.state.repo_sync = repo_sync
    # P2.09: the Settings page (backups folder, about, logs).
    app.state.data_dir = folder
    app.state.log_buffer = log_buffer
    app.state.backup_schedule = backup_schedule  # P24.39
    app.state.backup_jobs = backup_jobs
    # U-08: a rejected request body is described, never echoed (a credential sent in a wrong shape).
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(KeyMismatchError, key_mismatch_error)  # P24.98
    # S-06/S-09: behind the TLS reverse proxy the login rate limit keys on the forwarded client address, and
    # only when the direct peer is a configured trusted proxy (P2.15).
    trust_proxies(app, proxies)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    # The MCP app is routed for the exact path /mcp only (no /mcp/mcp, no /mcp/ redirect; ADR-0027 amendment):
    # its bearer middleware wraps only the MCP route, and routes added later and unknown paths stay FastAPI's.
    app.include_router(panel_router)
    # P10.01: the OAuth 2.1 authorization server (metadata, /oauth/authorize, /oauth/token, opt-in DCR);
    # clients come from the lookup in app.state.oauth_clients (P10.02: CIMD through the restricted fetcher,
    # then the clients registered in the panel or through DCR).
    app.state.oauth_clients = client_lookup(lambda: app_state.get("engine"))
    app.include_router(oauth_router)
    app.router.routes.append(Route(MCP_PATH, endpoint=mcp_app))
    spa = panel_dir if panel_dir is not None else configured_panel_dir()
    # P16.11: the single-use credential page's public shell (the SPA's index.html, never the form)
    app.state.panel_dir = spa
    app.include_router(connect_shell_router)
    # P16.22: the single-use confirm page's public shell (the SPA's index.html, never the request)
    app.include_router(confirm_shell_router)
    # P17.21: the single-use token reveal page's public shell (the SPA's index.html, never the request)
    app.include_router(reveal_shell_router)
    # P17.27: the single-use action review page's public shell (the SPA's index.html, never the action)
    app.include_router(review_shell_router)
    # P16.15: the single-use admin setup page's public shell (the SPA's index.html, never the link's state)
    app.include_router(admin_setup_shell_router)
    if spa is not None:
        mount_spa(app, spa)  # last: the SPA only sees what no route above matched
    return app
