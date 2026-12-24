# SPDX-License-Identifier: AGPL-3.0-only

"""The ``mia`` command line, run inside the container: ``docker exec mia mia <command>``.

Commands: ``init`` and ``doctor`` (P1.14), ``rotate-key`` (P1.02), ``rebuild-warehouse`` (P1.06: builds
``mia.duckdb`` from the raw lake from scratch, with the catalog in ``meta.datasets``/``meta.columns`` since
P1.07 and the project model of ``state.sqlite`` since P1.08) and ``dev record`` (P1.12, a developer tool
that records a redacted connector fixture). ``dev live-check`` (P12.02, R-01) pulls one short window per
connector from the real API with the maintainer's credential, stores nothing and writes the
``connector-health`` report (JSON and Markdown) with the ``docs/deprecations.yaml`` dates
(``mia.connectors.livecheck``). ``dev site-reference`` (P12.05) writes the generated pages of the getmia.dev
site (data dictionary, MCP tool reference, source guides, client snippets; ``mia.sitegen``); ``--check``
only compares and exits 1 on drift; both exit 1 when the MCP tool reference misses a registered tool
(P16.24). ``dev instructions`` (P16.17) prints the MCP server instructions rendered from
``mia/mcp/instructions.md.j2``; ``--write`` refreshes the committed ``instructions.md`` snapshot and
``--check`` exits 1 when it is out of date. ``demo`` (P1.13) writes the synthetic demo world into the lake
and the project model, plus the seeded known-truths file. ``reset-password`` (P12.16, R-22) sets a new panel
admin password from inside the container (``docker exec -it mia mia reset-password``): it prompts twice
without echo, applies the panel's password policy, revokes every panel session and leaves TOTP as it was.
``backup`` (P10.05) takes a generation-boundary backup: without ``--out`` a local one in ``<data
dir>/backups`` (the newest ``backup.keep`` are kept), ``--out FILE`` a full archive with the lake, ``--out
DIR`` an incremental lake copy plus an archive in that folder; ``restore`` checks a backup and restores it,
rebuilding the warehouse when the generation is unusable (``mia.backup``). ``compact`` (P1.15) merges the
files of closed lake months into one file per month; ``--versions`` also drops never-visible versions.
``mcp-token create|list|revoke`` (P3.02) manages MCP bearer tokens like the panel MCP tab: ``create`` prints
the token and the client snippets once, only the hash is stored; ``--expires-in-days 7|30|90|365`` gives it an
end (P24.42, default never). ``setup-token`` (P16.14) prints the one live
setup token on stdout only. ``agent-header`` (P21.03, ADR-0058) is the client's header helper
(``docker exec mia agent-header``): one JSON object ``{"Authorization": "Bearer <token>"}`` with a new
12-hour token on stdout, errors only on stderr (exit 1: setup complete and no agent approved; exit 2: no data
folder yet). ``mcp-calls`` (P3.12) prints the recent MCP
calls of the audit (``mcp_calls``) like the panel MCP tab, newest first. ``mcp-stdio`` (P3.13) is the stdio
bridge to the MCP endpoint for stdio-only clients (token from ``MIA_MCP_TOKEN``, ``docker exec -i``), and
``mcp-bundle`` writes the ``.mcpb`` package for Claude Desktop. ``purge --user-key`` (P7.09) erases one
person's records from the lake, the warehouse, the generations, caches, logs and the MCP audit, following
the identity links, and keeps the ids on the suppression list (``mia.lake.erasure``); ``--user-key -`` reads
the key from stdin so it stays out of the shell history; the output holds counts only. ``memory export
--project <id> --out <file.zip>`` (P19.06) writes one project's memory as an Obsidian vault in a deterministic
zip (``mia.memory.export``, the same files as the panel download and ``memory_export``). Output names key ids
and paths only, never key material or a credential value.
"""

import argparse
import asyncio
import getpass
import json
import os
import shlex
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final

from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError

from mia import sitegen
from mia.backup import BackupError, check_backup, create_backup, prune_local, restore_backup
from mia.connectors.base import ConnectorError, Transport
from mia.connectors.base.readonly import skipped_streams
from mia.connectors.base.recorder import RecordingRefused, account_fixture, record
from mia.connectors.livecheck import (
    LiveResult,
    choose,
    default_window,
    health_report,
    healthy,
    live_check_factory,
    load_deprecations,
    render_markdown,
)
from mia.connectors.registry import CONNECTORS, ConnectorFactory, connector_by_id
from mia.datadir import WAREHOUSE_FILE, init_data_dir
from mia.demo.generator import DemoConflictError, DemoResult, write_demo
from mia.demo.identity import DEFAULT_SEED, STORY_PROJECT_ID
from mia.demo.questions import starter_questions
from mia.demo.window import DemoWindowError, parse_end
from mia.doctor import run_doctor
from mia.lake import LakeWriteError
from mia.lake.barrier import BarrierTimeoutError, ServiceRunningError, building, offline
from mia.lake.compaction import release_replaced
from mia.lake.erasure import purge_user
from mia.manage.ops import compact_lake
from mia.manage.ops import version_rules as version_rules  # re-exported: `mia compact` and tests use it
from mia.manage.setup import fix_demo_seed, fix_demo_window
from mia.manage.tokens import EXPIRY_DAYS, expiry_ttl
from mia.mcp import bridge
from mia.mcp.audit import RECENT_DEFAULT, RECENT_MAX, AuditLog
from mia.mcp.mcpb import build_mcpb
from mia.mcp.tokens import SCOPES as TOKEN_SCOPES
from mia.mcp.tokens import (
    TOKEN_PRESETS,
    HelperRefusedError,
    SetupTokenStore,
    TokenError,
    TokenStore,
    client_snippets,
    endpoint_url,
    issue_helper_token,
    preset_scopes,
)
from mia.memory.export import vault, vault_zip
from mia.memory.store import MemoryStore
from mia.panel_api.security import AuthError, reset_admin_password
from mia.state import MigrationError, SqliteRecordStore, data_dir, open_state, state_path
from mia.state.action_log import applied_changes
from mia.state.generations import GenerationStore
from mia.state.live_reads import live_reads
from mia.state.projects import ProjectModelError, ProjectStore
from mia.state.schema import panel_admin
from mia.state.settings import backup_keep, public_url
from mia.state.setup import mark_master_key_generated
from mia.vault import MasterKeyError, RecordStore, VaultError, master_key_path
from mia.vault.rotate import rotate_key
from mia.warehouse.catalog import CatalogError, catalog_dir, load_catalog
from mia.warehouse.generations import publish_warehouse
from mia.warehouse.graph import GraphError, load_models, models_dir
from mia.warehouse.raw import WarehouseBusyError, lake_files_in_use, rebuild_warehouse


