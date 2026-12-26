# SPDX-License-Identifier: AGPL-3.0-only

"""The catalog of the ``raw`` layer (P14.19): every raw pull view and its ``__current`` view is documented.

Agents read ``raw.<source>__<stream>`` when no model covers what they need, so a raw view needs the same
catalog entry as a model table: description, grain, keys, replacement rule, a description for every column
and, for the streams that keep a source line as JSON (``fields_json``), the JSON keys with their type and
text format. ``complete_raw_catalog`` builds that entry for every declared stream from four inputs:

- the stream's declaration in ``connector.yaml``: ``caveats`` is the description, ``replacement`` (mode,
  scope, source revision) and ``restatement_days`` render the grain and ``restatement_window``;
- a catalog file ``warehouse/catalog/raw/<source>__<stream>.yaml`` when the stream has one: whatever it
  states wins (description, grain, keys, pitfalls, columns, ``json_fields``); a raw file may leave out
  ``columns``, which are then taken from the glossary;
- the column glossary ``warehouse/catalog/raw/_columns/<source>.yaml`` (and ``common.yaml``): one
  description per column name, or per ``<stream>.<column>`` where a stream differs;
- ``PROVENANCE``: the fixed provenance columns every lake file has, described once in code.

The ``__current`` view (``mia.warehouse.raw_current``, P14.18) has the raw view's columns and JSON keys; its
grain and keys are those of the rows the replacement rule leaves current. A raw view no shipped connector
or the demo declares (a stream retired since its pulls, or a test's own stream) gets an entry that says so,
its columns described from the glossary or as unclassified source columns, so a rebuild over an old lake
still publishes. A declared view is held to its documented columns: a column the declaration, its file and
the glossary do not cover fails ``publish_catalog`` (``mia.warehouse.catalog.undocumented``).

Everything here is documentation; nothing computes a value (U-01).
"""

import functools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import yaml

from mia.warehouse.catalog import (
    ALWAYS,
    RAW,
    Catalog,
    CatalogColumn,
    CatalogError,
    Dataset,
    JsonField,
    column_from_mapping,
)
from mia.warehouse.raw_current import CURRENT_SUFFIX, current_view, superseded_pitfall

if TYPE_CHECKING:  # connectors load lazily
    import pyarrow as pa

    from mia.connectors.base.spec import ReplacementSpec

GLOSSARY_DIR: Final = "_columns"
"""``warehouse/catalog/raw/_columns``: the column glossary; ``load_catalog`` skips ``_`` folders."""
COMMON: Final = "common"
PUBLISHED_PULLS: Final = "raw.published_pulls"
STORE_ITEM_REF: Final = "store_item_ref"

PROVENANCE: Final[Mapping[str, str]] = {
    "source": "Connector id of the source the pull read (the <source> of the view name).",
    "stream": "The stream of the source the pull read (the <stream> of the view name).",
    "account_id": (
        "The lake account the pull read: the source account, project, property or app the connection"
        " names (ids only; core.connections and meta.pulls name the connection)."
    ),
    "pulled_at": "When MIA made the pull the row comes from (UTC).",
    "pull_id": (
        "The pull the row comes from; raw.published_pulls lists every published pull with its window,"
        " revision and data_pull_id."
    ),
    "source_revision": (
        "The revision the pull declared for its scope (e.g. a Play object generation or a report's"
        " processing date); NULL for a stream that ranks its pulls by pulled_at. In a __current view of a"
        " replace_scope or keyed_upsert stream, that of the winning pull."
    ),
    "source_date": "The day the row belongs to, in source_tz (the source's own calendar day).",
    "source_tz": (
        "The IANA time zone of source_date, as the source reports its days; Etc/GMT+N and Etc/GMT-N zones "
        "have the inverted POSIX sign (Etc/GMT-3 is UTC+03:00)."
    ),
    "object_name": "The report file (Cloud Storage object name) the line was read from.",
    "report_month": "The report month of the file, YYYY-MM (a cumulative file: the line's own month).",
    "package_name": (
        "The Android package of the line: from the file name of a per-app file, else from the line's own"
        " package cell; NULL for a line that names no app (e.g. an earnings fee line)."
    ),
    "dimension": (
        "The breakdown of a statistics file from its name (overview, country, app_version, carrier,"
        " device, language, os_version, traffic_source); NULL for files without one."
    ),
    "line_number": "The line's number in the file (the header is line 1).",
    "fields_json": (
        "The line's cells as a JSON object keyed by the source's column headers, every value text as the"
        " source wrote it; json_fields documents the keys, their types and text formats."
    ),
    STORE_ITEM_REF: (
        "The store item the row names (Play package or App Store app id), from the stream's declared app"
        " keys; NULL when the row names none. Project scope filters the view on it (P14.02)."
    ),
}
"""The provenance and bookkeeping columns MIA adds or every pull of a kind has, described once."""

