-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store item (an app, a Play package or an App Store in-app purchase) a raw store row or a store app names
-- keys: source, item_ref
-- Store item -> store app -> project link (P14.02; U-09, V-07). Every App Store Connect and Google Play raw
-- view has store_item_ref, the item its row names (mia.warehouse.raw); project scope keeps a raw store row
-- only when this link gives its item the project (mia.mcp.sandbox.compiler).
-- Only keys the store itself reports are used (V-07): a store app and a Play package map to themselves; an
-- App Store in-app purchase ('Apple Identifier' of a sales line) maps to its parent app through the line's
-- 'Parent Identifier' = the SKU of the team app list (as hist.store_sales_versions does), and a finance line's
-- 'Apple Identifier' to the app whose price schedule lists its 'Vendor Identifier' as product_id. An item
-- that maps to more than one app gets none. project_id is the store app's confirmed binding (link.store_app;
-- NULL without a binding or on a conflict).
WITH latest_apps AS (
    -- the newest published app list of each vendor; an unchanged list reads data_pull_id (V-08)
    SELECT account_id, data_pull_id
    FROM raw.published_pulls
    WHERE source = 'app_store_connect' AND stream = 'apps'
    QUALIFY row_number() OVER (PARTITION BY account_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
sku_apps AS (
    SELECT
        a.account_id,
        a.sku,
        CASE WHEN min(a.app_id) = max(a.app_id) THEN min(a.app_id) END AS app_id
    FROM latest_apps AS l
    JOIN raw.app_store_connect__apps AS a ON a.account_id = l.account_id AND a.pull_id = l.data_pull_id
    WHERE a.sku IS NOT NULL
    GROUP BY a.account_id, a.sku
),
product_apps AS (
    SELECT
        account_id,
        product_id,
        CASE WHEN min(app_id) = max(app_id) THEN min(app_id) END AS app_id
    FROM raw.app_store_connect__price_schedules
    WHERE product_id IS NOT NULL AND app_id IS NOT NULL
    GROUP BY account_id, product_id
),
sales_lines AS (
    SELECT
        account_id,
        store_item_ref AS item_ref,
        nullif(trim(json_extract_string(fields_json, '$."Parent Identifier"')), '') AS parent_identifier
    FROM raw.app_store_connect__sales_summary_daily
    WHERE store_item_ref IS NOT NULL
),
finance_lines AS (
    SELECT
        account_id,
        store_item_ref AS item_ref,
        nullif(trim(json_extract_string(fields_json, '$."Vendor Identifier"')), '') AS vendor_identifier
    FROM raw.app_store_connect__finance_monthly
    WHERE store_item_ref IS NOT NULL
),
candidates AS (
    -- a store app (and a Play package) is its own item
    SELECT source, account_id, store_app_ref AS item_ref, store_app_ref
    FROM link.store_app
    UNION
    -- an in-app purchase line: its parent app's SKU
    SELECT 'app_store_connect', l.account_id, l.item_ref, s.app_id
    FROM sales_lines AS l
    JOIN sku_apps AS s ON s.account_id = l.account_id AND s.sku = l.parent_identifier
    WHERE s.app_id IS NOT NULL
    UNION
    -- a finance line: the app whose price schedule lists its product
    SELECT 'app_store_connect', l.account_id, l.item_ref, p.app_id
    FROM finance_lines AS l
    JOIN product_apps AS p ON p.account_id = l.account_id AND p.product_id = l.vendor_identifier
    WHERE p.app_id IS NOT NULL
),
items AS (
    SELECT
        source,
        item_ref,
        min(account_id) AS account_id,
        CASE WHEN count(DISTINCT store_app_ref) = 1 THEN min(store_app_ref) END AS store_app_ref
    FROM candidates
    WHERE item_ref IS NOT NULL
    GROUP BY source, item_ref
)
SELECT
    i.source,
    i.account_id,
    i.item_ref,
    i.store_app_ref,
    s.project_id
FROM items AS i
LEFT JOIN link.store_app AS s ON s.source = i.source AND s.store_app_ref = i.store_app_ref
