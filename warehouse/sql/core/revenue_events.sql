-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per revenue provider event
-- keys: provider, account_id, event_id
-- Immutable subscription lifecycle events, from three RevenueCat feeds (C-01):
-- - lifecycle: the demo's synthetic event feed, every event of every complete pull once; a refund is a
--   negative price (amount_semantics signed_price);
-- - export: each newest Scheduled Data Exports transaction is a purchase event at purchased_at
--   (trial_start, trial_convert, initial_purchase, renewal or non_renewing_purchase from the row's own
--   flags) and, once refunded_at is set, a refund event at refunded_at carrying the purchase price as
--   reported (amount_semantics refunded_purchase_price, a positive amount);
-- - webhook: RevenueCat's own events, one row per event id (deliveries are at least once); a purchase or
--   refund event of a transaction the export reports is dropped, so the two feeds never double count.
-- Amounts are as reported (V-04, U-01); project_id comes from the rc_project binding (U-09).
WITH lifecycle AS (
    SELECT
        source AS provider, account_id, event_id, event_type, event_type AS raw_event_type, occurred_at,
        source_date, app_user_id AS user_key, app_ref AS store_app_ref, store, product_id,
        CAST(NULL AS VARCHAR) AS environment, price, currency, CAST(NULL AS DECIMAL(38, 9)) AS price_usd,
        country, CAST(NULL AS BIGINT) AS renewal_number, CAST(NULL AS VARCHAR) AS period_type,
        CAST(NULL AS VARCHAR) AS transaction_id, CAST(NULL AS VARCHAR) AS original_transaction_id,
        'signed_price' AS amount_semantics, 'lifecycle' AS observation_source, first_seen_at, pulled_at,
        pull_id
    FROM raw.revenuecat__events
    QUALIFY row_number() OVER (PARTITION BY source, account_id, event_id ORDER BY pulled_at, pull_id) = 1
),
export_tx AS (
    SELECT *
    FROM raw.revenuecat__transactions
    QUALIFY row_number() OVER (
        PARTITION BY account_id, store_transaction_id
        ORDER BY updated_at DESC NULLS LAST, pulled_at DESC, pull_id DESC
    ) = 1
),
export_events AS (
    SELECT
        'revenuecat' AS provider, account_id, 'export:' || store_transaction_id || ':purchase' AS event_id,
        CASE
            WHEN is_trial_period THEN 'trial_start'
            WHEN is_trial_conversion THEN 'trial_convert'
            WHEN is_auto_renewable = false THEN 'non_renewing_purchase'
            WHEN renewal_number > 1 THEN 'renewal'
            ELSE 'initial_purchase'
        END AS event_type,
        CAST(NULL AS VARCHAR) AS raw_event_type, start_time AS occurred_at, source_date,
        rc_original_app_user_id AS user_key, CAST(NULL AS VARCHAR) AS store_app_ref, store,
        product_identifier AS product_id,
        CASE WHEN is_sandbox THEN 'sandbox' WHEN is_sandbox = false THEN 'production' END AS environment,
        coalesce(purchase_price_in_purchased_currency, price_in_purchased_currency) AS price,
        purchased_currency AS currency, coalesce(purchase_price_in_usd, price_in_usd) AS price_usd, country,
        renewal_number, CAST(NULL AS VARCHAR) AS period_type, store_transaction_id AS transaction_id,
        original_store_transaction_id AS original_transaction_id, 'purchase_price' AS amount_semantics,
        'export' AS observation_source, CAST(NULL AS TIMESTAMPTZ) AS first_seen_at, pulled_at, pull_id
    FROM export_tx
    UNION ALL
    SELECT
        'revenuecat' AS provider, account_id, 'export:' || store_transaction_id || ':refund' AS event_id,
        'refund' AS event_type, CAST(NULL AS VARCHAR) AS raw_event_type, refunded_at AS occurred_at,
        CAST(timezone('UTC', refunded_at) AS DATE) AS source_date, rc_original_app_user_id AS user_key,
        CAST(NULL AS VARCHAR) AS store_app_ref, store, product_identifier AS product_id,
        CASE WHEN is_sandbox THEN 'sandbox' WHEN is_sandbox = false THEN 'production' END AS environment,
        purchase_price_in_purchased_currency AS price, purchased_currency AS currency,
        purchase_price_in_usd AS price_usd, country, renewal_number, CAST(NULL AS VARCHAR) AS period_type,
        store_transaction_id AS transaction_id, original_store_transaction_id AS original_transaction_id,
        'refunded_purchase_price' AS amount_semantics, 'export' AS observation_source,
        CAST(NULL AS TIMESTAMPTZ) AS first_seen_at, pulled_at, pull_id
    FROM export_tx
    WHERE refunded_at IS NOT NULL
),
webhook AS (
    SELECT
        *,
        CASE event_type
            WHEN 'INITIAL_PURCHASE' THEN CASE WHEN period_type = 'TRIAL' THEN 'trial_start' ELSE 'initial_purchase' END
            WHEN 'RENEWAL' THEN CASE WHEN is_trial_conversion THEN 'trial_convert' ELSE 'renewal' END
            WHEN 'CANCELLATION' THEN CASE WHEN cancel_reason = 'CUSTOMER_SUPPORT' THEN 'refund' ELSE 'cancellation' END
            WHEN 'UNCANCELLATION' THEN 'uncancellation'
            WHEN 'NON_RENEWING_PURCHASE' THEN 'non_renewing_purchase'
            WHEN 'EXPIRATION' THEN 'expiration'
            WHEN 'BILLING_ISSUE' THEN 'billing_issue'
            WHEN 'PRODUCT_CHANGE' THEN 'product_change'
            ELSE 'other'
        END AS common_type
    FROM raw.revenuecat__webhook_events
    WHERE event_type <> 'TEST'
    QUALIFY row_number() OVER (PARTITION BY account_id, event_id ORDER BY pulled_at, pull_id) = 1
),
webhook_events AS (
    SELECT
        'revenuecat' AS provider, w.account_id, w.event_id, w.common_type AS event_type,
        w.event_type AS raw_event_type, w.occurred_at, w.source_date, w.app_user_id AS user_key,
        CAST(NULL AS VARCHAR) AS store_app_ref, lower(w.store) AS store, w.product_id,
        lower(w.environment) AS environment, w.price_in_purchased_currency AS price, w.currency,
        w.price_usd, w.country, w.renewal_number, w.period_type, w.transaction_id,
        w.original_transaction_id, 'signed_price' AS amount_semantics, 'webhook' AS observation_source,
        CAST(NULL AS TIMESTAMPTZ) AS first_seen_at, w.pulled_at, w.pull_id
    FROM webhook AS w
    WHERE NOT EXISTS (
        SELECT 1
        FROM export_events AS e
        WHERE e.account_id = w.account_id
            AND e.transaction_id = w.transaction_id
            AND (
                (w.common_type = 'refund' AND e.event_type = 'refund')
                OR (
                    w.common_type IN (
                        'trial_start', 'trial_convert', 'initial_purchase', 'renewal', 'non_renewing_purchase'
                    )
                    AND e.event_type <> 'refund'
                )
            )
    )
),
events AS (
    SELECT * FROM lifecycle
    UNION ALL BY NAME
    SELECT * FROM export_events
    UNION ALL BY NAME
    SELECT * FROM webhook_events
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
    e.provider AS provider,
    e.account_id AS account_id,
    e.event_id AS event_id,
    e.event_type AS event_type,
    e.raw_event_type AS raw_event_type,
    e.occurred_at AS occurred_at,
    e.source_date AS source_date,
    e.user_key AS user_key,
    e.store_app_ref AS store_app_ref,
    e.store AS store,
    e.product_id AS product_id,
    e.environment AS environment,
    CAST(e.price AS DECIMAL(38, 9)) AS price,
    e.currency AS currency,
    CAST(e.price_usd AS DECIMAL(38, 9)) AS price_usd,
    e.amount_semantics AS amount_semantics,
    e.country AS country,
    e.renewal_number AS renewal_number,
    e.period_type AS period_type,
    e.transaction_id AS transaction_id,
    e.original_transaction_id AS original_transaction_id,
    e.observation_source AS observation_source,
    e.first_seen_at AS first_seen_at,
    p.project_id AS project_id,
    e.pulled_at AS pulled_at,
    e.pull_id AS pull_id
FROM events AS e
LEFT JOIN rc_projects AS p ON p.source = e.provider AND p.account_id = e.account_id