RETIRED_PITFALL: Final = (
    "No shipped connector declares this stream: its columns are not classified or explained."
)
RETIRED_DESCRIPTION: Final = (
    "Raw pull view of {stream}, a stream no shipped connector declares (retired since its pulls, or written"
    " by a test or an older version); kept as the audit trail (U-04), without a column catalog."
)
RETIRED_COLUMN: Final = "A column of {stream} as its pull wrote it; no shipped connector documents it."
DEMO_DESCRIPTION: Final = (
    "A stream the demo data set writes (mia demo) and no connector pulls; models read it so the demo builds."
)


@dataclass(frozen=True)
class StreamDoc:
    """What a stream's declaration says about its rows."""

    caveats: str | None
    replacement: "ReplacementSpec | None"
    restatement_days: int = 0


@dataclass(frozen=True)
class RawDocs:
    """The declarations and the glossary ``complete_raw_catalog`` documents the raw layer from."""

    schemas: "Mapping[str, pa.Schema]"
    """``<source>__<stream>`` → declared raw schema (``mia.warehouse.raw.declared_raw_schemas``)."""
    streams: Mapping[str, StreamDoc]
    app_keys: Mapping[str, Sequence[str]] = field(default_factory=dict)
    glossary: Mapping[str, Mapping[str, CatalogColumn]] = field(default_factory=dict)
    """``<source>`` or ``common`` → ``<column>`` or ``<stream>.<column>`` → its documentation."""
    files: Mapping[str, Dataset] = field(default_factory=dict)
    """The shipped ``raw`` catalog files (``raw.<view>`` → entry): the raw layer is documented with the
    connectors, so a catalog without them (a test's own) still gets them; a catalog's own file wins."""

    @classmethod
    def default(cls, root: Path | None = None) -> "RawDocs":
        """The shipped connectors' declarations and the glossary of ``root`` (default: ``catalog_dir()``)."""
        from mia.connectors.registry import raw_app_keys, raw_stream_docs
        from mia.warehouse.catalog import catalog_dir, load_catalog
        from mia.warehouse.raw import declared_raw_schemas

        folder = root if root is not None else catalog_dir()
        streams = {
            view: StreamDoc(caveats, spec, days) for view, (caveats, spec, days) in raw_stream_docs().items()
        }
        return cls(
            declared_raw_schemas(),
            streams,
            raw_app_keys(),
            load_glossary(folder),
            {k: v for k, v in load_catalog(folder).datasets.items() if v.layer == RAW},
        )

    def columns(self, view: str) -> tuple[str, ...]:
        """The columns of the declared view: its own, the provenance ones and ``store_item_ref``."""
        from mia.lake.writer import LakeWriter

        names = [f.name for f in LakeWriter.output_schema(self.schemas[view])]
        if view in self.app_keys:
            names.append(STORE_ITEM_REF)
        return tuple(names)


# --- the glossary -----------------------------------------------------------------------------------------


def load_glossary(root: Path) -> dict[str, dict[str, CatalogColumn]]:
    """``raw/_columns/<source>.yaml`` files: ``columns:`` maps a column (or ``<stream>.<column>``) to its
    description, or to a mapping with the column keys of a catalog file."""
    folder = root / RAW / GLOSSARY_DIR
    out: dict[str, dict[str, CatalogColumn]] = {}
    problems: list[str] = []
    for path in sorted(folder.glob("*.y*ml")) if folder.is_dir() else []:
        try:
            out[path.stem] = dict(
                _parse_glossary(path.relative_to(root).as_posix(), path.read_text(encoding="utf-8"))
            )
        except CatalogError as exc:
            problems.extend(exc.problems)
    if problems:
        raise CatalogError(problems)
    return out


