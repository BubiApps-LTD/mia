# SPDX-License-Identifier: AGPL-3.0-only

"""Deleting a project (P12.17, KR9): the project and every row that belongs to it leave ``state.sqlite``.

The owner's decision (KR9) is a full delete. One transaction removes:

- the project's bindings, apps, conversion value schemas, repositories, saved GA4 reports and the live
  entity reads ``live_entity_get`` kept for it (P9.18);
- its write proposals with their actions, audit events, approvals and dispatch intents (the immutability
  triggers let these go only while the project is named in ``project_deletions``, revision 0021);
- its project-level connections with their saved read and write credentials (vault records, never shown,
  U-08), stream settings, part names, budget limits, schedule, gaps and job records (a running job finishes
  and then finds its connection gone);
- its project memory (P18.15): the notes, their append-only revisions (the revision triggers let them go
  only while the project is named in ``project_deletions``, revision 0036), the writes held for review,
  the notes' rows in the ``memory_fts`` full-text index and its memory settings (P19.05);
- the project from every restricted MCP token and OAuth grant (P17.23); a restricted token or grant left
  without any project is revoked, so it never turns into a token of nothing that a later project could be
  added to by mistake.

Account-level connections stay (other projects may use them), and so do repository clones (repo sync
removes a clone no project binds any more), the MCP call audit and the guardrail setting events, which
are installation records. Raw lake files are never touched (U-04): the next warehouse run derives every
``project_id`` from the remaining bindings (U-09), and the lake accounts of the project's own connections
(the accounts their pulls wrote, ``connection_lake_accounts``, the parts they bound and, for pulls made
before revision 0023, the accounts their credentials name, KARAR review r2) that no remaining
connection pulls or binds are recorded in ``deleted_lake_accounts`` with this moment (KARAR review r1):
every warehouse build leaves their pulls made up to it out of ``raw`` and ``meta.pulls``, together with the
pulls of their parts (``<account>:<part>``: GA4 agent reports, whose ids no credential or binding names;
``mia.lake.accounts``, KARAR root cause), so the project's
data, unassigned rows included, is gone from the next published generation and a rebuild from raw gives the
same result. A pull made later (the account connected again) is published as usual.

The write guardrails are installation-wide safety limits counted from the action history (S-05), so before
the history goes, what its actions still hold is copied into ``write_usage`` (KARAR review r1): every
applied action of the last 24 hours (counted from its application) and every manual step not closed yet
(counted from now), with no project id. ``mia.actions.guardrails.reservation`` keeps counting them for the
same windows, so a deletion never frees room for another project's writes; rows older than 24 hours are
pruned here.

A project whose approved ad change is still running or whose outcome is unknown is refused
(``ProjectConflictError``): the approval engine must settle it first (S-05).
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Connection as SAConnection
from sqlalchemy import Engine, and_, case, delete, exists, func, insert, literal, or_, select, text, update

from mia.actions.guardrails import APPLIED, WINDOW
from mia.lake.accounts import account_family
from mia.memory.settings import delete_settings_in
from mia.scheduler.model import JobStatus
from mia.state.connections import write_credential_record_id
from mia.state.projects import ProjectConflictError, ProjectNotFoundError
from mia.state.records import credential_record_id
from mia.state.schema import (
    action_approvals,
    action_dispatches,
    action_events,
    action_proposals,
    apps,
    connection_streams,
    connections,
    cv_schemas,
    ga4_saved_reports,
    gaps,
    jobs,
    live_entity_reads,
    mcp_token_projects,
    mcp_tokens,
    memory_notes,
    memory_proposals,
    memory_revisions,
    oauth_grant_projects,
    oauth_grants,
    part_names,
    project_bindings,
    project_deletions,
    project_repos,
    projects,
    proposal_actions,
    stream_schedule,
    vault_records,
    write_budget_limits,
    write_usage,
)
from mia.state.schema import connection_lake_accounts as lake_accounts
from mia.state.schema import deleted_lake_accounts as deleted_accounts

__all__ = ["IN_FLIGHT", "DeletedProject", "NamedAccounts", "delete_project"]

IN_FLIGHT: Final = ("approved", "dispatching", "unknown")
"""Action statuses whose ad change may be running now or has an unknown outcome (S-05)."""
MANUAL: Final = "manual_required"
"""A manual step reserves the guardrails until it is closed; deleted, it keeps counting from the deletion."""


@dataclass(frozen=True)
class DeletedProject:
    project_id: str
    connections: tuple[str, ...]
    """The project-level connections deleted with it."""
    revoked_tokens: tuple[str, ...]
    """Restricted MCP tokens revoked because the project was their last one."""
    revoked_grants: tuple[str, ...] = ()
    """Restricted OAuth grants revoked because the project was their last one (P17.23)."""


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _keep_write_usage(conn: SAConnection, project_id: str, now: str, since: str) -> None:
    a, e = proposal_actions.c, action_events.c
    applied_at = (
        select(e.action_id, func.max(e.at).label("at"))
        .where(e.to_status.in_(sorted(APPLIED)))
        .group_by(e.action_id)
        .subquery()
    )
    counted_from = case((a.status == MANUAL, literal(now)), else_=applied_at.c.at)
    held = (
        select(
            a.action_id,
            a.connection_id,
            a.source,
            a.entity,
            a.action_type,
            a.budget_increase,
            a.budget_currency,
            counted_from,
        )
        .outerjoin(applied_at, applied_at.c.action_id == a.action_id)
        .where(
            a.project_id == project_id,
            or_(a.status == MANUAL, and_(a.status.in_(sorted(APPLIED)), applied_at.c.at >= since)),
        )
    )
    u = write_usage.c
    conn.execute(delete(write_usage).where(u.counted_from < since))
    conn.execute(
        insert(write_usage).from_select(
            [
                u.action_id,
                u.connection_id,
                u.source,
                u.entity,
                u.action_type,
                u.budget_increase,
                u.budget_currency,
                u.counted_from,
            ],
            held,
        )
    )


def _delete_memory(conn: SAConnection, project_id: str) -> None:
    """The project's memory (P18.15); runs while the project is named in ``project_deletions``.

    ``memory_fts`` is an external-content index: a row leaves only through its ``'delete'`` command with the
    exact indexed values, so the notes' text is handed to it before the notes go."""
    conn.execute(
        text(
            "INSERT INTO memory_fts (memory_fts, rowid, title, summary, body)"
            " SELECT 'delete', note_id, title, summary, body FROM memory_notes WHERE project_id = :project"
        ),
        {"project": project_id},
    )
    conn.execute(delete(memory_revisions).where(memory_revisions.c.project_id == project_id))
    conn.execute(delete(memory_proposals).where(memory_proposals.c.project_id == project_id))
    conn.execute(delete(memory_notes).where(memory_notes.c.project_id == project_id))
    delete_settings_in(conn, project_id)  # its memory settings (P19.05)


