# SPDX-License-Identifier: AGPL-3.0-only

"""The Settings page's shared logic (P2.09, P17.18, R-MCP): one code path for the panel and MCP.

- ``settings_state`` is the body of ``GET /api/settings`` (``getSettings``) and of ``settings_get``: the
  public URL with the read-only local address (``MIA_LOCAL_URL``, P20.03), backups, retention, security
  (TOTP, the master key and the ``mia rotate-key`` command), the update check and "about". No secret and no
  key material: only the key id, where the key comes from and the rotation state (U-08, S-01).
- ``public_url_settings``, ``backup_settings``, ``retention_settings`` and ``update_check_settings`` are the
  answers of the four ``PUT /api/settings/*`` routes after their change.
- ``classify_change`` sorts a change ``settings_set`` was asked for: what it may apply at once (a higher
  backup keep, a longer deep mode retention, the update check off) and what only the human changes on the
  Settings page (a public URL change: the OAuth audience, S-09; the update check on: an outbound call, U-05;
  a lower backup keep or a shorter retention: irreversible deletions; a compaction change: a lake rewrite).

The models keep their names; P24.39 added the backups' ``schedule`` and ``next_after``. P24.41 added
``outbound``: the hosts MIA may call, per source (the U-05 allowlist), with each source's newest finished pull
and its connections whose newest egress refusal has no later done pull. Jobs are recorded, not requests: no
call log and no count beyond the connections (U-01).
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from resource import RLIM_INFINITY
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Engine, func, select

from mia import __version__
from mia.backup import DAILY_BACKUP_INTERVAL, local_backups
from mia.connectors.base.errors import EGRESS
from mia.connectors.base.releases import UPDATE_EGRESS
from mia.connectors.base.spec import ConnectorSpec
from mia.mcp.tokens import endpoint_url, local_origin
from mia.runtime import open_file_limit
from mia.state import SqliteRecordStore
from mia.state.builtin import builtin_pulls_on
from mia.state.demo import demo_connections
from mia.state.generations import GenerationStore
from mia.state.migrations import current_revision
from mia.state.schema import connections, jobs
from mia.state.settings import (
    LAST_UPGRADE_KEY,
    MAX_BACKUP_KEEP,
    UPDATE_LATEST_KEY,
    backup_keep,
    compaction_enabled,
    deep_mode_retention_months,
    get_setting,
    normalize_public_url,
    public_url,
    raise_backup_keep,
    raise_deep_mode_retention_months,
    set_update_check_enabled,
    update_check_enabled,
)
from mia.state.setup import MODE_KEY
from mia.upgrade import LAKE_FORMAT_VERSION, lake_format
from mia.vault.master import LoadedMasterKey, MasterKeySource

__all__ = [
    "BACKUPS_DIR",
    "HUMAN_STEP",
    "MAX_DEEP_MODE_MONTHS",
    "AboutInfo",
    "BackupFile",
    "BackupSchedule",
    "BackupSettings",
    "MasterKeyInfo",
    "OutboundRefusal",
    "OutboundSource",
    "PublicUrlSettings",
    "RetentionSettings",
    "SecuritySettings",
    "SettingChange",
    "SettingName",
    "SettingsState",
    "UpdateCheckSettings",
    "apply_safe",
    "backup_settings",
    "classify_change",
    "outbound_sources",
    "public_url_settings",
    "retention_settings",
    "settings_state",
    "update_check_settings",
]

LICENSE: Final = "AGPL-3.0-only"
BACKUPS_DIR: Final = "backups"
MAX_BACKUP_FILES: Final = 200
MAX_DEEP_MODE_MONTHS: Final = 120
RotationState = Literal["ready", "rotating", "restart_required", "environment"]
BackupSchedule = Literal["daily", "off"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PublicUrlSettings(_Body):
    public_url: str | None
    """``https://host[:port]``; ``None``: local use only."""
    mcp_endpoint: str
    """The MCP address agents use: ``<public URL>/mcp``, else the loopback address."""
    local_url: str
    """The panel and ``/mcp`` on this server's loopback interface (``MIA_LOCAL_URL``, P20.03): set by the
    environment, never writable in the panel or over MCP."""


