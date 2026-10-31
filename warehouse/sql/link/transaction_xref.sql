-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per copy of a store transaction in a source feed
-- keys: provider, account_id, copy_source, copy_id
-- Which records of different feeds are the same store transaction (C-01): the RevenueCat export row, the
-- REST purchase and the webhook events of a transaction share the store's transaction id. Copies are linked
-- only through that id as the sources report it (V-07); a copy without one is marked unresolved, a store
-- transaction seen in one feed only is single. The agent picks the basis; no copy is dropped or merged
-- here. project_id comes from the rc_project binding (U-09).
WITH export_copies AS (
    SELECT DISTINCT
        account_id, 'revenuecat_export' AS copy_source, store_transaction_id AS copy_id, store_transaction_id,
        store
    FROM raw.revenuecat__transactions
),
latest_scan AS (
    SELECT account_id, data_pull_id
    FROM raw.published_pulls
    WHERE source = 'revenuecat' AND stream = 'purchases'
    QUALIFY row_number() OVER (PARTITION BY account_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
rest_copies AS (
    SELECT
        p.account_id, 'revenuecat_rest_purchase' AS copy_source, p.purchase_id AS copy_id,
        p.store_purchase_identifier AS store_transaction_id, p.store
    FROM latest_scan AS l
    JOIN raw.revenuecat__purchases AS p ON p.account_id = l.account_id AND p.pull_id = l.data_pull_id
),
webhook_copies AS (
    SELECT DISTINCT
        account_id, 'revenuecat_webhook' AS copy_source, event_id AS copy_id,
        transaction_id AS store_transaction_id, lower(store) AS store
    FROM raw.revenuecat__webhook_events
    WHERE event_type <> 'TEST'
),
copies AS (
    SELECT * FROM export_copies
    UNION ALL
    SELECT * FROM rest_copies
    UNION ALL
    SELECT * FROM webhook_copies
),
linked AS (
    SELECT
        c.*,
        count(DISTINCT c.copy_source) OVER (PARTITION BY c.account_id, c.store_transaction_id) AS feeds
    FROM copies AS c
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
    'revenuecat' AS provider,
    l.account_id AS account_id,
    l.copy_source AS copy_source,
    l.copy_id AS copy_id,
    l.store_transaction_id AS store_transaction_id,
    l.store AS store,
    CASE
        WHEN l.store_transaction_id IS NULL THEN 'unresolved'
        WHEN l.feeds > 1 THEN 'matched'
        ELSE 'single'
    END AS resolution,
    p.project_id AS project_id
FROM linked AS l
LEFT JOIN rc_projects AS p ON p.source = 'revenuecat' AND p.account_id = l.account_id