@functools.lru_cache(maxsize=256)
def _parse_glossary(where: str, text: str) -> tuple[tuple[str, CatalogColumn], ...]:
    """The entries of a glossary file with this content; parsed again only when the text changes (a failure
    is never kept)."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise CatalogError([f"{where}: invalid YAML ({exc.__class__.__name__})"]) from exc
    columns = data.get("columns") if isinstance(data, Mapping) else None
    if not isinstance(columns, Mapping) or set(data) - {"columns"}:
        raise CatalogError([f"{where}: a glossary file holds one `columns:` mapping"])
    problems: list[str] = []
    entries: dict[str, CatalogColumn] = {}
    for key, value in columns.items():
        name = str(key).strip().lower()
        stream, _, column = name.rpartition(".")
        spec: Mapping[str, Any] = value if isinstance(value, Mapping) else {"description": value}
        parsed = column_from_mapping(where, {**spec, "name": column}, problems, table=stream or "raw")
        if parsed is not None:
            entries[name] = parsed
    if problems:
        raise CatalogError(problems)
    return tuple(entries.items())


def _glossary_column(docs: RawDocs, source: str, stream: str, name: str) -> CatalogColumn | None:
    for scope, key in (
        (source, f"{stream}.{name}"),
        (source, name),
        (COMMON, f"{source}.{name}"),
        (COMMON, name),
    ):
        found = docs.glossary.get(scope, {}).get(key)
        if found is not None:
            return replace(found, name=name)
    text = PROVENANCE.get(name)
    return CatalogColumn(name=name, description=text) if text else None


# --- the replacement rule in words ------------------------------------------------------------------------


def _scope_words(scope: Sequence[str]) -> str:
    return " and ".join("account_id" if s == "account" else s for s in scope) or "account_id"


def replacement_text(stream: StreamDoc) -> str:
    """The stream's replacement rule as a sentence (the ``restatement_window`` of its views)."""
    spec = stream.replacement
    if spec is None:
        return "written once by the demo data set; no later pull replaces its rows"
    mode, scope = str(spec.mode), tuple(spec.scope)
    rank = (
        f"pulls rank by source_revision ({spec.source_revision}), then pulled_at"
        if spec.source_revision
        else "pulls rank by pulled_at"
    )
    if mode == "append":
        text = "append: every pull's rows are kept and no pull replaces another's"
    elif mode == "keyed_upsert":
        text = (
            f"keyed_upsert by {_scope_words(scope)}: per account and key the newest pull's row wins and a"
            f" key absent from a newer pull keeps its older row; {rank}"
        )
    elif scope == ("account",):
        text = (
            "replace_scope [account]: every pull is a full snapshot and the newest pull of the account"
            f" replaces the older ones; {rank}"
        )
    elif scope == ("account", "source_date"):
        text = (
            "replace_scope [account, source_date]: per account and source_date the newest pull covering the"
            f" day replaces the older pulls' rows, and an empty pull blanks the days of its window; {rank}"
        )
    elif scope == ("account", "object_name"):
        text = (
            "replace_scope [account, object_name]: per account and object_name the pull with the newest"
            " source_revision (the object's generation) wins and replaces the older pulls' lines in full;"
            " an empty newer generation leaves the object without lines"
        )
    else:
        text = (
            f"replace_scope [{', '.join(scope)}]: per {_scope_words(scope)} the newest pull holding rows for"
            f" it replaces the older pulls' rows; a pull without rows blanks nothing; {rank}"
        )
    if stream.restatement_days > 0:
        text += f". The last {stream.restatement_days} days are pulled again on every run"
    return text


def _keys(stream: StreamDoc, columns: Sequence[str], *, current: bool) -> tuple[str, ...]:
    spec = stream.replacement
    scope = [] if spec is None or str(spec.mode) == "append" else [s for s in spec.scope if s != "account"]
    keys = ["account_id"] if current else ["account_id", "pull_id"]
    keys += scope
    if "object_name" in scope and "line_number" in columns:
        keys.append("line_number")
    return tuple(k for k in dict.fromkeys(keys) if k in columns)


def _grain(stream: StreamDoc, view: str, *, current: bool) -> str:
    if current:
        return (
            f"one row per source record of raw.{view} that the replacement rule leaves current (the rows of"
            " superseded pulls are left out)"
        )
    name = view.replace("__", "/", 1)
    return f"one row per source record per published pull of {name}; superseded pulls' rows are kept"


# --- completing the catalog -------------------------------------------------------------------------------


def _columns(
    docs: RawDocs, view: str, names: Sequence[str], file: Dataset | None, *, retired: bool
) -> tuple[CatalogColumn, ...]:
    source, _, stream = view.partition("__")
    out = []
    for name in names:
        documented = file.column(name) if file is not None and file.columns else None
        documented = documented or _glossary_column(docs, source, stream, name)
        if documented is None and retired:
            documented = CatalogColumn(name=name, description=RETIRED_COLUMN.format(stream=view))
        if documented is not None:
            out.append(documented)
    return tuple(out)