class BackupFile(_Body):
    name: str
    size_bytes: int
    modified_at: str


class BackupSettings(_Body):
    keep: int
    """Daily local backups kept in ``<data dir>/backups``."""
    max_keep: int
    directory: str
    files: list[BackupFile]
    """The files in the backup folder, newest first."""
    schedule: BackupSchedule
    """``daily``: the service takes a local backup when it starts and then once the newest is a day old,
    checked every hour (``daily_backup``, P10.05); ``off``: this process runs no scheduler
    (``create_app(scheduler=False)``) and takes no automatic backup (P24.39)."""
    next_after: str | None
    """The newest local backup's time plus the daily interval (UTC ``Z``): the next automatic backup runs at
    the first hourly check after it. ``None`` with no backup yet (the next check takes one) or with the
    schedule off."""


class RetentionSettings(_Body):
    deep_mode_months: int
    """Deep mode Firebase events older than this many whole months are deleted (logged, V-01 exception)."""
    max_deep_mode_months: int
    compaction: bool
    """Closed months of the lake are merged into one file per month (V-08)."""


class MasterKeyInfo(_Body):
    key_id: str
    source: Literal["file", "generated", "environment"]
    path: str | None
    rotation: RotationState
    """``ready``; ``rotating``: a rotation started and has not finished; ``restart_required``: the key was
    rotated and this service still holds the old one; ``environment``: a key from ``MIA_MASTER_KEY`` cannot
    be rotated in place."""
    rotate_command: str | None
    """The command that rotates the key inside the container; ``None`` when it cannot be rotated."""


class SecuritySettings(_Body):
    totp_enabled: bool
    master_key: MasterKeyInfo


class UpdateCheckSettings(_Body):
    enabled: bool
    latest_version: str | None = None
    """The newest release the last check saw (P10.06); ``None`` before the first answer."""
    newer: bool | None = None
    """Whether that release is newer than this version."""
    release_url: str | None = None
    checked_at: str | None = None
    error: str | None = None
    """Why the last check got no answer."""


class AboutInfo(_Body):
    name: str
    version: str
    license: str
    data_dir: str
    state_revision: str | None
    generation: int | None
    published_at: str | None
    lake_format_version: int
    last_upgrade: str | None = None
    """The last version change at startup (P10.06): ``<from> -> <to>`` and the pre-upgrade backup's name."""
    open_file_limit: int | None = None
    """The service's soft ``nofile`` limit (P11.29); ``None`` when unlimited."""
    open_file_warning: str | None = None
    """Set when the hard ``nofile`` limit is below 65,536: a lake of many pull files may not open."""


class OutboundRefusal(_Body):
    connection_id: str
    at: str
    """When the refused pull ended (UTC ``Z``)."""


OffReason = Literal["demo", "not_added", "no_active_connection", "no_source_yet", "switched_off"]
"""Why an outbound row is off (P24.55). ``no_source_yet``: a built-in source waits for the install's first
real source (P24.85); ``demo``: only the demo's data is here (a built-in source then waits too)."""


