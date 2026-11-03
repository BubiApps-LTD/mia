-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per line of a store sales report file, in every complete pull that held it
-- keys: source, account_id, report_type, source_date, line_number, pull_id
-- Every pull version of core.store_sales (P7.15, V-02): the rows of every complete pull, the replacement rule
-- not applied. The model is core.store_sales with each winner selection replayed in pulled_at order under the
-- core precedence: valid_from is the pulled_at at which a version became the one core shows, valid_to the
-- pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a version that
-- never won). The open versions are core.store_sales; retracted_at as in mia.lake.replacement.resolve.
-- project_id and other lookups (bindings, links) are today's, as in core. Nothing is computed (U-01).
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
replayed AS (
    SELECT
        p.pulled_at AS valid_from,
        coalesce(
            lead(p.pulled_at) OVER (PARTITION BY c.account_id, c.source_date ORDER BY p.pulled_at, p.pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to,
        c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at
    FROM covered AS c
    JOIN pulls AS p ON p.account_id = c.account_id AND p.pull_id = c.pull_id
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
        w.pull_id,
        w.valid_from,
        w.valid_to
    FROM replayed AS w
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
),
versioned AS (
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
        l.pull_id AS pull_id,
        l.valid_from AS valid_from,
        l.valid_to AS valid_to
    FROM linked AS l
    LEFT JOIN app_projects AS p ON p.source = 'app_store_connect' AND p.app_ref = l.store_app_ref
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.source, v.account_id, v.report_type, v.source_date, v.line_number
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.source, v.account_id, v.report_type, v.source_date, v.line_number
        ) AS key_left_core_at
    FROM versioned AS v
),
retracted AS (
    -- a key no longer in core: absent since the end of its last version in core, never before the row's own
    -- pull; identical rows of several pulls share the earliest such instant (mia.lake.replacement.resolve)
    SELECT
        k.*,
        CASE WHEN NOT k.key_current THEN min(
            greatest(coalesce(k.key_left_core_at, k.pulled_at), k.pulled_at)
        ) OVER (
            PARTITION BY
            k.source, k.account_id, k.report_type, k.report_version, k.source_date, k.source_tz,
            k.line_number, k.provider, k.provider_country, k.sku, k.developer, k.title, k.app_version,
            k.product_type_identifier, k.units, k.developer_proceeds_per_unit, k.proceeds_currency,
            k.customer_price_per_unit, k.customer_currency, k.country, k.begin_date, k.end_date,
            k.apple_identifier, k.parent_identifier, k.store_app_ref, k.promo_code, k.subscription,
            k.period, k.category, k.cmb, k.device, k.supported_platforms, k.proceeds_reason,
            k.preserved_pricing, k.client, k.order_type, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.source AS source,
    r.account_id AS account_id,
    r.report_type AS report_type,
    r.report_version AS report_version,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.line_number AS line_number,
    r.provider AS provider,
    r.provider_country AS provider_country,
    r.sku AS sku,
    r.developer AS developer,
    r.title AS title,
    r.app_version AS app_version,
    r.product_type_identifier AS product_type_identifier,
    r.units AS units,
    r.developer_proceeds_per_unit AS developer_proceeds_per_unit,
    r.proceeds_currency AS proceeds_currency,
    r.customer_price_per_unit AS customer_price_per_unit,
    r.customer_currency AS customer_currency,
    r.country AS country,
    r.begin_date AS begin_date,
    r.end_date AS end_date,
    r.apple_identifier AS apple_identifier,
    r.parent_identifier AS parent_identifier,
    r.store_app_ref AS store_app_ref,
    r.promo_code AS promo_code,
    r.subscription AS subscription,
    r.period AS period,
    r.category AS category,
    r.cmb AS cmb,
    r.device AS device,
    r.supported_platforms AS supported_platforms,
    r.proceeds_reason AS proceeds_reason,
    r.preserved_pricing AS preserved_pricing,
    r.client AS client,
    r.order_type AS order_type,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
