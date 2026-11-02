# SPDX-License-Identifier: AGPL-3.0-only

"""The warehouse (``mia.duckdb``): the only package besides the lake and the sandbox that imports DuckDB.

``graph`` loads the model graph of ``warehouse/sql``, ``builder`` runs it (full build and incremental runs
of changed partitions, P1.06), ``raw`` creates the ``raw`` views over the lake and rebuilds the warehouse
from scratch, ``catalog`` loads ``warehouse/catalog`` into ``meta.datasets``/``meta.columns`` (P1.07),
``projects`` publishes the project model the models derive ``project_id`` from (P1.08), ``lakemeta``
publishes ``meta.pulls``/``meta.retention_log`` from the lake records (P1.15), and ``integrity``
is the read-only probe used by ``mia doctor`` (P1.14). ``generations`` publishes read-only generations of
``mia.duckdb`` for the query worker and ``worker`` is that worker process (P1.09, T-01).
"""

from mia.warehouse.builder import ALL, RunReport, WarehouseBuilder
from mia.warehouse.capabilities import publish_capabilities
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
from mia.warehouse.generations import GenerationPublisher, publish_warehouse
from mia.warehouse.graph import GraphError, Model, ModelGraph, build_graph, load_models, parse_model
from mia.warehouse.integrity import Inspection, WarehouseState, inspect_warehouse
from mia.warehouse.lakemeta import publish_lake_meta
from mia.warehouse.projects import publish_projects
from mia.warehouse.raw import WarehouseBusyError, attach_lake, rebuild_warehouse

__all__ = [
    "ALL",
    "Catalog",
    "CatalogColumn",
    "CatalogError",
    "Dataset",
    "GenerationPublisher",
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
    "publish_capabilities",
    "publish_catalog",
    "publish_lake_meta",
    "publish_projects",
    "publish_warehouse",
    "rebuild_warehouse",
    "undocumented",
]