def _open_record_store(data_dir: str | None) -> RecordStore:
    """The vault records in ``<data dir>/state.sqlite`` (upgraded to the head revision first)."""
    return SqliteRecordStore(open_state(state_path(Path(data_dir) if data_dir else None)))


# Commands of the skeleton whose engine is not in this build yet: command -> the task that delivers it.
NOT_BUILT: dict[str, str] = {}
EXIT_NOT_BUILT = 3


def _folder(args: argparse.Namespace) -> Path:
    return Path(args.data_dir) if args.data_dir else data_dir()


KEY_FILE_HELP = (
    "master key file (default: $MIA_MASTER_KEY_PATH, else /run/secrets/mia_master_key when present, "
    "else /keys/mia_master_key)"
)


def _key_path(args: argparse.Namespace) -> Path:
    return Path(args.key_file) if args.key_file else master_key_path()


def _init(args: argparse.Namespace) -> int:
    result = init_data_dir(_folder(args), _key_path(args))
    print(f"data folder: {result.data_dir}")
    print(f"folders created: {', '.join(result.created) if result.created else 'none (already present)'}")
    master = result.master_key
    where = master.path if master.path is not None else "MIA_MASTER_KEY environment variable"
    print(f"master key: {master.key.key_id} ({master.source.value}, {master.location.value} {where})")
    if master.generated:
        print("a new master key was generated: back up the key file now, it is needed to open any backup")
    print(f"state.sqlite: revision {result.state_revision}")
    return 0


def _doctor(args: argparse.Namespace) -> int:
    report = run_doctor(_folder(args), _key_path(args))
    print(report.json() if args.json else report.text())
    return 1 if report.failed else 0


def _not_built(command: str) -> int:
    print(
        f"mia {command}: not available in this build yet (arrives with {NOT_BUILT[command]})", file=sys.stderr
    )
    return EXIT_NOT_BUILT


def _utcnow() -> datetime:
    """The CLI's clock (tests replace it)."""
    return datetime.now(UTC)


def _demo(args: argparse.Namespace) -> int:
    now = _utcnow()
    try:
        end = None if args.end is None else parse_end(args.end, now.date())
    except DemoWindowError as exc:
        print(f"mia demo: {exc}", file=sys.stderr)
        return 2
    folder = _folder(args)
    engine = open_state(state_path(folder))
    try:
        try:
            _, last = fix_demo_window(engine, end, now, folder)
            seed = fix_demo_seed(engine, args.seed, folder)  # P22 review r1: kept for the panel and sandbox
        except DemoWindowError as exc:
            print(f"mia demo: {exc}", file=sys.stderr)
            return 2
        try:
            result = write_demo(folder, ProjectStore(engine), seed=seed, end=last, clock=lambda: now)
        except DemoConflictError as exc:
            print(f"mia demo: {exc}", file=sys.stderr)
            return 2
    finally:
        engine.dispose()
    for line in demo_report(result):
        print(line)
    return 0


_NEEDS: Final = {"all_projects": "all-projects token", "project": "project token"}


def demo_report(result: DemoResult) -> list[str]:
    """What ``mia demo`` prints (P22.08, demo-story §4): what was loaded, the window and what to ask."""
    lines = [
        f"MIA demo: synthetic data for {len(result.projects)} apps (iOS + Android), {result.window_start} to "
        f"{result.window_end} (UTC), seed {result.seed}"
    ]
    width = max((len(p.name) for p in result.projects), default=0) + 2
    repo = result.repository
    local_copy = repo is not None and repo.status in ("written", "unchanged")
    for project in result.projects:
        head = f"  {project.name.ljust(width)}{project.currency}  "
        sources = ", ".join(project.sources)
        if local_copy and repo is not None and project.project_id == STORY_PROJECT_ID:
            lines.append(f"{head}{sources},")
            lines.append(" " * len(head) + f"repository {repo.repo} (local copy)")
        else:
            lines.append(head + sources)
    if repo is not None and not local_copy and repo.status != "no_story":
        lines.append(repo.message)
    lines.append(f"projects created: {result.projects_created}")
    lines.append(f"pulls written: {len(result.written)}, already in the lake: {result.skipped}")
    if result.memory:
        notes = ", ".join(f"{name} {n} note{'s' if n != 1 else ''}" for name, n in result.memory)
        lines.append(f"project memory: {notes}")
    else:
        lines.append("project memory: nothing added (every demo project already has notes)")
    lines.append(f"known truths (seeded, never computed by MIA): {result.truths_path}")
    # P22.06 (D-13): only the panel's or setup_step's demo load holds the master key and seals the sandbox
    # write records of the demo ad connections; a shell load leaves ad writes not enabled
    lines.append(
        "demo ad writes: not enabled (load the demo from the panel or setup_step to try the approval loop)"
    )
    lines += ["", "next: mia rebuild-warehouse, then ask your agent:"]
    lines += [
        f"  {q.text}  ({_NEEDS[q.needs]})" for q in starter_questions(result.window_start, result.window_end)
    ]
    return lines


