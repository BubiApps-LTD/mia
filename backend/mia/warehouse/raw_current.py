# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: S608  # SQL text from fixed names, quoted literals and the stream's validated scope columns

"""The current raw layer (P14.18): ``raw.<source>__<stream>__current`` after the stream's replacement rule.

``raw.<source>__<stream>`` keeps the rows of every published pull, superseded ones included: it is the audit
trail (U-04, V-01). Its ``__current`` view keeps the rows the stream's declared ``replacement``
(``connector.yaml``, V-02, ``mia.lake.replacement``) leaves current, so an agent or a model never ranks
pulls by hand. One builder writes every such view; models that need a stream's current rows read the view,
so they cannot drift from it.

Pulls rank by the source's revision, then the pull time, then the pull id (``source_revision DESC NULLS
LAST, pulled_at DESC, pull_id DESC``); a declared revision that is a raw column (e.g. ``processing_date``,
``updated_at``) ranks first. Pulls are read from ``raw.published_pulls``: an ``unchanged`` pull ranks with
its own revision and time while its rows are those of ``data_pull_id`` (V-08).

- ``append``: every row.
- ``replace_scope`` by ``[account]`` (a snapshot): the winning pull's rows per account; an empty winner
  leaves none.
- ``replace_scope`` by ``[account, source_date]``: per account day the winner among the pulls whose window
  covers the day or that hold rows for it; an empty pull blanks the days of its window.
- ``replace_scope`` by ``[account, object_name]`` (Google Play report files): per object the winner among the
  pulls of that object (named by the revision ``<object>@<generation>``, ``#p<n>`` for a re-read at a newer
  parse revision, P15.21, or by the pull's rows); an empty
  newer generation leaves the object with no row.
- ``replace_scope`` by other columns (e.g. ``[account, customer_id]``, ``[account, app_id, source_date]``):
  per scope value the winner among the pulls holding rows for it. A pull without rows names no such value,
  so it blanks nothing.
- ``keyed_upsert``: per account and key the row of the winning pull; a key absent from a newer pull keeps
  its older row.

The view has exactly the raw view's columns, so the sandbox compiler filters it by the same rule as its raw
view. In a ``replace_scope`` or ``keyed_upsert`` view ``pull_id``, ``pulled_at`` and ``source_revision`` name
the winning pull (for an ``unchanged`` pull its own, not that of the pull holding the file).
"""

from collections.abc import Sequence
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:  # the warehouse loads the connectors lazily
    from mia.connectors.base.spec import ReplacementSpec

APPEND: Final = "append"
KEYED_UPSERT: Final = "keyed_upsert"
CURRENT_SUFFIX: Final = "__current"
ACCOUNT: Final = "account"
DAY: Final = "source_date"
OBJECT: Final = "object_name"
_REVISION: Final = "source_revision"


def current_view(view: str) -> str:
    """``<source>__<stream>__current`` of the raw view ``<source>__<stream>``."""
    return f"{view}{CURRENT_SUFFIX}"


def raw_stream(table: str) -> tuple[str, str] | None:
    """``(source, stream)`` of ``raw.<source>__<stream>`` or of its ``__current`` view; None otherwise."""
    schema, _, name = table.partition(".")
    if schema != "raw" or "__" not in name:
        return None
    name = name.removesuffix(CURRENT_SUFFIX)
    source, _, stream = name.partition("__")
    return (source, stream) if source and stream else None


def superseded_pitfall(table: str) -> str | None:
    """The pitfall every raw pull view carries (P14.18); None for a ``__current`` view or another table."""
    if raw_stream(table) is None or table.endswith(CURRENT_SUFFIX):
        return None
    return (
        f"Rows of superseded pulls are kept; use {table}{CURRENT_SUFFIX} for the rows the stream's"
        " replacement rule leaves current."
    )


def undocumented_raw_description(table: str) -> str:
    """The catalog text of a raw view without a catalog file (P14.19 documents every stream)."""
    if table.endswith(CURRENT_SUFFIX):
        return (
            "Current rows of one source stream after its declared replacement rule (one row per source key);"
            " undocumented."
        )
    return (
        "Raw pull view of one source stream with every published pull, superseded rows included"
        f" (use {table}{CURRENT_SUFFIX}); undocumented."
    )