class OutboundSource(_Body):
    source: str
    """The connector id; ``update_check`` for MIA's own release check."""
    display_name: str
    hosts: list[str]
    """The source's egress allowlist, sorted: every call of the source goes to one of these hosts (U-05)."""
    connections: int
    """The source's connections (``0`` for the update check)."""
    last_pull_finished_at: str | None
    """The newest done pull, backfill or gap fill of any of its connections (UTC ``Z``); for the update
    check the last check's time. ``None``: none yet. MIA records jobs, not single requests."""
    on: bool
    """At least one connection outside the demo set is active; for the update check, whether the check is
    on. A demo connection never leaves the process, so a source with only demo connections is off."""
    off_reason: OffReason | None = None
    """Why the row is off (P24.55); ``None`` when on. ``demo``: demo data only (on a demo install the ECB
    rates too: the demo uses sample rates); ``no_source_yet``: the built-in ECB pull waits until the
    install's first real source is connected (P24.85); ``not_added``: the built-in ECB connection is not
    added yet (the scheduler adds it at start); ``no_active_connection``: none of its connections is active;
    ``switched_off``: the update check is off in Settings, General."""
    refused: list[OutboundRefusal]
    """Connections whose newest pull that failed because a host was not allowed (``error_kind`` ``egress``)
    has no later done pull."""
    host_reasons: dict[str, str] = {}
    """Why each wildcard (``*.``) host is allowed (P24.62, U-05), from the connector's ``egress_reasons``
    unchanged; an exact host has no entry. ``{}`` for the update check."""


class SettingsState(_Body):
    public_url: PublicUrlSettings
    backups: BackupSettings
    retention: RetentionSettings
    security: SecuritySettings
    update_check: UpdateCheckSettings
    about: AboutInfo
    outbound: list[OutboundSource]


# --- reads -----------------------------------------------------------------------------------------------


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _backups(folder: Path) -> list[BackupFile]:
    directory = folder / BACKUPS_DIR
    if not directory.is_dir():
        return []
    found: list[BackupFile] = []
    for entry in directory.iterdir():
        if entry.name.startswith(".") or entry.is_symlink() or not entry.is_file():
            continue
        info = entry.stat()
        found.append(
            BackupFile(
                name=entry.name,
                size_bytes=info.st_size,
                modified_at=_iso(datetime.fromtimestamp(info.st_mtime, UTC)),
            )
        )
    found.sort(key=lambda f: (f.modified_at, f.name), reverse=True)
    return found[:MAX_BACKUP_FILES]


def _master_key(engine: Engine, loaded: LoadedMasterKey, folder: Path) -> MasterKeyInfo:
    key_id = loaded.key.key_id
    path = loaded.path
    command: str | None = None
    if loaded.source is MasterKeySource.ENVIRONMENT or path is None:
        rotation: RotationState = "environment"
    else:
        fence = SqliteRecordStore(engine).fence()
        if fence is not None and fence.rotating_to is not None:
            rotation = "rotating"
        elif fence is not None and fence.active_key_id != key_id:
            rotation = "restart_required"
        else:
            rotation = "ready"
        command = "docker exec mia mia rotate-key --keep-old-key"
        if not os.access(path.parent, os.W_OK):
            # A read-only folder (a mounted Docker secret): stage the new key on the data volume instead.
            command += f" --new-key-file {folder / 'mia_master_key.new'}"
    return MasterKeyInfo(
        key_id=key_id,
        source=loaded.source.value,
        path=None if path is None else str(path),
        rotation=rotation,
        rotate_command=command,
    )


def public_url_settings(engine: Engine) -> PublicUrlSettings:
    """The answer of ``PUT /api/settings/public-url`` and the ``public_url`` part of the page."""
    configured = public_url(engine)
    return PublicUrlSettings(
        public_url=configured, mcp_endpoint=endpoint_url(configured), local_url=local_origin()
    )


def _next_after(folder: Path, schedule: BackupSchedule) -> str | None:
    if schedule == "off":
        return None
    newest = local_backups(folder)
    if not newest:
        return None
    return _iso(datetime.fromtimestamp(newest[0].stat().st_mtime, UTC) + DAILY_BACKUP_INTERVAL)


def backup_settings(engine: Engine, folder: Path, *, schedule: BackupSchedule) -> BackupSettings:
    """The answer of ``PUT /api/settings/backups`` and the ``backups`` part of the page; ``schedule`` is
    whether this process runs the daily backup (``app.state.backup_schedule``)."""
    return BackupSettings(
        keep=backup_keep(engine),
        max_keep=MAX_BACKUP_KEEP,
        directory=str(folder / BACKUPS_DIR),
        files=_backups(folder),
        schedule=schedule,
        next_after=_next_after(folder, schedule),
    )


