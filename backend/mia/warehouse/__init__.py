# SPDX-License-Identifier: AGPL-3.0-only

"""The warehouse (``mia.duckdb``): the only package besides the lake and the sandbox that imports DuckDB.

``graph`` loads the model graph of ``warehouse/sql``, ``builder`` runs it (full build and incremental runs
of changed partitions, P1.06), ``raw`` creates the ``raw`` views over the lake and rebuilds the warehouse
from scratch, ``catalog`` loads ``warehouse/catalog`` into ``meta.datasets``/``meta.columns`` (P1.07), and
``integrity`` is the read-only probe used by ``mia doctor`` (P1.14).
"""

from mia.warehouse.builder import ALL, RunReport, WarehouseBuilder
from mia.warehouse.catalog import (
    Catalog,
    CatalogColumn,
    CatalogError,
    Dataset,
    catalog_dir,
    load_catalog,
    publish_catalog,
    undocumented,
)
from mia.warehouse.graph import GraphError, Model, ModelGraph, build_graph, load_models, parse_model
from mia.warehouse.integrity import Inspection, WarehouseState, inspect_warehouse
from mia.warehouse.raw import WarehouseBusyError, attach_lake, rebuild_warehouse

__all__ = [
    "ALL",
    "Catalog",
    "CatalogColumn",
    "CatalogError",
    "Dataset",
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
    "catalog_dir",
    "inspect_warehouse",
    "load_catalog",
    "load_models",
    "parse_model",
    "publish_catalog",
    "rebuild_warehouse",
    "undocumented",
]
