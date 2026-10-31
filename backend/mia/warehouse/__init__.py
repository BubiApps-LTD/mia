# SPDX-License-Identifier: AGPL-3.0-only

"""The warehouse (``mia.duckdb``): the only package besides the lake and the sandbox that imports DuckDB.

``graph`` loads the model graph of ``warehouse/sql``, ``builder`` runs it (full build and incremental runs
of changed partitions, P1.06), ``raw`` creates the ``raw`` views over the lake and rebuilds the warehouse
from scratch, and ``integrity`` is the read-only probe used by ``mia doctor`` (P1.14).
"""

from mia.warehouse.builder import ALL, RunReport, WarehouseBuilder
from mia.warehouse.graph import GraphError, Model, ModelGraph, build_graph, load_models, parse_model
from mia.warehouse.integrity import Inspection, WarehouseState, inspect_warehouse
from mia.warehouse.raw import WarehouseBusyError, attach_lake, rebuild_warehouse

__all__ = [
    "ALL",
    "GraphError",
    "Inspection",
    "Model",
    "ModelGraph",
    "RunReport",
    "WarehouseBuilder",
    "WarehouseBusyError",
    "WarehouseState",
    "attach_lake",
    "build_graph",
    "inspect_warehouse",
    "load_models",
    "parse_model",
    "rebuild_warehouse",
]
