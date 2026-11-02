# SPDX-License-Identifier: AGPL-3.0-only

"""The model graph of ``warehouse/sql`` (T-04): one model per file, dependencies read from the SQL.

A model is ``warehouse/sql/<layer>/<name>.sql`` and builds the table ``<layer>.<name>`` (layers ``core``,
``hist``, ``link``, ``meta``). The file is one SELECT that starts with a comment header::

    -- grain: one row per campaign and source day
    -- keys: source_date, campaign_id
    -- partition: source_date

``grain`` and ``keys`` are required (``catalog:check`` compares them with the catalog). ``partition`` is
optional and must be one of the keys: it declares the model **partition-local**, i.e. the rows of one
partition value depend only on the input rows with the same value of that column, so an incremental run
recomputes only the changed values. A model without it is rebuilt in full whenever an input changes.

Inputs are the ``<schema>.<table>`` references of the SQL (comments and string literals ignored): other
models form the graph edges; anything else (``raw.<source>__<stream>`` views over the lake, tables the
writer fills from Python) is an external input. A cycle, an unknown layer or header, a partition column
outside the keys and a nondeterministic function (``now()``, ``random()``, ``uuid()``…) are rejected at
load time, so every model is a pure function of its inputs (T-04).
"""

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

LAYERS: Final = ("core", "hist", "link", "meta")
INPUT_SCHEMAS: Final = ("raw", *LAYERS)
HEADER_KEYS: Final = ("grain", "keys", "partition")

_IDENT: Final = re.compile(r"[a-z][a-z0-9_]*")
_HEADER: Final = re.compile(r"^\s*--\s*([A-Za-z_]+)\s*:\s*(.*?)\s*$")
_STRIP: Final = re.compile(r"--[^\n]*|/\*.*?\*/|'(?:[^']|'')*'", re.S)
_REF: Final = re.compile(r"\b(" + "|".join(INPUT_SCHEMAS) + r")\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)\b", re.I)
_CALL: Final = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_WORD: Final = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\b")
NONDETERMINISTIC_CALLS: Final = frozenset(
    {
        "now",
        "get_current_time",
        "get_current_timestamp",
        "transaction_timestamp",
        "statement_timestamp",
        "random",
        "setseed",
        "uuid",
        "gen_random_uuid",
        "uuidv4",
        "uuidv7",
        "nextval",
        "currval",
    }
)
NONDETERMINISTIC_WORDS: Final = frozenset(
    {"current_timestamp", "current_date", "current_time", "localtimestamp", "localtime"}
)


class GraphError(ValueError):
    """A model file or a set of models that does not form a valid, deterministic graph."""


@dataclass(frozen=True)
class Model:
    name: str
    """Qualified table name, ``<layer>.<table>``."""
    sql: str
    grain: str
    keys: tuple[str, ...]
    partition: str | None
    inputs: frozenset[str]
    """Every ``<schema>.<table>`` the SQL references (models and external inputs)."""

    @property
    def layer(self) -> str:
        return self.name.split(".", 1)[0]

    @property
    def table(self) -> str:
        return self.name.split(".", 1)[1]