def retention_settings(engine: Engine) -> RetentionSettings:
    """The answer of ``PUT /api/settings/retention`` and the ``retention`` part of the page."""
    return RetentionSettings(
        deep_mode_months=deep_mode_retention_months(engine),
        max_deep_mode_months=MAX_DEEP_MODE_MONTHS,
        compaction=compaction_enabled(engine),
    )


def update_check_settings(engine: Engine) -> UpdateCheckSettings:
    """The answer of ``PUT /api/settings/update-check`` and the ``update_check`` part of the page."""
    latest = get_setting(engine, UPDATE_LATEST_KEY)
    info = latest if isinstance(latest, dict) else {}

    def text(key: str) -> str | None:
        value = info.get(key)
        return value if isinstance(value, str) and value else None

    newer = info.get("newer")
    return UpdateCheckSettings(
        enabled=update_check_enabled(engine),
        latest_version=text("version"),
        newer=newer if isinstance(newer, bool) else None,
        release_url=text("url"),
        checked_at=text("checked_at"),
        error=text("error"),
    )


BUILTIN_SOURCES: Final[dict[str, str]] = {"ecb_fx": "ECB exchange rates (built-in)"}
"""Sources listed even without a connection, under the panel's name."""
UPDATE_CHECK_SOURCE: Final = "update_check"
PULL_KINDS: Final = ("pull", "backfill", "gap_fill")


def _shipped_specs() -> Mapping[str, ConnectorSpec]:
    from mia.connectors.registry import CONNECTORS  # the connectors load lazily

    out: dict[str, ConnectorSpec] = {}
    for factory in CONNECTORS:
        spec = getattr(factory(), "spec", None)
        if isinstance(spec, ConnectorSpec):
            out[spec.id] = spec
    return out


def _job_time(value: str) -> str:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    return _iso(moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC))


def outbound_sources(
    engine: Engine, *, specs: Mapping[str, ConnectorSpec] | None = None
) -> list[OutboundSource]:
    """Every source that may call out, with its allowed hosts (P24.41, U-05): one row per shipped source with
    at least one connection, the built-in ECB exchange rates and the update check, in the registry's order."""
    shipped = _shipped_specs() if specs is None else specs
    demo_install = get_setting(engine, MODE_KEY) == "demo"
    demo = demo_connections(engine)
    real_source = builtin_pulls_on(engine)
    with engine.connect() as conn:
        rows = conn.execute(
            select(connections.c.connection_id, connections.c.source, connections.c.status)
        ).all()
        last_done = {
            r.source_id: r.finished
            for r in conn.execute(
                select(jobs.c.source_id, func.max(jobs.c.finished_at).label("finished"))
                .where(jobs.c.status == "done", jobs.c.kind.in_(PULL_KINDS), jobs.c.finished_at.is_not(None))
                .group_by(jobs.c.source_id)
            ).all()
        }
        last_refused = {
            r.source_id: r.finished
            for r in conn.execute(
                select(jobs.c.source_id, func.max(jobs.c.finished_at).label("finished"))
                .where(
                    jobs.c.status == "failed",
                    jobs.c.error_kind == EGRESS,
                    jobs.c.kind.in_(PULL_KINDS),
                    jobs.c.finished_at.is_not(None),
                )
                .group_by(jobs.c.source_id)
            ).all()
        }
    out: list[OutboundSource] = []
    for source, spec in shipped.items():
        mine = sorted(r.connection_id for r in rows if r.source == source)
        if not mine and source not in BUILTIN_SOURCES:
            continue
        finished = [last_done[c] for c in mine if c in last_done]
        refused = [
            OutboundRefusal(connection_id=c, at=_job_time(last_refused[c]))
            for c in mine
            if c in last_refused and (c not in last_done or last_done[c] < last_refused[c])
        ]
        reason: OffReason | None = None
        if source in BUILTIN_SOURCES and not real_source:
            # P24.85: the built-in pull waits for the first real source, whether or not its connection exists
            reason = "demo" if demo_install else "no_source_yet"
        elif not mine:
            reason = "demo" if demo_install else "not_added"  # only a built-in source has a row without one
        elif all(c in demo for c in mine):
            reason = "demo"  # demo connections never leave the process
        elif not any(
            r.status == "active" and r.connection_id not in demo for r in rows if r.source == source
        ):
            reason = "no_active_connection"
        out.append(
            OutboundSource(
                source=source,
                display_name=BUILTIN_SOURCES.get(source, spec.display_name),
                hosts=sorted(spec.egress_domains),
                connections=len(mine),
                last_pull_finished_at=_job_time(max(finished)) if finished else None,
                on=reason is None,
                off_reason=reason,
                refused=refused,
                host_reasons=dict(spec.egress_reasons),
            )
        )
    check = update_check_settings(engine)
    out.append(
        OutboundSource(
            source=UPDATE_CHECK_SOURCE,
            display_name="Update check",
            hosts=sorted(UPDATE_EGRESS),
            connections=0,
            last_pull_finished_at=check.checked_at,
            on=check.enabled,
            off_reason=None if check.enabled else "switched_off",
            refused=[],
            host_reasons={},
        )
    )
    return out


