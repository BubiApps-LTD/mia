# SPDX-License-Identifier: AGPL-3.0-only

"""Alembic environment of ``state.sqlite``: online only, on the connection ``mia.state.migrations`` passes."""

from alembic import context

from mia.state.schema import metadata

connection = context.config.attributes.get("connection")
if connection is None or context.is_offline_mode():
    raise RuntimeError("state migrations run only through mia.state.migrations (online, with a connection)")

context.configure(
    connection=connection,
    target_metadata=metadata,
    transactional_ddl=True,
    transaction_per_migration=True,
    render_as_batch=True,
)
with context.begin_transaction():
    context.run_migrations()
