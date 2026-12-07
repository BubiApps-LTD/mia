-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per copy of a store transaction in a source feed
-- keys: provider, account_id, copy_source, copy_id
-- Which records of different feeds are the same store transaction (C-01): the RevenueCat export row, the
-- REST purchase, the REST subscription transaction (P14.11) and the webhook events of a transaction share the
-- store's transaction id. Copies are linked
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
    -- each customer's newest complete REST read (replace_scope by account x customer, P4.21); a purchase
    -- row or its marker row marks the read
    SELECT DISTINCT l.account_id, r.customer_id, l.pull_id, l.data_pull_id, l.pulled_at
    FROM raw.published_pulls AS l
    JOIN raw.revenuecat__purchases AS r ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id
    WHERE l.source = 'revenuecat' AND l.stream = 'purchases'
    QUALIFY row_number() OVER (
        PARTITION BY l.account_id, r.customer_id ORDER BY l.pulled_at DESC, l.pull_id DESC
    ) = 1
),
lists AS (
    -- every published customer list of the project; an unchanged one reads data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'revenuecat' AND stream = 'customers'
),
legacy_reads AS (
    -- a pull right after a customer list without details_read (no other purchases pull in between) is a
    -- full scan from before P4.21: it read every customer in full and wrote no marker rows, so it replaces
    -- the older read of every customer it has no row for (P4 review r1)
    SELECT account_id, pull_id, pulled_at
    FROM (
        SELECT
            e.*,
            lag(e.legacy_list) OVER (PARTITION BY e.account_id ORDER BY e.pulled_at, e.pull_id) AS after_legacy
        FROM (
            SELECT
                n.account_id, n.pull_id, n.pulled_at,
                count(c.customer_id) > 0 AND count(c.details_read) = 0 AS legacy_list, false AS is_read
            FROM lists AS n
            LEFT JOIN raw.revenuecat__customers AS c ON c.account_id = n.account_id AND c.pull_id = n.data_pull_id
            GROUP BY n.account_id, n.pull_id, n.pulled_at
            UNION ALL
            SELECT account_id, pull_id, pulled_at, NULL AS legacy_list, true AS is_read
            FROM raw.published_pulls
            WHERE source = 'revenuecat' AND stream = 'purchases'
        ) AS e
    ) AS ordered
    WHERE is_read AND coalesce(after_legacy, false)
),
current AS (
    -- the customer's newest read, unless a newer legacy full scan has no row for the customer
    SELECT *
    FROM latest_scan AS l
    WHERE NOT EXISTS (
        SELECT 1
        FROM legacy_reads AS f
        WHERE f.account_id = l.account_id
            AND (f.pulled_at > l.pulled_at OR (f.pulled_at = l.pulled_at AND f.pull_id > l.pull_id))
    )
),
listed AS (
    -- a customer that a customer list published after its read no longer has (deleted in RevenueCat, or an
    -- empty project) leaves core; a project without a customer list keeps every read
    SELECT *
    FROM current AS l
    WHERE NOT EXISTS (
        SELECT 1
        FROM lists AS n
        WHERE n.account_id = l.account_id AND n.pulled_at > l.pulled_at
            AND NOT EXISTS (
                SELECT 1
                FROM raw.revenuecat__customers AS c
                WHERE c.account_id = n.account_id AND c.pull_id = n.data_pull_id AND c.customer_id = l.customer_id
            )
    )
),
rest_copies AS (
    SELECT
        p.account_id, 'revenuecat_rest_purchase' AS copy_source, p.purchase_id AS copy_id,
        p.store_purchase_identifier AS store_transaction_id, p.store
    FROM listed AS l
    JOIN raw.revenuecat__purchases AS p
        ON p.account_id = l.account_id AND p.pull_id = l.data_pull_id AND p.customer_id = l.customer_id
    WHERE p.purchase_id IS NOT NULL
    AND NOT EXISTS (
        -- a newer read holds the same purchase under another customer (a transfer): the newest observation
        -- wins until the old customer is read again (P4 review r1)
        SELECT 1
        FROM raw.published_pulls AS q
        JOIN raw.revenuecat__purchases AS o ON o.account_id = q.account_id AND o.pull_id = q.data_pull_id
        WHERE q.source = 'revenuecat' AND q.stream = 'purchases' AND o.account_id = p.account_id
            AND o.purchase_id = p.purchase_id
            AND (q.pulled_at > l.pulled_at
                OR (q.pulled_at = l.pulled_at AND q.pull_id > l.pull_id))
    )
),
st_reads AS (
    -- each customer's complete REST subscription-transaction reads (P14.11): a transaction row or its marker
    SELECT DISTINCT l.account_id, r.customer_id, l.pull_id, l.data_pull_id, l.pulled_at
    FROM raw.published_pulls AS l
    JOIN raw.revenuecat__subscription_transactions AS r
        ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id
    WHERE l.source = 'revenuecat' AND l.stream = 'subscription_transactions'
),
st_listed AS (
    -- the customer's newest read, unless a customer list published after it no longer has the customer
    SELECT *
    FROM st_reads AS l
    WHERE NOT EXISTS (
        SELECT 1
        FROM st_reads AS o
        WHERE o.account_id = l.account_id AND o.customer_id = l.customer_id
            AND (o.pulled_at > l.pulled_at OR (o.pulled_at = l.pulled_at AND o.pull_id > l.pull_id))
    )
    AND NOT EXISTS (
        SELECT 1
        FROM lists AS n
        WHERE n.account_id = l.account_id AND n.pulled_at > l.pulled_at
            AND NOT EXISTS (
                SELECT 1
                FROM raw.revenuecat__customers AS c
                WHERE c.account_id = n.account_id AND c.pull_id = n.data_pull_id AND c.customer_id = l.customer_id
            )
    )
),
subscription_copies AS (
    SELECT
        t.account_id, 'revenuecat_rest_subscription_transaction' AS copy_source, t.transaction_id AS copy_id,
        t.transaction_id AS store_transaction_id, t.store
    FROM st_listed AS l
    JOIN raw.revenuecat__subscription_transactions AS t
        ON t.account_id = l.account_id AND t.pull_id = l.data_pull_id AND t.customer_id = l.customer_id
    WHERE t.transaction_id IS NOT NULL
    AND NOT EXISTS (
        -- a newer read holds the same transaction under another customer: the newest observation wins
        SELECT 1
        FROM raw.published_pulls AS q
        JOIN raw.revenuecat__subscription_transactions AS o
            ON o.account_id = q.account_id AND o.pull_id = q.data_pull_id
        WHERE q.source = 'revenuecat' AND q.stream = 'subscription_transactions' AND o.account_id = t.account_id
            AND o.transaction_id = t.transaction_id
            AND (q.pulled_at > l.pulled_at OR (q.pulled_at = l.pulled_at AND q.pull_id > l.pull_id))
    )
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
    SELECT * FROM subscription_copies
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