NamedAccounts = Callable[[str], Iterable[tuple[str, str]]]
"""The lake accounts (source, account id) a connection's saved credential and bound parts name, by connection
id (``mia.connectors.pulls.named_lake_accounts``): what its pulls write, also for pulls made before revision
0023 recorded them (KARAR review r2)."""


def _named(engine: Engine, project_id: str, named: NamedAccounts | None) -> dict[str, set[tuple[str, str]]]:
    """The named accounts of every connection of the sources the project's own connections pull."""
    if named is None:
        return {}
    c = connections.c
    with engine.connect() as conn:
        rows = conn.execute(select(c.connection_id, c.source, c.owner_project_id)).all()
    sources = {r.source for r in rows if r.owner_project_id == project_id}
    return {r.connection_id: {(s, a) for s, a in named(r.connection_id)} for r in rows if r.source in sources}


def _leave_out_lake_accounts(
    conn: SAConnection,
    project_id: str,
    owned: tuple[str, ...],
    deleted_at: str,
    named: Mapping[str, set[tuple[str, str]]],
) -> None:
    """Record the lake accounts only the project's own connections hold as deleted up to ``deleted_at``.

    An account is the project's when one of its connections recorded it, binds it or its credential names it
    (``named``, the accounts pulled before revision 0023 recorded them); it stays when a remaining connection
    does the same for it or for one of its parts. A recorded account leaves with its parts
    (``<account>:<part>``, ``mia.lake.accounts``): the warehouse cuts them off by their account, since their
    ids (GA4 agent reports: the agent's definitions, saved or not) are in no credential or binding."""
    la, b, c = lake_accounts.c, project_bindings.c, connections.c
    by_owned = (
        select(la.source, la.account_id).where(la.connection_id.in_(owned)),
        select(c.source, b.selector_value)
        .join(connections, c.connection_id == b.connection_id)
        .where(b.connection_id.in_(owned)),
    )
    by_others = (
        select(la.source, la.account_id).where(la.connection_id.not_in(owned)),
        select(c.source, b.selector_value)
        .join(connections, c.connection_id == b.connection_id)
        .where(b.connection_id.not_in(owned), b.project_id != project_id),
    )
    theirs = {tuple(r) for q in by_owned for r in conn.execute(q).all()}
    theirs |= {a for cid, accounts in named.items() if cid in owned for a in accounts}
    kept = {tuple(r) for q in by_others for r in conn.execute(q).all()}
    kept |= {a for cid, accounts in named.items() if cid not in owned for a in accounts}
    # an account and its parts are one family (mia.lake.accounts): a deleted account takes its parts out of
    # the warehouse, whatever names them, so a part a remaining connection holds keeps its account
    kept |= {(s, f) for s, a in kept for f in account_family(a)}
    gone = sorted(theirs - kept)
    if gone:
        conn.execute(
            insert(deleted_accounts)
            .prefix_with("OR IGNORE")
            .values([{"source": s, "account_id": a, "deleted_at": deleted_at} for s, a in gone])
        )
    conn.execute(delete(lake_accounts).where(la.connection_id.in_(owned)))


