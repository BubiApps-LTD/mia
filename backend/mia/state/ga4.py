# SPDX-License-Identifier: AGPL-3.0-only

"""What ``source_query_ga4`` (P5.02) keeps in ``state.sqlite``.

- **Definitions** (``ga4_saved_reports``): every agent definition the tool ran for one project and GA4
  property, by its ``report_def_id`` (P14.24); ``saved`` marks the ones the project saved, and only those
  rerun by id; ``scheduled`` puts a saved one on the daily ``agent_reports`` pull of the property. Saving the
  same definition again updates its title and schedule flag; running it again unsaved never clears
  ``saved``. Definitions stay inside their project (U-09): every read names the project.
- **Tool quota ledger** (``ga4_tool_usage``): the GA4 quota tokens each answer of the tool consumed per
  property (``propertyQuota.tokensPerDay.consumed``). ``spent`` sums the Pacific day (Google's daily
  reset) and the current hour; rows older than two days are dropped on every write.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, delete, func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as upsert

from mia.state.projects import ProjectNotFoundError
from mia.state.schema import ga4_saved_reports, ga4_tool_usage, projects

__all__ = ["Ga4ToolLedger", "SavedReport", "SavedReportStore", "Spent"]

QUOTA_TZ: Final = ZoneInfo("America/Los_Angeles")
KEEP: Final = timedelta(days=2)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass(frozen=True)
class SavedReport:
    project_id: str
    property_id: str
    report_def_id: str
    kind: str
    title: str
    definition_json: str
    scheduled: bool
    created_by: str | None
    created_at: str
    updated_at: str
    saved: bool = True


class SavedReportStore:
    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(UTC))

    def save(
        self,
        project_id: str,
        property_id: str,
        report_def_id: str,
        *,
        kind: str,
        title: str,
        definition_json: str,
        scheduled: bool,
        created_by: str | None,
    ) -> SavedReport:
        now = _iso(self._clock())
        values = {
            "project_id": project_id,
            "property_id": property_id,
            "report_def_id": report_def_id,
            "kind": kind,
            "title": title,
            "definition_json": definition_json,
            "scheduled": 1 if scheduled else 0,
            "created_by": created_by,
            "created_at": now,
            "updated_at": now,
            "saved": 1,
        }
        s = ga4_saved_reports.c
        with self._engine.begin() as conn:
            if (
                conn.execute(select(projects.c.project_id).where(projects.c.project_id == project_id)).first()
                is None
            ):
                raise ProjectNotFoundError(f"project {project_id} does not exist")
            conn.execute(
                upsert(ga4_saved_reports)
                .values(values)
                .on_conflict_do_update(
                    index_elements=[s.project_id, s.property_id, s.report_def_id],
                    set_={
                        k: values[k] for k in ("title", "definition_json", "scheduled", "updated_at", "saved")
                    },
                )
            )
        found = self.get(project_id, report_def_id, property_id)
        if found is None:  # pragma: no cover - the row was just written in this transaction's database
            raise ProjectNotFoundError(f"the saved report {report_def_id} vanished")
        return found

    def record_run(
        self,
        project_id: str,
        property_id: str,
        report_def_id: str,
        *,
        kind: str,
        title: str,
        definition_json: str,
        created_by: str | None,
    ) -> None:
        """Record a definition the tool ran without saving it (P14.24): a new row is ``saved`` = 0 and off
        the schedule; an existing row (saved or not) keeps its title, flags and creator."""
        now = _iso(self._clock())
        s = ga4_saved_reports.c
        with self._engine.begin() as conn:
            if (
                conn.execute(select(projects.c.project_id).where(projects.c.project_id == project_id)).first()
                is None
            ):
                raise ProjectNotFoundError(f"project {project_id} does not exist")
            conn.execute(
                upsert(ga4_saved_reports)
                .values(
                    project_id=project_id,
                    property_id=property_id,
                    report_def_id=report_def_id,
                    kind=kind,
                    title=title,
                    definition_json=definition_json,
                    scheduled=0,
                    created_by=created_by,
                    created_at=now,
                    updated_at=now,
                    saved=0,
                )
                .on_conflict_do_update(
                    index_elements=[s.project_id, s.property_id, s.report_def_id], set_={"updated_at": now}
                )
            )

    def set_scheduled(self, project_id: str, property_id: str, report_def_id: str, scheduled: bool) -> bool:
        s = ga4_saved_reports.c
        with self._engine.begin() as conn:
            done = conn.execute(
                update(ga4_saved_reports)
                .where(
                    s.project_id == project_id, s.property_id == property_id, s.report_def_id == report_def_id
                )
                .values(scheduled=1 if scheduled else 0, updated_at=_iso(self._clock()))
            )
        return bool(done.rowcount)

    def get(self, project_id: str, report_def_id: str, property_id: str | None = None) -> SavedReport | None:
        """The project's saved definition (of ``property_id`` when given; else the first by property); a
        definition that was only run is not returned."""
        found = [
            r for r in self.of_project(project_id) if r.report_def_id == report_def_id and r.saved
            and (property_id is None or r.property_id == property_id)
        ]  # fmt: skip
        return found[0] if found else None

    def of_project(self, project_id: str) -> list[SavedReport]:
        """Every definition the project ran or saved (``saved`` tells them apart)."""
        s = ga4_saved_reports.c
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(ga4_saved_reports)
                .where(s.project_id == project_id)
                .order_by(s.property_id, s.report_def_id)
            ).all()
        return [_saved(r) for r in rows]

    def scheduled(self, property_id: str) -> list[SavedReport]:
        """Every project's saved definitions of the property on the schedule (the scheduled pull's list)."""
        s = ga4_saved_reports.c
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(ga4_saved_reports)
                .where(s.property_id == property_id, s.scheduled == 1, s.saved == 1)
                .order_by(s.report_def_id, s.project_id)
            ).all()
        return [_saved(r) for r in rows]


def _saved(r: object) -> SavedReport:
    m = r._mapping  # type: ignore[attr-defined]
    return SavedReport(
        project_id=m["project_id"],
        property_id=m["property_id"],
        report_def_id=m["report_def_id"],
        kind=m["kind"],
        title=m["title"],
        definition_json=m["definition_json"],
        scheduled=bool(m["scheduled"]),
        created_by=m["created_by"],
        created_at=m["created_at"],
        updated_at=m["updated_at"],
        saved=bool(m["saved"]),
    )


@dataclass(frozen=True)
class Spent:
    today: int
    """Tokens the tool spent on the property since midnight Pacific time."""
    this_hour: int
    """Tokens spent since the start of the current UTC hour."""


class Ga4ToolLedger:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(self, property_id: str, tokens: int, at: datetime) -> None:
        u = ga4_tool_usage.c
        with self._engine.begin() as conn:
            conn.execute(
                insert(ga4_tool_usage).values(property_id=property_id, used_at=_iso(at), tokens=tokens)
            )
            conn.execute(delete(ga4_tool_usage).where(u.used_at < _iso(at - KEEP)))

    def spent(self, property_id: str, now: datetime) -> Spent:
        local = now.astimezone(QUOTA_TZ)
        day_start = datetime.combine(local.date(), datetime.min.time(), tzinfo=QUOTA_TZ)
        hour_start = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        u = ga4_tool_usage.c

        def total(since: datetime) -> int:
            with self._engine.connect() as conn:
                value = conn.execute(
                    select(func.coalesce(func.sum(u.tokens), 0)).where(
                        u.property_id == property_id, u.used_at >= _iso(since)
                    )
                ).scalar_one()
            return int(value)

        return Spent(today=total(day_start), this_hour=total(hour_start))
