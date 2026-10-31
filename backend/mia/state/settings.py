# SPDX-License-Identifier: AGPL-3.0-only

"""Lake maintenance settings in the ``settings`` table of ``state.sqlite`` (P1.15).

- ``lake.compaction`` (bool, default ``true``): the daily lake maintenance merges the files of closed
  months into one file per month (V-08: compaction is on by default).
- ``retention.deep_mode_months`` (int >= 1, default 25): deep mode Firebase events older than this many
  months are deleted, whole months only, and every deletion is logged (V-01 retention exception). The
  panel's retention setting (P2.09) writes this key.

Values are JSON text; an absent key means the default.
"""

import json
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import Engine, select
from sqlalchemy.dialects.sqlite import insert

from mia.state.schema import settings

COMPACTION_KEY: Final = "lake.compaction"
DEEP_MODE_RETENTION_KEY: Final = "retention.deep_mode_months"
DEFAULT_COMPACTION: Final = True
DEFAULT_DEEP_MODE_RETENTION_MONTHS: Final = 25


class SettingError(ValueError):
    """A setting value outside its allowed range."""


def get_setting(engine: Engine, key: str) -> Any | None:
    with engine.connect() as conn:
        value = conn.execute(select(settings.c.value).where(settings.c.key == key)).scalar_one_or_none()
    return None if value is None else json.loads(value)


def set_setting(engine: Engine, key: str, value: Any) -> None:
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    stmt = insert(settings).values(key=key, value=json.dumps(value, sort_keys=True), updated_at=now)
    with engine.begin() as conn:
        conn.execute(
            stmt.on_conflict_do_update(
                index_elements=[settings.c.key],
                set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
            )
        )


def compaction_enabled(engine: Engine) -> bool:
    value = get_setting(engine, COMPACTION_KEY)
    return DEFAULT_COMPACTION if value is None else bool(value)


def _months(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise SettingError(f"{DEEP_MODE_RETENTION_KEY} must be a whole number of months >= 1, got {value!r}")
    return value


def deep_mode_retention_months(engine: Engine) -> int:
    value = get_setting(engine, DEEP_MODE_RETENTION_KEY)
    return DEFAULT_DEEP_MODE_RETENTION_MONTHS if value is None else _months(value)


def set_deep_mode_retention_months(engine: Engine, months: int) -> None:
    set_setting(engine, DEEP_MODE_RETENTION_KEY, _months(months))
