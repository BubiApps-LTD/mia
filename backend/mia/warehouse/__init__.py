# SPDX-License-Identifier: AGPL-3.0-only

"""The warehouse (``mia.duckdb``): the only package besides the lake and the sandbox that imports DuckDB.

So far it holds the read-only integrity probe used by ``mia doctor`` (P1.14); the model graph and the
builder arrive with P1.06.
"""

from mia.warehouse.integrity import WarehouseState, inspect_warehouse

__all__ = ["Inspection", "WarehouseState", "inspect_warehouse"]