def delete_project(
    engine: Engine,
    project_id: str,
    *,
    clock: Callable[[], datetime] | None = None,
    named_accounts: NamedAccounts | None = None,
) -> DeletedProject:
    """Remove ``project_id`` and every row that belongs to it in one transaction (see the module doc).

    ``named_accounts`` (the app's, read before the credentials go) adds the accounts each connection's
    credential names to the recorded and bound ones."""
    named = _named(engine, project_id, named_accounts)
    clock = clock or (lambda: datetime.now(UTC))
    moment = clock()
    now, since = _iso(moment), _iso(moment - WINDOW)
    a = proposal_actions.c
    with engine.begin() as conn:
        if (
            conn.execute(select(projects.c.project_id).where(projects.c.project_id == project_id)).first()
            is None
        ):
            raise ProjectNotFoundError(f"project {project_id} does not exist")
        action_ids = select(a.action_id).where(a.project_id == project_id)
        busy = conn.execute(
            select(func.count())
            .select_from(proposal_actions)
            .where(
                a.project_id == project_id,
                or_(
                    a.status.in_(IN_FLIGHT),
                    exists().where(
                        action_dispatches.c.action_id == a.action_id,
                        action_dispatches.c.released_at.is_(None),
                    ),
                ),
            )
        ).scalar_one()
        if busy:
            raise ProjectConflictError(
                f"project {project_id} has an approved ad change that is still running or whose outcome is"
                " unknown; delete it once that change is settled"
            )
        owned = tuple(
            conn.execute(
                select(connections.c.connection_id)
                .where(connections.c.owner_project_id == project_id)
                .order_by(connections.c.connection_id)
            ).scalars()
        )

        # the guardrail usage the history still holds outlives it (S-05); expired usage is pruned
        _keep_write_usage(conn, project_id, now, since)

        # write proposals with their audit, and the project memory: allowed only while the project is named
        # in project_deletions
        conn.execute(insert(project_deletions).values(project_id=project_id))
        conn.execute(delete(action_dispatches).where(action_dispatches.c.action_id.in_(action_ids)))
        conn.execute(delete(action_approvals).where(action_approvals.c.action_id.in_(action_ids)))
        conn.execute(delete(action_events).where(action_events.c.action_id.in_(action_ids)))
        conn.execute(delete(proposal_actions).where(a.project_id == project_id))
        conn.execute(delete(action_proposals).where(action_proposals.c.project_id == project_id))
        _delete_memory(conn, project_id)
        conn.execute(delete(project_deletions).where(project_deletions.c.project_id == project_id))

        # the lake accounts only its own connections hold leave the warehouse (raw files stay, U-04); the
        # cutoff is taken while this transaction holds the write lock, so a pull recorded before it is dated
        # before it and a pull recorded after it finds its connection gone (KARAR review r2)
        if owned:
            _leave_out_lake_accounts(conn, project_id, owned, clock().astimezone(UTC).isoformat(), named)

        # the project's own registrations
        conn.execute(delete(cv_schemas).where(cv_schemas.c.project_id == project_id))
        conn.execute(delete(apps).where(apps.c.project_id == project_id))
        conn.execute(delete(project_repos).where(project_repos.c.project_id == project_id))
        conn.execute(delete(ga4_saved_reports).where(ga4_saved_reports.c.project_id == project_id))
        conn.execute(delete(live_entity_reads).where(live_entity_reads.c.project_id == project_id))
        conn.execute(
            delete(project_bindings).where(
                or_(project_bindings.c.project_id == project_id, project_bindings.c.connection_id.in_(owned))
            )
        )

        # restricted MCP tokens: drop the project; revoke a live token that has no project left
        tp, t = mcp_token_projects.c, mcp_tokens.c
        holders = tuple(conn.execute(select(tp.token_id).where(tp.project_id == project_id)).scalars())
        conn.execute(delete(mcp_token_projects).where(tp.project_id == project_id))
        orphaned = tuple(
            conn.execute(
                select(t.token_id)
                .where(
                    t.token_id.in_(holders),
                    t.all_projects == 0,
                    t.revoked_at.is_(None),
                    ~exists().where(tp.token_id == t.token_id),
                )
                .order_by(t.token_id)
            ).scalars()
        )
        if orphaned:
            conn.execute(update(mcp_tokens).where(t.token_id.in_(orphaned)).values(revoked_at=now))

        # restricted OAuth grants (P17.23): the same rule as the tokens
        gp, g = oauth_grant_projects.c, oauth_grants.c
        grant_holders = tuple(conn.execute(select(gp.grant_id).where(gp.project_id == project_id)).scalars())
        conn.execute(delete(oauth_grant_projects).where(gp.project_id == project_id))
        orphaned_grants = tuple(
            conn.execute(
                select(g.grant_id)
                .where(
                    g.grant_id.in_(grant_holders),
                    g.all_projects == 0,
                    g.revoked_at.is_(None),
                    ~exists().where(gp.grant_id == g.grant_id),
                )
                .order_by(g.grant_id)
            ).scalars()
        )
        if orphaned_grants:
            conn.execute(update(oauth_grants).where(g.grant_id.in_(orphaned_grants)).values(revoked_at=now))

        # project-level connections: their credentials, settings, schedule and job records go with them
        if owned:
            records = [credential_record_id(c) for c in owned] + [
                write_credential_record_id(c) for c in owned
            ]
            conn.execute(delete(vault_records).where(vault_records.c.record_id.in_(records)))
            conn.execute(delete(connection_streams).where(connection_streams.c.connection_id.in_(owned)))
            conn.execute(delete(part_names).where(part_names.c.connection_id.in_(owned)))
            conn.execute(delete(write_budget_limits).where(write_budget_limits.c.connection_id.in_(owned)))
            conn.execute(delete(stream_schedule).where(stream_schedule.c.source_id.in_(owned)))
            conn.execute(delete(gaps).where(gaps.c.source_id.in_(owned)))
            conn.execute(
                delete(jobs).where(jobs.c.source_id.in_(owned), jobs.c.status != JobStatus.RUNNING.value)
            )
            conn.execute(delete(connections).where(connections.c.connection_id.in_(owned)))

        conn.execute(delete(projects).where(projects.c.project_id == project_id))
    return DeletedProject(project_id, owned, orphaned, orphaned_grants)