def _raw_entry(docs: RawDocs, view: str, file: Dataset | None) -> Dataset:
    source, _, stream = view.partition("__")
    doc = docs.streams.get(view, StreamDoc(DEMO_DESCRIPTION, None))
    names = docs.columns(view)
    if file is not None and file.columns:
        columns = file.columns  # a complete file is the documentation, held to the view as before (P14.09)
    else:
        columns = _columns(docs, view, names, file, retired=False)
    pitfall = superseded_pitfall(f"raw.{view}") if doc.replacement is not None else None
    generated = Dataset(
        name=f"raw.{view}",
        description=" ".join((doc.caveats or DEMO_DESCRIPTION).split()),
        grain=_grain(doc, view, current=False),
        keys=_keys(doc, [c.name for c in columns], current=False),
        columns=columns,
        sources=(f"{source}/{stream}",),
        pitfalls=(pitfall,) if pitfall else (),
        restatement_window=replacement_text(doc),
        path=f"connectors/{source}/connector.yaml",
        pitfall_tags=((pitfall, (ALWAYS,)),) if pitfall else (),  # table-wide (P14.22)
    )
    if file is None:
        return generated
    pitfalls = file.pitfalls or generated.pitfalls
    if pitfall and pitfall not in pitfalls:
        pitfalls = (pitfall, *pitfalls)
    return replace(
        file,
        columns=columns,
        sources=file.sources or generated.sources,
        pitfalls=pitfalls,
        restatement_window=file.restatement_window or generated.restatement_window,
        pitfall_tags=file.pitfall_tags + generated.pitfall_tags,
    )


def _current_entry(docs: RawDocs, view: str, raw: Dataset) -> Dataset:
    doc = docs.streams[view]
    pitfall = superseded_pitfall(raw.name)
    return replace(
        raw,
        name=f"raw.{current_view(view)}",
        description=(
            f"The rows of raw.{view} that the stream's replacement rule leaves current, one per source"
            f" record, with the raw view's columns ({raw.description})"
        ),
        grain=_grain(doc, view, current=True),
        keys=_keys(doc, [c.name for c in raw.columns], current=True),
        pitfalls=tuple(p for p in raw.pitfalls if p != pitfall),
        path=raw.path,
    )


def _retired_entry(docs: RawDocs, view: str, physical: Sequence[str]) -> Dataset:
    source, _, stream = view.removesuffix(CURRENT_SUFFIX).partition("__")
    columns = _columns(docs, view, physical, None, retired=True)
    return Dataset(
        name=f"raw.{view}",
        description=RETIRED_DESCRIPTION.format(stream=f"{source}/{stream}"),
        grain=f"one row per source record per published pull of {source}/{stream}",
        keys=tuple(k for k in ("account_id", "pull_id") if k in physical) or (columns[0].name,),
        columns=columns,
        pitfalls=(RETIRED_PITFALL,),
        pitfall_tags=((RETIRED_PITFALL, (ALWAYS,)),),
        restatement_window="unknown: no shipped connector declares the stream's replacement rule",
        path="(no catalog file)",
    )


def complete_raw_catalog(
    catalog: Catalog,
    docs: RawDocs | None = None,
    physical: Mapping[str, Mapping[str, str]] | None = None,
) -> Catalog:
    """``catalog`` with an entry for every declared raw view, its ``__current`` view and every other raw
    view in ``physical`` (``<layer>.<table>`` → columns of the warehouse being published).

    With ``physical``, only the raw views the warehouse holds get entries (``mia.warehouse.raw.attach_lake``
    creates every declared view, a stand-in when it has no pull); a warehouse without raw views gets none."""
    if physical is not None and not any(t.partition(".")[0] == RAW for t in physical):
        return catalog
    docs = docs if docs is not None else RawDocs.default()
    files = {**docs.files, **{k: v for k, v in catalog.datasets.items() if v.layer == RAW}}
    datasets = dict(catalog.datasets)
    present = None if physical is None else {t for t in physical if t.partition(".")[0] == RAW}
    if PUBLISHED_PULLS in files and (present is None or PUBLISHED_PULLS in present):
        datasets[PUBLISHED_PULLS] = files[PUBLISHED_PULLS]
    for view in sorted(docs.schemas):
        if present is not None and f"raw.{view}" not in present:
            continue  # the warehouse being published does not hold the view (attach_lake makes them all)
        raw = _raw_entry(docs, view, files.get(f"raw.{view}"))
        datasets[raw.name] = raw
        stream = docs.streams.get(view)
        if stream is not None and stream.replacement is not None:
            current = f"raw.{current_view(view)}"
            datasets[current] = files.get(current) or _current_entry(docs, view, raw)
    for table, columns in sorted((physical or {}).items()):
        if table.partition(".")[0] == RAW and table not in datasets and table != PUBLISHED_PULLS:
            datasets[table] = _retired_entry(docs, table.partition(".")[2], list(columns))
    return Catalog({k: datasets[k] for k in sorted(datasets)})


__all__ = [
    "PROVENANCE",
    "JsonField",
    "RawDocs",
    "StreamDoc",
    "complete_raw_catalog",
    "load_glossary",
    "replacement_text",
]
