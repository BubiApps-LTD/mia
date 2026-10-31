-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per revenue provider event
-- keys: provider, account_id, event_id
-- Immutable subscription lifecycle events (append): every event of every complete pull, an event seen in
-- several pulls once. Amounts are as the provider reports them: a refund is a negative price in the
-- currency of the purchase (V-04). project_id comes from the rc_project binding (U-09).
WITH events AS (
    SELECT
        source, account_id, event_id, event_type, occurred_at, source_date, app_user_id, app_ref,
        store, product_id, price, currency, country, first_seen_at, pulled_at, pull_id
    FROM raw.revenuecat__events
    QUALIFY row_number() OVER (PARTITION BY source, account_id, event_id ORDER BY pulled_at, pull_id) = 1
),
rc_projects AS (
    SELECT
        source,
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'rc_project'
    GROUP BY source, selector_value
)
SELECT
    e.source AS provider,
    e.account_id AS account_id,
    e.event_id AS event_id,
    e.event_type AS event_type,
    e.occurred_at AS occurred_at,
    e.source_date AS source_date,
    e.app_user_id AS user_key,
    e.app_ref AS store_app_ref,
    e.store AS store,
    e.product_id AS product_id,
    e.price AS price,
    e.currency AS currency,
    e.country AS country,
    e.first_seen_at AS first_seen_at,
    p.project_id AS project_id,
    e.pulled_at AS pulled_at,
    e.pull_id AS pull_id
FROM events AS e
LEFT JOIN rc_projects AS p ON p.source = e.source AND p.account_id = e.account_id
