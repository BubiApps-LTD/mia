-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per line of a store sales report file
-- keys: source, account_id, report_type, source_date, line_number
-- Store sales lines exactly as the store reports them (C-04 App Store Connect SALES/SUMMARY daily files).
-- A file is immutable and each pull holds one vendor day: the newest pull of a vendor day replaces the day
-- (replace_scope by account day), so a day re-read without a file stays empty and a late file fills it.
-- Amounts are Apple's per-unit figures in their own currencies: MIA multiplies, converts and sums nothing
-- (U-01, V-04). An in-app purchase line names its app by the app's SKU (Parent Identifier); the newest app
-- list maps it to the app's Apple ID. project_id comes from the store_app binding of that app (U-09).
WITH reported AS (
    SELECT * FROM raw.app_store_connect__sales_summary_daily
),
pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'app_store_connect' AND stream = 'sales_summary_daily'
),
covered AS (
    -- the vendor days a pull replaces: every day of its window, file or not, and every day it holds rows for
    SELECT
        account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
    UNION
    SELECT DISTINCT p.account_id, p.pull_id, r.source_date
    FROM pulls AS p
    JOIN reported AS r ON r.account_id = p.account_id AND r.pull_id = p.data_pull_id
),
winners AS (
    SELECT c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at
    FROM covered AS c
    JOIN pulls AS p ON p.account_id = c.account_id AND p.pull_id = c.pull_id
    QUALIFY row_number() OVER (
        PARTITION BY c.account_id, c.source_date ORDER BY p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
parsed AS (
    SELECT
        r.account_id,
        r.report_type,
        r.report_version,
        r.source_date,
        r.source_tz,
        r.line_number,
        nullif(json_extract_string(r.fields_json, '$."Provider"'), '') AS provider,
        nullif(json_extract_string(r.fields_json, '$."Provider Country"'), '') AS provider_country,
        nullif(json_extract_string(r.fields_json, '$."SKU"'), '') AS sku,
        nullif(json_extract_string(r.fields_json, '$."Developer"'), '') AS developer,
        nullif(json_extract_string(r.fields_json, '$."Title"'), '') AS title,
        nullif(json_extract_string(r.fields_json, '$."Version"'), '') AS app_version,
        nullif(json_extract_string(r.fields_json, '$."Product Type Identifier"'), '') AS product_type_identifier,
        CAST(json_extract_string(r.fields_json, '$."Units"') AS BIGINT) AS units,
        CAST(json_extract_string(r.fields_json, '$."Developer Proceeds"') AS DECIMAL(38, 9))
            AS developer_proceeds_per_unit,
        nullif(json_extract_string(r.fields_json, '$."Currency of Proceeds"'), '') AS proceeds_currency,
        CAST(json_extract_string(r.fields_json, '$."Customer Price"') AS DECIMAL(38, 9))
            AS customer_price_per_unit,
        nullif(json_extract_string(r.fields_json, '$."Customer Currency"'), '') AS customer_currency,
        nullif(json_extract_string(r.fields_json, '$."Country Code"'), '') AS country,
        CAST(strptime(json_extract_string(r.fields_json, '$."Begin Date"'), '%m/%d/%Y') AS DATE) AS begin_date,
        CAST(strptime(json_extract_string(r.fields_json, '$."End Date"'), '%m/%d/%Y') AS DATE) AS end_date,
        nullif(json_extract_string(r.fields_json, '$."Apple Identifier"'), '') AS apple_identifier,
        nullif(json_extract_string(r.fields_json, '$."Parent Identifier"'), '') AS parent_identifier,
        nullif(json_extract_string(r.fields_json, '$."Promo Code"'), '') AS promo_code,
        nullif(json_extract_string(r.fields_json, '$."Subscription"'), '') AS subscription,
        nullif(json_extract_string(r.fields_json, '$."Period"'), '') AS period,
        nullif(json_extract_string(r.fields_json, '$."Category"'), '') AS category,
        nullif(json_extract_string(r.fields_json, '$."CMB"'), '') AS cmb,
        nullif(json_extract_string(r.fields_json, '$."Device"'), '') AS device,
        nullif(json_extract_string(r.fields_json, '$."Supported Platforms"'), '') AS supported_platforms,
        nullif(json_extract_string(r.fields_json, '$."Proceeds Reason"'), '') AS proceeds_reason,
        nullif(json_extract_string(r.fields_json, '$."Preserved Pricing"'), '') AS preserved_pricing,
        nullif(json_extract_string(r.fields_json, '$."Client"'), '') AS client,
        nullif(json_extract_string(r.fields_json, '$."Order Type"'), '') AS order_type,
        w.pulled_at,
        w.pull_id
    FROM winners AS w
    JOIN reported AS r
        ON r.account_id = w.account_id AND r.source_date = w.source_date AND r.pull_id = w.data_pull_id
),
latest_apps AS (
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
app_projects AS (
    SELECT
        source,
        selector_value AS app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'store_app'
    GROUP BY source, selector_value
),
linked AS (
    SELECT
        l.*,
        CASE WHEN l.parent_identifier IS NULL THEN l.apple_identifier ELSE s.app_id END AS store_app_ref
    FROM parsed AS l
    LEFT JOIN sku_apps AS s ON s.account_id = l.account_id AND s.sku = l.parent_identifier
)
SELECT
    'app_store_connect' AS source,
    l.account_id AS account_id,
    l.report_type AS report_type,
    l.report_version AS report_version,
    l.source_date AS source_date,
    l.source_tz AS source_tz,
    l.line_number AS line_number,
    l.provider AS provider,
    l.provider_country AS provider_country,
    l.sku AS sku,
    l.developer AS developer,
    l.title AS title,
    l.app_version AS app_version,
    l.product_type_identifier AS product_type_identifier,
    l.units AS units,
    l.developer_proceeds_per_unit AS developer_proceeds_per_unit,
    l.proceeds_currency AS proceeds_currency,
    l.customer_price_per_unit AS customer_price_per_unit,
    l.customer_currency AS customer_currency,
    l.country AS country,
    l.begin_date AS begin_date,
    l.end_date AS end_date,
    l.apple_identifier AS apple_identifier,
    l.parent_identifier AS parent_identifier,
    l.store_app_ref AS store_app_ref,
    l.promo_code AS promo_code,
    l.subscription AS subscription,
    l.period AS period,
    l.category AS category,
    l.cmb AS cmb,
    l.device AS device,
    l.supported_platforms AS supported_platforms,
    l.proceeds_reason AS proceeds_reason,
    l.preserved_pricing AS preserved_pricing,
    l.client AS client,
    l.order_type AS order_type,
    p.project_id AS project_id,
    l.pulled_at AS pulled_at,
    l.pull_id AS pull_id
FROM linked AS l
LEFT JOIN app_projects AS p ON p.source = 'app_store_connect' AND p.app_ref = l.store_app_ref