def _rebuild_warehouse(args: argparse.Namespace) -> int:
    folder = _folder(args)
    try:
        engine = open_state(state_path(folder))
        try:
            # P17 review r1: a running service's publisher builds the same file; wait for its build (T-01)
            with building(folder):
                result = rebuild_warehouse(
                    folder / "lake",
                    folder / WAREHOUSE_FILE,
                    load_models(models_dir()),
                    load_catalog(catalog_dir()),
                    ProjectStore(engine).snapshot(),
                    actions=applied_changes(engine),
                    live_reads=live_reads(engine),
                )
                # The MCP server reads only published generations (T-01): publish the rebuilt warehouse so
                # the next agent query answers from it (J-01: demo -> rebuild -> first MCP answer).
                generation = publish_warehouse(result.path, folder, GenerationStore(engine))
        finally:
            engine.dispose()
    except (WarehouseBusyError, GraphError, CatalogError, MigrationError) as exc:
        print(f"mia rebuild-warehouse: {exc}", file=sys.stderr)
        return 1
    report = result.report
    print(f"warehouse: {result.path}")
    print(f"raw views: {len(result.raw_views)}")
    print(f"models built: {len(report.rebuilt)}")
    if report.waiting:
        print(f"models waiting for their first pull: {', '.join(report.waiting)}")
    print(f"generation published: {generation.n} (the MCP server answers from it)")
    _release_replaced(folder)
    return 0


def _release_replaced(folder: Path) -> None:
    """Delete the lake files compactions replaced once neither the warehouse nor a generation reads them."""
    in_use = lake_files_in_use(folder)
    if in_use is None:
        print("replaced lake files kept: a warehouse or generation is open in another process")
        return
    released = release_replaced(folder / "lake", in_use)
    if released:
        print(f"replaced lake files deleted: {len(released)}")


def _compact(args: argparse.Namespace, connectors: Sequence[ConnectorFactory]) -> int:
    # P11.30: the running service compacts in its daily lake_maintenance job under its refresh lock; a
    # second process would race its rebuilds, so mia compact runs only while the service is stopped.
    try:
        with offline(_folder(args)):
            return _compact_offline(args, connectors)
    except ServiceRunningError:
        print(
            "mia compact: the MIA service is running; it compacts the lake itself in its daily "
            "lake_maintenance background job. Stop the service to run mia compact by hand.",
            file=sys.stderr,
        )
        return 1


def _compact_offline(args: argparse.Namespace, connectors: Sequence[ConnectorFactory]) -> int:
    # P17.29: the same code as lake_compact over MCP (mia.manage.ops.compact_lake)
    summary = compact_lake(
        _folder(args), versions=args.versions, rules=version_rules(connectors) if args.versions else None
    )
    print(f"months compacted: {summary.months_compacted}, months still open: {summary.months_open}")
    print(f"lake files: {summary.files_before} -> {summary.files_after}")
    if args.versions:
        print(f"never-visible version rows dropped: {summary.version_rows_dropped}")
        if summary.unruled:
            names = ", ".join(summary.unruled)
            print(f"streams without a declared replacement rule (versions kept): {names}")
    if summary.replaced_released is None:
        print("replaced lake files kept: a warehouse or generation is open in another process")
    elif summary.replaced_released:
        print(f"replaced lake files deleted: {summary.replaced_released}")
    return 0


def _purge(args: argparse.Namespace) -> int:
    key = sys.stdin.readline().strip() if args.user_key == "-" else args.user_key
    if not key:
        print("mia purge: the user key is empty", file=sys.stderr)
        return 1
    try:
        report = purge_user(_folder(args), key)
    except (ServiceRunningError, WarehouseBusyError, GraphError, CatalogError) as exc:
        print(f"mia purge: {exc}", file=sys.stderr)
        return 1
    print(f"erasure: {report.erasure_id} (logged in meta.retention_log, without the erased ids)")
    print(f"ids erased (the user key and its linked ids): {report.ids}")
    print(f"lake rows erased: {report.rows}, lake files rewritten or deleted: {report.files}")
    print(f"logs, exports and MCP audit entries scrubbed: {report.texts_scrubbed}")
    print("the ids are on the suppression list: a re-pull or a restored backup does not bring them back")
    return 0


def _backup(args: argparse.Namespace) -> int:
    folder = _folder(args)
    try:
        result = create_backup(folder, Path(args.out) if args.out else None)
    except (BackupError, BarrierTimeoutError) as exc:
        print(f"mia backup: {exc}", file=sys.stderr)
        return 1
    print(f"backup: {result.path} ({result.kind}, {result.size_bytes} bytes)")
    print(f"generation: {result.generation if result.generation is not None else 'none published yet'}")
    print(f"live lake files listed: {result.lake_files}")
    if result.kind == "local" and args.out is None:
        engine = open_state(state_path(folder))
        try:
            keep = backup_keep(engine)
        finally:
            engine.dispose()
        pruned = prune_local(folder, keep)
        print(f"local backups kept: {keep} (deleted now: {len(pruned)})")
        print("a local backup does not hold the lake: use --out on another disk for a full recovery")
    elif result.kind == "local":
        mirror = Path(args.out) / "lake"
        print(f"lake files copied to {mirror}: {result.copied_lake_files} (the rest were there)")
    if result.master_key_ids:
        print(f"the credentials need the master key {', '.join(result.master_key_ids)} (not in the backup)")
    return 0


def _restore_dry_run(args: argparse.Namespace) -> int:
    try:
        checked = check_backup(
            _folder(args), Path(args.source), lake_from=Path(args.lake) if args.lake else None
        )
    except BackupError as exc:
        print(f"mia restore --dry-run: {exc}", file=sys.stderr)
        return 1
    print(f"checked: {checked.archive} ({checked.kind}; integrity check passed; nothing was changed)")
    generation = checked.generation if checked.generation is not None else "none"
    damaged = "" if checked.generation_intact else " (damaged: a restore rebuilds it)"
    print(f"generation: {generation}{damaged}")
    if checked.master_key_ids:
        print(f"the credentials need the master key {', '.join(checked.master_key_ids)} (not in the backup)")
    return 0