def _last_upgrade(engine: Engine) -> str | None:
    last = get_setting(engine, LAST_UPGRADE_KEY)
    if not isinstance(last, dict):
        return None
    text = f"{last.get('from') or 'unknown'} -> {last.get('to')} at {last.get('at')}"
    return f"{text}, pre-upgrade backup {last['backup']}" if last.get("backup") else text


def settings_state(
    engine: Engine,
    folder: Path,
    *,
    totp_enabled: bool,
    loaded: LoadedMasterKey,
    backup_schedule: BackupSchedule,
) -> SettingsState:
    """``GET /api/settings`` (``getSettings``) and ``settings_get``: every setting, no key material."""
    generation = GenerationStore(engine).current()
    nofile = open_file_limit()
    return SettingsState(
        public_url=public_url_settings(engine),
        backups=backup_settings(engine, folder, schedule=backup_schedule),
        retention=retention_settings(engine),
        security=SecuritySettings(totp_enabled=totp_enabled, master_key=_master_key(engine, loaded, folder)),
        update_check=update_check_settings(engine),
        about=AboutInfo(
            name="MIA",
            version=__version__,
            license=LICENSE,
            data_dir=str(folder),
            state_revision=current_revision(engine),
            generation=None if generation is None else generation.n,
            published_at=None if generation is None else _iso(generation.published_at),
            lake_format_version=lake_format(folder / "lake") or LAKE_FORMAT_VERSION,
            last_upgrade=_last_upgrade(engine),
            open_file_limit=None if nofile.soft == RLIM_INFINITY else nofile.soft,
            open_file_warning=nofile.warning,
        ),
        outbound=outbound_sources(engine),
    )


# --- the agent's changes (P17.18) ------------------------------------------------------------------------

SettingName = Literal["public_url", "backups_keep", "deep_mode_months", "compaction", "update_check"]
HUMAN_STEP: Final[dict[str, str]] = {
    "public_url": "settings",
    "update_check": "settings",
    "backups_keep": "backups",
    "deep_mode_months": "backups",
    "compaction": "backups",
}
"""The ``human_step_link`` step whose page holds each setting."""


@dataclass(frozen=True)
class SettingChange:
    """One asked change: ``apply`` (safe, applied at once), ``same`` (nothing to do) or ``human``."""

    setting: SettingName
    outcome: Literal["apply", "same", "human"]
    reason: str