def _lit(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _order(spec: "ReplacementSpec", columns: Sequence[str], pull_rev: str, row: str | None) -> str:
    """Precedence, newest first: a row-level revision column, the pull's revision, pull time, pull id."""
    parts = []
    revision = spec.source_revision
    if row is not None and revision is not None and revision in columns and revision != _REVISION:
        parts.append(f"{row}.{_q(revision)} DESC NULLS LAST")
    parts += [f"{pull_rev} DESC NULLS LAST", "p.pulled_at DESC", "p.pull_id DESC"]
    return ", ".join(parts)


def _pulls(schema: str, source: str, stream: str) -> str:
    return (
        "SELECT account_id, pull_id, data_pull_id, pulled_at, source_revision, window_start, window_end"
        f" FROM {schema}.published_pulls WHERE source = {_lit(source)} AND stream = {_lit(stream)}"
    )


def _winner_select(columns: Sequence[str], w: str = "w") -> str:
    """``r.*`` with the provenance of the winning pull ``w``."""
    replaced = [f"{w}.pull_id AS pull_id", f"{w}.pulled_at AS pulled_at"]
    if _REVISION in columns:
        replaced.append(f"CAST(coalesce({w}.source_revision, r.{_REVISION}) AS VARCHAR) AS {_REVISION}")
    return f"r.* REPLACE ({', '.join(replaced)})"


def current_sql(
    view: str,
    source: str,
    stream: str,
    spec: "ReplacementSpec",
    columns: Sequence[str],
    schema: str = "raw",
) -> str:
    """The body of ``raw.<view>__current`` over ``raw.<view>`` (with ``columns``) by ``spec``.

    ``schema`` names where ``<view>`` and ``published_pulls`` are read (the hist oracle reads them cut at an
    instant, so a model over ``__current`` is checked against the rule applied to the pulls up to then)."""
    raw = f"{schema}.{_q(view)}"
    if spec.mode == APPEND:
        return f"SELECT * FROM {raw}"
    pulls = _pulls(schema, source, stream)
    scope = [c for c in spec.scope if c != ACCOUNT]
    missing = [c for c in scope if c not in columns]
    if missing:
        raise ValueError(f"{view}: replacement scope column(s) {', '.join(missing)} not in the raw view")
    keys = ", ".join(f"r.{_q(c)}" for c in scope)
    if spec.mode == KEYED_UPSERT:
        order = _order(spec, columns, f"coalesce(p.source_revision, r.{_REVISION})", "r")
        # every pull that serves a row (an unchanged pull serves the rows of data_pull_id) ranks for it
        return (
            f"WITH p AS ({pulls}) "
            f"SELECT {_winner_select(columns, 'p')} FROM {raw} AS r "
            "JOIN p ON p.account_id = r.account_id AND p.data_pull_id = r.pull_id "
            f"QUALIFY row_number() OVER (PARTITION BY r.account_id, {keys} ORDER BY {order}) = 1"
        )
    if not scope:  # a snapshot: the newest pull per account
        return (
            f"WITH p AS ({pulls}), w AS (SELECT * FROM p QUALIFY row_number() OVER ("
            f"PARTITION BY account_id ORDER BY {_order(spec, columns, 'p.source_revision', None)}) = 1) "
            f"SELECT {_winner_select(columns)} FROM w JOIN {raw} AS r "
            "ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id"
        )
    if scope == [DAY]:
        return _account_day(raw, pulls, spec, columns)
    if scope == [OBJECT]:
        return _object(raw, pulls, spec, columns)
    return _row_scope(raw, pulls, spec, columns, scope)


def _ranked(units: str, unit: Sequence[str], order: str) -> str:
    """``c``, the units each pull covers (with its row revision), and ``w``, per unit the winning pull."""
    cols = ", ".join(f"c.{_q(u)}" for u in unit)
    return (
        f"c AS ({units}), "
        f"w AS (SELECT c.account_id, {cols}, p.pull_id, p.data_pull_id, p.pulled_at, "
        "coalesce(p.source_revision, CAST(c.row_revision AS VARCHAR)) AS source_revision FROM c "
        "JOIN p ON p.account_id = c.account_id AND p.pull_id = c.pull_id "
        f"QUALIFY row_number() OVER (PARTITION BY c.account_id, {cols} ORDER BY {order}) = 1)"
    )


def _pull_order(spec: "ReplacementSpec", columns: Sequence[str]) -> str:
    return _order(spec, columns, "coalesce(p.source_revision, CAST(c.row_revision AS VARCHAR))", None)


def _account_day(raw: str, pulls: str, spec: "ReplacementSpec", columns: Sequence[str]) -> str:
    units = (
        # every day of a pull's window, rows or not (an empty scope), and every day it holds rows for
        "SELECT account_id, pull_id, CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY))"
        " AS DATE) AS source_date, CAST(NULL AS VARCHAR) AS row_revision FROM p"
        " WHERE window_start IS NOT NULL AND window_end IS NOT NULL"
        " UNION ALL "
        "SELECT p.account_id, p.pull_id, d.source_date, d.row_revision FROM p JOIN d"
        " ON d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id"
    )
    days = (
        f"SELECT account_id, pull_id AS data_pull_id, {DAY}, max({_REVISION}) AS row_revision"
        f" FROM {raw} GROUP BY ALL"
    )
    return (
        f"WITH p AS ({pulls}), d AS ({days}), "
        # a window day and a row day of one pull are one unit; the row revision fills the window's NULL
        f"{_ranked(units, [DAY], _pull_order(spec, columns))} "
        f"SELECT {_winner_select(columns)} FROM w JOIN {raw} AS r "
        "ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id"
        f" AND r.{DAY} IS NOT DISTINCT FROM w.{DAY}"
    )


def _object_of(revision: str) -> str:
    """The object a bucket revision ``<object>@<generation>[#p<n>]`` names (P15.21), '' for another one."""
    return f"regexp_extract({revision}, '^(.*)@[0-9]+(#p[0-9]+)?$', 1)"


def _object(raw: str, pulls: str, spec: "ReplacementSpec", columns: Sequence[str]) -> str:
    units = (
        # the object a pull read: the part of its revision before "@", or the object its rows name
        f"SELECT account_id, pull_id, {_object_of('source_revision')} AS {OBJECT},"
        " CAST(NULL AS VARCHAR) AS row_revision FROM p"
        f" WHERE {_object_of('source_revision')} <> ''"
        " UNION "
        f"SELECT p.account_id, p.pull_id, o.{OBJECT}, o.row_revision FROM p JOIN o"
        " ON o.account_id = p.account_id AND o.data_pull_id = p.data_pull_id"
        f" WHERE p.source_revision IS NULL OR {_object_of('p.source_revision')} = ''"
    )
    objects = (
        f"SELECT account_id, pull_id AS data_pull_id, {OBJECT}, max({_REVISION}) AS row_revision"
        f" FROM {raw} GROUP BY ALL"
    )
    return (
        f"WITH p AS ({pulls}), o AS ({objects}), "
        f"{_ranked(units, [OBJECT], _pull_order(spec, columns))} "
        f"SELECT {_winner_select(columns)} FROM w JOIN {raw} AS r "
        "ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id"
        f" AND r.{OBJECT} IS NOT DISTINCT FROM w.{OBJECT}"
    )


def _row_scope(
    raw: str, pulls: str, spec: "ReplacementSpec", columns: Sequence[str], scope: Sequence[str]
) -> str:
    cols = ", ".join(_q(c) for c in scope)
    row_rev = (
        f"max({_q(spec.source_revision)})"
        if spec.source_revision and spec.source_revision in columns and spec.source_revision != _REVISION
        else f"max({_REVISION})"
    )
    values = f"SELECT account_id, pull_id AS data_pull_id, {cols}, {row_rev} AS row_revision FROM {raw}"
    values += " GROUP BY ALL"
    units = (
        f"SELECT p.account_id, p.pull_id, {', '.join(f'v.{_q(c)}' for c in scope)}, v.row_revision"
        " FROM p JOIN v ON v.account_id = p.account_id AND v.data_pull_id = p.data_pull_id"
    )
    if row_rev != f"max({_REVISION})":  # a row-level revision column ranks before the pull's own revision
        order = "c.row_revision DESC NULLS LAST, " + _order(spec, (), "p.source_revision", None)
    else:
        order = _pull_order(spec, columns)
    on = " AND ".join(f"r.{_q(c)} IS NOT DISTINCT FROM w.{_q(c)}" for c in scope)
    return (
        f"WITH p AS ({pulls}), v AS ({values}), "
        f"{_ranked(units, scope, order)} "
        f"SELECT {_winner_select(columns)} FROM w JOIN {raw} AS r "
        f"ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id AND {on}"
    )