def _restore(args: argparse.Namespace) -> int:
    if args.dry_run:
        return _restore_dry_run(args)
    try:
        result = restore_backup(
            _folder(args), Path(args.source), lake_from=Path(args.lake) if args.lake else None
        )
    except (
        BackupError,
        BarrierTimeoutError,
        ServiceRunningError,
        WarehouseBusyError,
        GraphError,
        CatalogError,
    ) as exc:
        print(f"mia restore: {exc}", file=sys.stderr)
        return 1
    print(f"restored: {result.archive} (integrity check passed)")
    print(f"lake files added: {result.lake_files_added}")
    if result.rebuilt:
        print("warehouse rebuilt from the lake and published")
    else:
        print(f"generation restored: {result.generation} (the MCP server answers from it)")
    print(f"rows erased again from the suppression list: {result.suppressed_again}")
    for note in result.notes:
        print(f"note: {note}")
    if result.master_key_ids:
        print(f"the credentials need the master key {', '.join(result.master_key_ids)}")
    return 0


def _rotate_key(args: argparse.Namespace, store: RecordStore) -> int:
    key_path = Path(args.key_file) if args.key_file else master_key_path()
    staged = Path(args.new_key_file) if args.new_key_file else None
    result = rotate_key(key_path, store, keep_old=args.keep_old_key, new_key_path=staged)
    if isinstance(store, SqliteRecordStore):
        # P24 review r1: MIA made the new key and no copy of it is off this server yet; the backup state
        # (System & security, setup checklist) says "not backed up" until the owner confirms a copy
        mark_master_key_generated(store.engine, result.new_key_id)
    print(f"master key rotated: {result.old_key_id} -> {result.new_key_id} ({result.new_key_path})")
    print(f"data keys re-wrapped: {result.rewrapped}, already under the new key: {result.already_current}")
    if result.retired_key_path is not None:
        print(f"old key kept for older backups: {result.retired_key_path} (mode 0400)")
    else:
        print("old key discarded: backups made before this rotation can no longer be opened")
    if result.installed:
        print("back up the new key file now, then restart the service so it loads the new key")
    else:
        print(
            f"the key file {key_path} still holds the old key: install {result.new_key_path} as the master "
            "key secret (for example `docker compose cp mia:<path> ./mia_master_key`, owner uid 10001, "
            f"mode 0400), back it up, restart the service, then delete {result.new_key_path}"
        )
        print("until the restart the service cannot open or save credentials")
    return 0


def _reset_password(args: argparse.Namespace) -> int:
    """Prompt twice without echo, then set the admin password and sign out every panel session."""
    engine = open_state(state_path(_folder(args)))
    try:
        if not _admin_exists(engine):
            raise AuthError("no admin password is set yet: open the panel and finish the setup wizard")
        try:
            password = getpass.getpass("New admin password: ")
            repeated = getpass.getpass("Repeat the new password: ")
        except (KeyboardInterrupt, EOFError):
            print("\nmia reset-password: cancelled, password unchanged", file=sys.stderr)
            return 1
        if password != repeated:
            raise AuthError("the passwords do not match; password unchanged")
        reset_admin_password(engine, password)
        totp = _totp_on(engine)
    finally:
        engine.dispose()
    print("admin password reset: every panel session was signed out, sign in again with the new password")
    if totp:
        print("two-factor sign-in stays on: the authenticator code is still needed")
    return 0


def _admin_exists(engine: Engine) -> bool:
    with engine.connect() as conn:
        return conn.execute(select(panel_admin.c.admin_id)).first() is not None


def _totp_on(engine: Engine) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(select(panel_admin.c.totp_enabled)).scalar())


def _mcp_token(args: argparse.Namespace) -> int:
    engine = open_state(state_path(_folder(args)))
    try:
        store = TokenStore(engine)
        if args.subcommand == "create":
            issued = store.create(
                args.name,
                scopes=preset_scopes(args.preset) if args.preset else (args.scope or ["read"]),
                projects=args.project or None,
                tables=args.table or None,
                user_level_tables=not args.no_user_level_tables,
                ttl=expiry_ttl(args.expires_in_days),
            )
            info = issued.info
            print(f"token id: {info.token_id} ({info.name})")
            print(f"scopes: {', '.join(info.scopes)}")
            print(f"projects: {', '.join(info.projects) if info.projects else 'all (portfolio included)'}")
            print(f"tables: {', '.join(info.tables) if info.tables else 'all'}")
            print(f"user-level tables: {'allowed' if info.user_level_tables else 'disabled'}")
            print(f"expires: {info.expires_at or 'never'}")
            print("token (shown once, only its hash is stored):")
            print(issued.token)
            configured = public_url(engine)
            for client, snippet in client_snippets(endpoint_url(configured), issued.token).items():
                print(f"\n[{client}]\n{snippet}")
            if configured is None:
                print(
                    "\nnote: no public URL is set, so these lines reach MIA only on this machine; to connect "
                    "an agent from another machine, set the public URL in the panel's Settings and use "
                    "<public URL>/mcp in their place (the token stays the same)"
                )
            return 0
        if args.subcommand == "list":
            for info in store.list():
                state = "active" if info.active else f"revoked {info.revoked_at}"
                where = ",".join(info.projects) if info.projects else "all"
                tables = ",".join(info.tables) if info.tables else "all"
                user_level = "user-level" if info.user_level_tables else "no-user-level"
                print(
                    f"{info.token_id}\t{info.name}\t{','.join(info.scopes)}\t{where}\t{tables}\t{user_level}"
                    f"\t{info.created_at}\t{state}"
                )
            return 0
        revoked = store.revoke(args.token_id)
        print(f"token {args.token_id} {'revoked' if revoked else 'was already revoked'}")
        return 0
    finally:
        engine.dispose()