def classify_change(
    engine: Engine,
    *,
    public_url_value: str | None = None,
    backups_keep: int | None = None,
    deep_mode_months: int | None = None,
    compaction: bool | None = None,
    update_check: bool | None = None,
) -> list[SettingChange]:
    """Sort the asked changes; ``None`` means not asked. ``public_url_value`` ``""`` asks to clear it.

    Raises ``SettingError`` for a malformed public URL (the panel's text); nothing is changed here."""
    changes: list[SettingChange] = []
    if public_url_value is not None:
        wanted = normalize_public_url(public_url_value.strip()) if public_url_value.strip() else None
        if wanted == public_url(engine):
            changes.append(SettingChange("public_url", "same", "already set to this value"))
        else:
            changes.append(
                SettingChange(
                    "public_url",
                    "human",
                    "the public URL is the OAuth audience and the address remote agents reach (S-03, S-09)",
                )
            )
    if backups_keep is not None:
        current = backup_keep(engine)
        changes.append(
            SettingChange("backups_keep", "same", "already kept")
            if backups_keep == current
            else SettingChange("backups_keep", "apply", "keeping more backups deletes nothing")
            if backups_keep > current
            else SettingChange("backups_keep", "human", "keeping fewer backups deletes the oldest ones")
        )
    if deep_mode_months is not None:
        current = deep_mode_retention_months(engine)
        changes.append(
            SettingChange("deep_mode_months", "same", "already kept")
            if deep_mode_months == current
            else SettingChange("deep_mode_months", "apply", "a longer retention deletes nothing")
            if deep_mode_months > current
            else SettingChange(
                "deep_mode_months", "human", "a shorter retention deletes older deep mode events for good"
            )
        )
    if compaction is not None:
        changes.append(
            SettingChange("compaction", "same", "already set")
            if compaction == compaction_enabled(engine)
            else SettingChange(
                "compaction", "human", "compaction changes how the lake's closed months are stored"
            )
        )
    if update_check is not None:
        current_check = update_check_enabled(engine)
        changes.append(
            SettingChange("update_check", "same", "already set")
            if update_check == current_check
            else SettingChange(
                "update_check", "apply", "turning the update check off removes an outbound call"
            )
            if not update_check
            else SettingChange(
                "update_check", "human", "turning the update check on adds an outbound call (U-05)"
            )
        )
    return changes


def apply_safe(
    engine: Engine,
    changes: list[SettingChange],
    *,
    backups_keep: int | None = None,
    deep_mode_months: int | None = None,
) -> list[SettingChange]:
    """Apply the ``apply`` changes of ``classify_change`` with the panel's setters; nothing else.

    A raise is checked again as it is written (P17 review r1): when the human changed the setting meanwhile,
    a value that is no longer a raise is not written and its change comes back as ``same`` or ``human``.
    Returns the changes as they ended."""
    done: list[SettingChange] = []
    for change in changes:
        if change.outcome != "apply":
            done.append(change)
            continue
        if change.setting == "backups_keep" and backups_keep is not None:
            kept = raise_backup_keep(engine, backups_keep)
            change = _raced(change, kept, backups_keep, "keeping fewer backups deletes the oldest ones")
        elif change.setting == "deep_mode_months" and deep_mode_months is not None:
            months = raise_deep_mode_retention_months(engine, deep_mode_months)
            change = _raced(
                change,
                months,
                deep_mode_months,
                "a shorter retention deletes older deep mode events for good",
            )
        elif change.setting == "update_check":
            set_update_check_enabled(engine, False)
        done.append(change)
    return done


def _raced(change: SettingChange, result: tuple[int, bool], wanted: int, lower: str) -> SettingChange:
    """``change`` after its conditional write: applied, or what the human's meanwhile value made it."""
    stored, written = result
    if written:
        return change
    if stored == wanted:
        return SettingChange(change.setting, "same", "already kept (changed meanwhile)")
    return SettingChange(change.setting, "human", f"changed meanwhile; {lower}")