def _header(sql: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in sql.splitlines():
        if not line.strip():
            continue
        if not line.lstrip().startswith("--"):
            break
        m = _HEADER.match(line)
        if m and m.group(1).lower() in HEADER_KEYS:
            found[m.group(1).lower()] = m.group(2)
    return found


def parse_model(name: str, sql: str) -> Model:
    """Validate one model's text and read its header and inputs."""
    layer, _, table = name.partition(".")
    if layer not in LAYERS or not _IDENT.fullmatch(table):
        raise GraphError(f"{name}: a model is <layer>.<table> with layer in {', '.join(LAYERS)}")
    header = _header(sql)
    grain = header.get("grain", "")
    keys = tuple(k.strip() for k in header.get("keys", "").split(",") if k.strip())
    if not grain or not keys:
        raise GraphError(f"{name}: the header needs '-- grain:' and '-- keys:' lines")
    partition = header.get("partition") or None
    if partition is not None and partition not in keys:
        raise GraphError(f"{name}: partition column {partition!r} must be one of the keys {', '.join(keys)}")
    code = _STRIP.sub(" ", sql)
    bad = sorted(
        {w.lower() for w in _CALL.findall(code) if w.lower() in NONDETERMINISTIC_CALLS}
        | {w.lower() for w in _WORD.findall(code) if w.lower() in NONDETERMINISTIC_WORDS}
    )
    if bad:
        raise GraphError(f"{name}: nondeterministic function(s) {', '.join(bad)} (T-04)")
    inputs = frozenset(f"{s.lower()}.{t.lower()}" for s, t in _REF.findall(code))
    if name in inputs:
        raise GraphError(f"{name}: a model cannot read its own table")
    return Model(name, sql, grain, keys, partition, inputs)


@dataclass(frozen=True)
class ModelGraph:
    models: Mapping[str, Model]
    order: tuple[str, ...]
    """Topological order; ties broken by name, so the order is the same on every run."""

    def deps(self, name: str) -> tuple[str, ...]:
        """The models ``name`` reads (graph edges)."""
        return tuple(sorted(i for i in self.models[name].inputs if i in self.models))

    def externals(self, name: str) -> tuple[str, ...]:
        """The non-model relations ``name`` reads (raw views, tables written from Python)."""
        return tuple(sorted(i for i in self.models[name].inputs if i not in self.models))

    def downstream(self, names: Iterable[str]) -> frozenset[str]:
        """``names`` and every model that reads them, directly or indirectly."""
        found = set(names)
        for name in self.order:
            if self.models[name].inputs & found:
                found.add(name)
        return frozenset(found)


def build_graph(models: Iterable[Model]) -> ModelGraph:
    by_name: dict[str, Model] = {}
    for m in models:
        if m.name in by_name:
            raise GraphError(f"{m.name}: defined twice")
        by_name[m.name] = m
    pending = {n: {i for i in m.inputs if i in by_name} for n, m in by_name.items()}
    order: list[str] = []
    while pending:
        ready = sorted(n for n, deps in pending.items() if not deps)
        if not ready:
            raise GraphError(f"model cycle among {', '.join(sorted(pending))}")
        for n in ready:
            order.append(n)
            del pending[n]
        for deps in pending.values():
            deps.difference_update(ready)
    return ModelGraph(by_name, tuple(order))


def load_models(root: Path) -> ModelGraph:
    """Every ``<root>/<layer>/<table>.sql``; an empty or missing folder is an empty graph."""
    models = []
    if root.is_dir():
        for path in sorted(root.rglob("*.sql")):
            rel = path.relative_to(root)
            if len(rel.parts) != 2:
                raise GraphError(f"{rel}: models live at <layer>/<table>.sql")
            models.append(parse_model(f"{rel.parts[0]}.{path.stem}", path.read_text(encoding="utf-8")))
    return build_graph(models)


_PACKAGED: Final = Path(__file__).resolve().parents[1] / "_warehouse_sql"
_SOURCE_TREE: Final = Path(__file__).resolve().parents[3] / "warehouse" / "sql"


def models_dir() -> Path:
    """The packaged models when installed with them, else ``warehouse/sql`` of the source tree."""
    return _PACKAGED if _PACKAGED.is_dir() else _SOURCE_TREE


def models_digest(root: Path | None = None) -> str:
    """SHA-256 over the model files: which model version built a generation (P10.05 backups record it and
    P10.06 rebuilds the warehouse in the background when an upgrade changed it)."""
    folder = root if root is not None else models_dir()
    digest = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*.sql") if p.is_file()):
        digest.update(path.relative_to(folder).as_posix().encode() + b"\x00")
        digest.update(path.read_bytes())
    return digest.hexdigest()