def _setup_token(args: argparse.Namespace) -> int:
    """Print a new setup token on stdout only (P16.14, ADR-0045 M33 option 2); the previous one stops working.

    The token is never logged and never written anywhere else: only its SHA-256 is stored."""
    path = state_path(_folder(args))
    if not path.exists():
        raise TokenError(f"no state.sqlite in {path.parent}: run mia init first")
    engine = open_state(path)
    try:
        issued = SetupTokenStore(engine).issue()
        url = endpoint_url(public_url(engine))
    finally:
        engine.dispose()
    until = issued.expires_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    print(f"MIA setup token: {issued.token}")
    print(
        f"valid until {until} or until setup completes; it reaches only the setup tools, and printing a new "
        "one revokes this one. Give it to your agent as its bearer token; never paste it into a chat log."
    )
    for client, snippet in setup_client_snippets(url, issued.token).items():
        print(f"\n[{client}]\n{snippet}")
    print(
        "\nClaude Code and Codex need no token: use the docker exec mia agent-header line instead. When "
        "setup completes this token stops; MIA's token page then shows the line with your agent's own token."
    )
    return 0


def setup_client_snippets(url: str, token: str) -> dict[str, str]:
    """The lines ``mia setup-token`` prints (P25.11): Cursor and Gemini CLI as on the token reveal page
    (``client_snippets``), and VS Code's ``code --add-mcp`` with an HTTP server entry."""
    shared = client_snippets(url, token)
    vscode = {"name": "mia", "type": "http", "url": url, "headers": {"Authorization": f"Bearer {token}"}}
    return {
        "cursor": shared["cursor"],
        "gemini_cli": shared["gemini_cli"],
        "vscode": f"code --add-mcp {shlex.quote(json.dumps(vscode))}",
    }


AGENT_HEADER_NOT_READY: Final = "MIA is starting or its data folder is missing"


def _agent_header(args: argparse.Namespace) -> int:
    """The client's header helper (P21.03, J-33, ADR-0058): one JSON object on stdout, nothing else.

    ``{"Authorization": "Bearer <token>"}`` with a new ``HELPER_TOKEN_TTL`` token; host authority (whoever
    can ``docker exec``) is the proof, as for ``mia mcp-token create``. Errors only on stderr: exit 1 when
    setup is complete and no agent is approved, exit 2 when the data folder or ``state.sqlite`` is not there
    (yet). The token is never logged and never written anywhere else: only its SHA-256 is stored."""
    path = state_path(_folder(args))
    if not path.is_file():
        print(AGENT_HEADER_NOT_READY, file=sys.stderr)
        return 2
    try:
        engine = open_state(path)
    except (MigrationError, OSError, SQLAlchemyError):
        print(AGENT_HEADER_NOT_READY, file=sys.stderr)
        return 2
    try:
        issued = issue_helper_token(engine)
    except HelperRefusedError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    sys.stdout.write(json.dumps({"Authorization": f"Bearer {issued.token}"}) + "\n")
    sys.stdout.flush()
    return 0


def _mcp_calls(args: argparse.Namespace) -> int:
    engine = open_state(state_path(_folder(args)))
    try:
        for call in AuditLog(engine).recent(args.limit, token_id=args.token):
            who = f"{call.token_id} ({call.token_name})" if call.token_name else (call.token_id or "-")
            rows = "-" if call.row_count is None else str(call.row_count)
            outcome = "ok" if call.error is None else f"error: {call.error}"
            print(
                f"{call.called_at}\t{who}\t{call.tool}\t{call.duration_ms} ms\t{rows} rows\t{outcome}"
                f"\t{call.arguments}"
            )
        return 0
    finally:
        engine.dispose()


def _memory_export(args: argparse.Namespace) -> int:
    engine = open_state(state_path(_folder(args)))
    try:
        found = ProjectStore(engine).snapshot().project(args.project)
        if found is None:
            print(f"mia memory export: unknown project {args.project!r}", file=sys.stderr)
            return 1
        files = vault(MemoryStore(engine), args.project, found.name, today=datetime.now(UTC).date())
        data = vault_zip(files)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        print(f"memory export: {len(files)} files, {len(data):,} B written to {out}")
        return 0
    finally:
        engine.dispose()


def _dev_record(
    args: argparse.Namespace, connectors: Sequence[ConnectorFactory], transport: Transport | None
) -> int:
    try:
        connector = connector_by_id(args.connector, connectors)
    except KeyError as exc:
        print(f"mia dev record: {exc.args[0]}", file=sys.stderr)
        return 1
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end or args.start)
    if end < start:
        print("mia dev record: --end is before --start", file=sys.stderr)
        return 1
    secret_values = []
    for name in args.secret_env:
        value = os.environ.get(name)
        if not value:
            print(f"mia dev record: environment variable {name} is not set", file=sys.stderr)
            return 1
        secret_values.append(value)
    name = f"{start}_{end}.json"
    if args.out:
        out = Path(args.out)
    elif transport is None:  # a network recording holds real account data: outside the repo (P4.14)
        out = account_fixture(connector.id, name)
    else:
        out = Path("tests/fixtures/connectors") / connector.id / name
    try:
        path = asyncio.run(
            record(
                connector, start, end, out, secret_values=secret_values, transport=transport, probe=args.probe
            )
        )
    except (RecordingRefused, ConnectorError) as exc:
        print(f"mia dev record: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"fixture written (redacted): {path}")
    for skipped in skipped_streams(connector.id):
        print(f"skipped (needs a write, read-only guard): {skipped.stream}: {skipped.reason}")
    return 0


def _dev_live_check(
    args: argparse.Namespace, connectors: Sequence[ConnectorFactory], transport: Transport | None
) -> int:
    today = date.fromisoformat(args.today) if args.today else datetime.now(UTC).date()
    start, end = default_window(today)
    if args.start:
        start = date.fromisoformat(args.start)
        end = date.fromisoformat(args.end or args.start)
    if end < start:
        print("mia dev live-check: --end is before --start", file=sys.stderr)
        return 1
    try:
        chosen = choose(args.connector, connectors)
    except KeyError as exc:
        print(f"mia dev live-check: {exc.args[0]}", file=sys.stderr)
        return 1
    deprecations = None
    if args.deprecations != "none":
        try:
            deprecations = load_deprecations(Path(args.deprecations))
        except (OSError, ValueError) as exc:
            print(f"mia dev live-check: deprecations not read: {exc}", file=sys.stderr)
            return 1

    async def run_all() -> list[LiveResult]:
        return [await live_check_factory(f, start, end, transport=transport) for f in chosen]

    report = health_report(asyncio.run(run_all()), deprecations, today)
    for c in report["connectors"]:
        detail = c["error_kind"] or ("unset " + ",".join(c["missing_env"]) if c["missing_env"] else "")
        print(f"{c['status']:<15} {c['connector']:<20} {detail}".rstrip())
        for skipped in c["skipped"] if c["status"] != "not_configured" else ():
            print(f"{'skipped':<15} {c['connector']:<20} {skipped}")
    for m in report["maintenance"]:
        print(f"MAINTENANCE {m['title']} ({m['days_left']} days)")
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.markdown:
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(render_markdown(report), encoding="utf-8")
    return 0 if healthy(report) else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mia", description="MIA maintenance commands.")
    commands = parser.add_subparsers(dest="command", required=True)
    data_help = "data folder (default: $MIA_DATA_DIR or /data)"
    key_help = KEY_FILE_HELP
    init = commands.add_parser(
        "init", help="create the data folder layout, the master key and state.sqlite (idempotent)"
    )
    init.add_argument("--data-dir", help=data_help)
    init.add_argument("--key-file", help=key_help)
    doctor = commands.add_parser(
        "doctor", help="check the installation and print a shareable report with secrets redacted"
    )
    doctor.add_argument("--data-dir", help=data_help)
    doctor.add_argument("--key-file", help=key_help)
    doctor.add_argument("--json", action="store_true", help="print the report as JSON")
    demo = commands.add_parser("demo", help="write the synthetic demo data set into the lake")
    demo.add_argument("--data-dir", help=data_help)
    demo.add_argument(
        "--seed",
        type=int,
        default=None,
        help=f"world seed (default: {DEFAULT_SEED}, or the seed a folder with demo data already has)",
    )
    demo.add_argument(
        "--end",
        help="last day of the demo window, YYYY-MM-DD, before today (UTC); default: yesterday, or the window "
        "a folder with demo data already has",
    )
    rebuild = commands.add_parser(
        "rebuild-warehouse", help="rebuild mia.duckdb from the raw lake (after a restore or corruption)"
    )
    rebuild.add_argument("--data-dir", help=data_help)
    compact = commands.add_parser(
        "compact",
        help="merge the lake files of closed months, and of open months above 64 files,"
        " into one file per month (V-08)",
    )
    compact.add_argument("--data-dir", help=data_help)
    compact.add_argument(
        "--versions",
        action="store_true",
        help="also drop versions that were never visible at any as_of instant (stale out-of-order pulls)",
    )
    purge = commands.add_parser(
        "purge", help="erase every record of one person, following the identity links (V-01 exception)"
    )
    purge.add_argument("--data-dir", help=data_help)
    purge.add_argument(
        "--user-key", required=True, help="the person's user key (a RevenueCat app user id...); - reads stdin"
    )
    backup = commands.add_parser(
        "backup", help="back up state.sqlite, the published generation and the lake at a generation boundary"
    )
    backup.add_argument("--data-dir", help=data_help)
    backup.add_argument(
        "--out",
        help="a new archive file (full, with the lake) or an existing folder on another disk or a mounted "
        "remote (incremental lake copy); default: a local backup in <data dir>/backups without the lake",
    )
    restore = commands.add_parser(
        "restore", help="check a backup and restore it (stop the service first); rebuilds when needed"
    )
    restore.add_argument("source", help="a backup archive, or a folder written by mia backup --out DIR")
    restore.add_argument("--data-dir", help=data_help)
    restore.add_argument("--lake", help="the folder holding the backup's lake files (incremental backups)")
    restore.add_argument(
        "--dry-run",
        action="store_true",
        help="only check that the backup would restore (the service may keep running); change nothing",
    )
    rotate = commands.add_parser(
        "rotate-key", help="re-wrap every stored data key with a new master key (S-01)"
    )
    rotate.add_argument("--key-file", help=KEY_FILE_HELP)
    rotate.add_argument(
        "--keep-old-key",
        action="store_true",
        help="keep the old key next to the new key as <file>.<key_id>.retired so older backups still open",
    )
    rotate.add_argument(
        "--data-dir", help="data folder holding state.sqlite (default: $MIA_DATA_DIR or /data)"
    )
    rotate.add_argument(
        "--new-key-file",
        help="write the new key to this file instead of replacing the key file (needed when the key is a "
        "read-only Docker secret); install it as the secret afterwards",
    )
    reset = commands.add_parser(
        "reset-password",
        help="set a new panel admin password (prompts twice, no echo) and sign out every panel session",
    )
    reset.add_argument("--data-dir", help=data_help)
    token = commands.add_parser("mcp-token", help="create, list or revoke MCP bearer tokens (S-03)")
    token_commands = token.add_subparsers(dest="subcommand", required=True)
    create = token_commands.add_parser(
        "create", help="issue a token; it is printed once with client snippets"
    )
    create.add_argument("--name", required=True, help="label shown in the token list")
    granted = create.add_mutually_exclusive_group()
    granted.add_argument(
        "--scope", action="append", choices=list(TOKEN_SCOPES), help="scope (repeatable, default: read)"
    )
    granted.add_argument(
        "--preset",
        choices=[p.preset_id for p in TOKEN_PRESETS],
        help="a named scope set instead of --scope (P20.04): "
        + "; ".join(f"{p.preset_id} = {', '.join(p.scopes)}" for p in TOKEN_PRESETS),
    )
    create.add_argument(
        "--project",
        action="append",
        metavar="PROJECT_ID",
        help="restrict the token to this project (repeatable; default: all projects incl. portfolio)",
    )
    create.add_argument(
        "--table",
        action="append",
        metavar="SCHEMA.TABLE",
        help="allow only this table (repeatable; default: every table) (S-10)",
    )
    create.add_argument(
        "--no-user-level-tables",
        action="store_true",
        help="refuse the user-level tables (tables with personal-data columns, and raw pulls) (S-10)",
    )
    create.add_argument(
        "--expires-in-days",
        type=int,
        choices=list(EXPIRY_DAYS),
        help="the token stops working this many days after it is made (default: never expires) (P24.42)",
    )
    create.add_argument("--data-dir", help=data_help)
    listing = token_commands.add_parser("list", help="list tokens (never the token or its hash)")
    listing.add_argument("--data-dir", help=data_help)
    revoke = token_commands.add_parser("revoke", help="revoke a token; the next request with it gets 401")
    revoke.add_argument("token_id")
    revoke.add_argument("--data-dir", help=data_help)
    setup_token = commands.add_parser(
        "setup-token",
        help="print a one-time setup token (60 minutes, setup tools only) for an agent to set MIA up; "
        "printing a new one revokes the old one",
    )
    setup_token.add_argument("--data-dir", help=data_help)
    agent_header = commands.add_parser(
        "agent-header",
        help="print the MCP auth header for a local agent's header helper (Claude Code headersHelper, Codex "
        "http_headers_helper): a new 12-hour token as one JSON object; no token to copy",
    )
    agent_header.add_argument("--data-dir", help=data_help)
    calls = commands.add_parser("mcp-calls", help="show the recent MCP calls of the audit, newest first")
    calls.add_argument(
        "--limit",
        type=int,
        default=RECENT_DEFAULT,
        help=f"number of calls (default {RECENT_DEFAULT}, at most {RECENT_MAX})",
    )
    calls.add_argument("--token", metavar="TOKEN_ID", help="only the calls of this token")
    calls.add_argument("--data-dir", help=data_help)
    stdio = commands.add_parser(
        "mcp-stdio",
        help=f"stdio bridge to the MCP endpoint for stdio-only clients (token from ${bridge.ENV_TOKEN})",
    )
    stdio.add_argument(
        "--url",
        help=f"MCP endpoint (default: ${bridge.ENV_URL} or {bridge.DEFAULT_URL}); http only on loopback",
    )
    bundle = commands.add_parser(
        "mcp-bundle", help="write the .mcpb package of the stdio bridge for Claude Desktop"
    )
    bundle.add_argument("--out", default="mia.mcpb", help="bundle file (default: mia.mcpb)")
    memory = commands.add_parser("memory", help="project memory tools")
    memory_commands = memory.add_subparsers(dest="memory_command", required=True)
    export = memory_commands.add_parser(
        "export", help="write one project's memory as an Obsidian vault (a deterministic zip)"
    )
    export.add_argument("--project", required=True, help="project ID")
    export.add_argument("--out", required=True, help="zip file to write")
    export.add_argument("--data-dir", help=data_help)
    dev = commands.add_parser("dev", help="developer tools (not used in production)")
    dev_commands = dev.add_subparsers(dest="dev_command", required=True)
    rec = dev_commands.add_parser(
        "record", help="record a connector pull as a redacted test fixture (redaction cannot be turned off)"
    )
    rec.add_argument("connector", help="connector id")
    rec.add_argument("--start", required=True, help="first day of the window (YYYY-MM-DD)")
    rec.add_argument("--end", help="last day of the window (YYYY-MM-DD, default: --start)")
    rec.add_argument(
        "--secret-env",
        action="append",
        default=[],
        metavar="VAR",
        help="environment variable holding a credential value to scrub from the fixture (repeatable)",
    )
    rec.add_argument(
        "--out",
        help="fixture file (default: <account fixture folder>/<connector>/<start>_<end>.json for a real "
        "account, $MIA_ACCOUNT_FIXTURES or ~/.config/mia/account-fixtures; never inside the repo)",
    )
    rec.add_argument(
        "--probe",
        action="store_true",
        help="record the connector's bounded live probe (the live-check read) instead of the full pull",
    )
    live = dev_commands.add_parser(
        "live-check",
        help="pull one short window per connector from the real API (stores nothing) and write the "
        "connector-health report (R-01)",
    )
    live.add_argument("connector", nargs="*", help="connector ids (default: every connector)")
    live.add_argument("--start", help="first day of the window (default: 3 days ending 2 days ago)")
    live.add_argument("--end", help="last day of the window (YYYY-MM-DD, default: --start)")
    live.add_argument("--today", help="the report day (YYYY-MM-DD, default: today in UTC)")
    live.add_argument(
        "--deprecations",
        default="docs/deprecations.yaml",
        help="deprecation register to join (default: docs/deprecations.yaml; 'none' skips it)",
    )
    live.add_argument("--json", help="write the connector-health report as JSON to this file")
    live.add_argument("--markdown", help="write the connector-health report as Markdown to this file")
    site = dev_commands.add_parser(
        "site-reference",
        help="write the generated getmia.dev pages (data dictionary, MCP tool reference, source guides)",
    )
    site.add_argument("--out", help="site docs folder (default: site/src/content/docs of the source tree)")
    site.add_argument("--check", action="store_true", help="only compare; exit 1 when a page is out of date")
    instr = dev_commands.add_parser(
        "instructions",
        help="render the MCP server instructions from instructions.md.j2 (prints them by default)",
    )
    mode = instr.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="refresh the committed instructions.md snapshot")
    mode.add_argument("--check", action="store_true", help="only compare; exit 1 when the snapshot is stale")
    instr.add_argument("--out", help="snapshot file (default: mia/mcp/instructions.md of the source tree)")
    docs = dev_commands.add_parser(
        "mcp-docs",
        help="render every MCP tool's input and output JSON schema into docs/mcp/tool-schemas.md "
        "(prints the page by default)",
    )
    docs_mode = docs.add_mutually_exclusive_group()
    docs_mode.add_argument("--write", action="store_true", help="refresh the committed tool-schemas.md")
    docs_mode.add_argument("--check", action="store_true", help="only compare; exit 1 when the page is stale")
    docs.add_argument("--out", help="page file (default: docs/mcp/tool-schemas.md of the source tree)")
    return parser


INSTRUCTIONS_SNAPSHOT = Path(__file__).resolve().parent / "mcp" / "instructions.md"


def _dev_instructions(args: argparse.Namespace) -> int:
    from mia.mcp.server import render_instructions

    text = render_instructions()
    target = Path(args.out) if args.out else INSTRUCTIONS_SNAPSHOT
    if args.check:
        current = target.read_text(encoding="utf-8") if target.is_file() else None
        if current != text:
            print(
                f"instructions: {target} is out of date; run `uv run mia dev instructions --write`",
                file=sys.stderr,
            )
            return 1
        print(f"instructions: {target} matches the render ({len(text)} characters)")
        return 0
    if args.write:
        target.write_text(text, encoding="utf-8")
        print(f"instructions: wrote {target} ({len(text)} characters)")
        return 0
    sys.stdout.write(text)
    return 0


def _dev_mcp_docs(args: argparse.Namespace) -> int:
    from mia.mcp import docgen

    tools = docgen.list_tools()
    text = docgen.render(tools)
    target = Path(args.out) if args.out else docgen.TOOL_SCHEMAS_DOC
    if args.check:  # P21.06: the committed size line keeps its measured date; a changed size still differs
        current = target.read_text(encoding="utf-8") if target.is_file() else None
        if current is None or current != docgen.render(tools, docgen.measured_on(current)):
            print(
                f"mcp-docs: {target} is out of date; run `uv run mia dev mcp-docs --write`", file=sys.stderr
            )
            return 1
        print(f"mcp-docs: {target} matches the live tool schemas")
        return 0
    if args.write:
        target.write_text(text, encoding="utf-8")
        print(f"mcp-docs: wrote {target}")
        return 0
    sys.stdout.write(text)
    return 0


def _dev_site_reference(args: argparse.Namespace, connectors: Sequence[ConnectorFactory]) -> int:
    root = Path(args.out) if args.out else sitegen.SITE_DOCS
    pages = sitegen.generate(connectors=connectors)
    unlisted = sitegen.tool_problems(pages)  # P16.24/P16.25: compare with TOOLS and the served app too
    for problem in unlisted:
        print(f"site-reference: {problem}", file=sys.stderr)
    if unlisted:
        print(
            "site-reference: pass the tool's service to build_server in sitegen._lists and add it to TOOLS",
            file=sys.stderr,
        )
    if args.check:
        problems = sitegen.diff(pages, root)
        for problem in problems:
            print(f"site-reference: {problem}", file=sys.stderr)
        if problems:
            print("site-reference: run `uv run mia dev site-reference` in backend/", file=sys.stderr)
        return 1 if problems or unlisted else 0
    changed = sitegen.write(pages, root)
    print(f"site-reference: {len(pages)} pages, {len(changed)} changed in {root}")
    return 1 if unlisted else 0


def main(
    argv: Sequence[str] | None = None,
    *,
    store: RecordStore | None = None,
    connectors: Sequence[ConnectorFactory] = CONNECTORS,
    transport: Transport | None = None,
) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "dev" and args.dev_command == "record":
            return _dev_record(args, connectors, transport)
        if args.command == "dev" and args.dev_command == "live-check":
            return _dev_live_check(args, connectors, transport)
        if args.command == "dev" and args.dev_command == "site-reference":
            return _dev_site_reference(args, connectors)
        if args.command == "dev" and args.dev_command == "instructions":
            return _dev_instructions(args)
        if args.command == "dev" and args.dev_command == "mcp-docs":
            return _dev_mcp_docs(args)
        if args.command == "init":
            return _init(args)
        if args.command == "doctor":
            return _doctor(args)
        if args.command == "demo":
            return _demo(args)
        if args.command == "rebuild-warehouse":
            return _rebuild_warehouse(args)
        if args.command == "compact":
            return _compact(args, connectors)
        if args.command == "purge":
            return _purge(args)
        if args.command == "backup":
            return _backup(args)
        if args.command == "restore":
            return _restore(args)
        if args.command == "reset-password":
            return _reset_password(args)
        if args.command == "mcp-token":
            return _mcp_token(args)
        if args.command == "setup-token":
            return _setup_token(args)
        if args.command == "agent-header":
            return _agent_header(args)
        if args.command == "mcp-calls":
            return _mcp_calls(args)
        if args.command == "memory" and args.memory_command == "export":
            return _memory_export(args)
        if args.command == "mcp-stdio":
            return bridge.main(["--url", args.url] if args.url else [])
        if args.command == "mcp-bundle":
            print(f"bundle: {build_mcpb(Path(args.out))}")
            return 0
        if args.command in NOT_BUILT:
            return _not_built(args.command)
        if args.command == "rotate-key":
            return _rotate_key(args, store if store is not None else _open_record_store(args.data_dir))
    except (
        MasterKeyError,
        VaultError,
        MigrationError,
        ProjectModelError,
        LakeWriteError,
        TokenError,
        AuthError,
        OSError,
    ) as exc:
        detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        print(f"mia {args.command}: {detail}", file=sys.stderr)
        return 1
    return 2  # unreachable: argparse rejects unknown commands


if __name__ == "__main__":
    sys.exit(main())
