-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per revenue provider event
-- keys: provider, account_id, event_id
-- Immutable subscription lifecycle events, from four RevenueCat feeds (C-01) and the Adapty export (C-02):
-- - lifecycle: the demo's synthetic event feed, every event of every complete pull once; a refund is a
--   negative price (amount_semantics signed_price);
-- - export: each newest Scheduled Data Exports transaction is a purchase event at purchased_at
--   (trial_start, trial_convert, initial_purchase, renewal or non_renewing_purchase from the row's own
--   flags) and, once refunded_at is set, a refund event at refunded_at carrying the purchase price as
--   reported (amount_semantics refunded_purchase_price, a positive amount);
-- - webhook: RevenueCat's own events, one row per event id (deliveries are at least once); a purchase or
--   refund event of a transaction the export reports is dropped, so the two feeds never double count.
-- - rest: RevenueCat's per-customer event history of the nightly REST read (P14.11), each customer's newest
--   complete read (replace_scope by account x customer), one row per event id (a newer read holding the id
--   wins); an event the webhook delivered too is dropped (the webhook copy stays), and in a project with
--   export files a purchase or refund event is dropped (the export reports it). Its type is mapped like the
--   webhook's, the body's period_type, is_trial_conversion and cancel_reason read when RevenueCat sends them;
--   amounts, store and product stay NULL until a recorded probe confirms the body's key set;
-- - adapty: the events of the Adapty cloud export (daily files and manual range exports overlap), one row
--   per event_key (profile_event_id, else a hash of profile, type, time and transaction), the first copy
--   pulled; Adapty's event type is mapped to the common enum and kept in raw_event_type; the amount is
--   revenue_local with its sign as exported (amount_semantics as_reported), revenue_usd is Adapty's own.
-- Amounts are as reported (V-04, U-01); project_id comes from the rc_project or adapty_app binding (U-09).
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
export_accounts AS (
    SELECT DISTINCT account_id FROM raw.revenuecat__transactions
),
lists AS (
    -- every published customer list of the project; an unchanged one reads data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'revenuecat' AND stream = 'customers'
),
ce_reads AS (
    -- every customer each published customer_events pull read in full: an event row or its marker row; an
    -- unchanged pull reads data_pull_id (V-08)
    SELECT DISTINCT l.account_id, r.customer_id, l.pull_id, l.data_pull_id, l.pulled_at
    FROM raw.published_pulls AS l
    JOIN raw.revenuecat__customer_events AS r ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id
    WHERE l.source = 'revenuecat' AND l.stream = 'customer_events'
),
ce_listed AS (
    -- replace_scope by account x customer: the customer's newest complete read, unless a customer list
    -- published after it no longer has the customer
    SELECT *
    FROM ce_reads AS l
    WHERE NOT EXISTS (
        SELECT 1
        FROM ce_reads AS o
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
rest AS (
    SELECT
        e.*,
        l.pulled_at AS scan_pulled_at,
        l.pull_id AS scan_pull_id,
        json_extract_string(e.body_json, '$.period_type') AS body_period_type,
        CASE regexp_replace(e.type, '^PURCHASES_', '')
            WHEN 'INITIAL_PURCHASE' THEN
                CASE WHEN json_extract_string(e.body_json, '$.period_type') = 'TRIAL' THEN 'trial_start'
                    ELSE 'initial_purchase' END
            WHEN 'RENEWAL' THEN
                CASE WHEN json_extract_string(e.body_json, '$.is_trial_conversion') = 'true' THEN 'trial_convert'
                    ELSE 'renewal' END
            WHEN 'CANCELLATION' THEN
                CASE WHEN json_extract_string(e.body_json, '$.cancel_reason') = 'CUSTOMER_SUPPORT' THEN 'refund'
                    ELSE 'cancellation' END
            WHEN 'UNCANCELLATION' THEN 'uncancellation'
            WHEN 'NON_RENEWING_PURCHASE' THEN 'non_renewing_purchase'
            WHEN 'EXPIRATION' THEN 'expiration'
            WHEN 'BILLING_ISSUE' THEN 'billing_issue'
            WHEN 'PRODUCT_CHANGE' THEN 'product_change'
            ELSE 'other'
        END AS common_type
    FROM ce_listed AS l
    JOIN raw.revenuecat__customer_events AS e
        ON e.account_id = l.account_id AND e.pull_id = l.data_pull_id AND e.customer_id = l.customer_id
    WHERE e.event_id IS NOT NULL
    AND NOT EXISTS (
        -- a newer read holds the same event under another customer (a transfer): the newest observation wins
        SELECT 1
        FROM raw.published_pulls AS q
        JOIN raw.revenuecat__customer_events AS o ON o.account_id = q.account_id AND o.pull_id = q.data_pull_id
        WHERE q.source = 'revenuecat' AND q.stream = 'customer_events' AND o.account_id = e.account_id
            AND o.event_id = e.event_id
            AND (q.pulled_at > l.pulled_at OR (q.pulled_at = l.pulled_at AND q.pull_id > l.pull_id))
    )
),
rest_events AS (
    SELECT
        'revenuecat' AS provider, r.account_id, r.event_id, r.common_type AS event_type,
        r.type AS raw_event_type, r.occurred_at, CAST(timezone('UTC', r.occurred_at) AS DATE) AS source_date,
        r.customer_id AS user_key, CAST(NULL AS VARCHAR) AS store_app_ref, CAST(NULL AS VARCHAR) AS store,
        CAST(NULL AS VARCHAR) AS product_id, CAST(NULL AS VARCHAR) AS environment,
        CAST(NULL AS DECIMAL(38, 9)) AS price, CAST(NULL AS VARCHAR) AS currency,
        CAST(NULL AS DECIMAL(38, 9)) AS price_usd, CAST(NULL AS VARCHAR) AS country,
        CAST(NULL AS BIGINT) AS renewal_number, r.body_period_type AS period_type,
        CAST(NULL AS VARCHAR) AS transaction_id, CAST(NULL AS VARCHAR) AS original_transaction_id,
        'as_reported' AS amount_semantics, 'rest' AS observation_source,
        CAST(NULL AS TIMESTAMPTZ) AS first_seen_at, r.scan_pulled_at AS pulled_at, r.scan_pull_id AS pull_id
    FROM rest AS r
    WHERE NOT EXISTS (
        SELECT 1
        FROM raw.revenuecat__webhook_events AS w
        WHERE w.account_id = r.account_id AND w.event_id = r.event_id AND w.event_type <> 'TEST'
    )
    AND NOT (
        r.account_id IN (SELECT account_id FROM export_accounts)
        AND r.common_type IN (
            'trial_start', 'trial_convert', 'initial_purchase', 'renewal', 'non_renewing_purchase', 'refund'
        )
    )
),
adapty AS (
    SELECT *
    FROM raw.adapty__events
    QUALIFY row_number() OVER (PARTITION BY account_id, event_key ORDER BY pulled_at, pull_id) = 1
),
adapty_events AS (
    SELECT
        'adapty' AS provider, account_id, event_key AS event_id,
        CASE event_type
            WHEN 'trial_started' THEN 'trial_start'
            WHEN 'trial_converted' THEN 'trial_convert'
            WHEN 'subscription_started' THEN 'initial_purchase'
            WHEN 'subscription_renewed' THEN 'renewal'
            WHEN 'subscription_renewal_cancelled' THEN 'cancellation'
            WHEN 'trial_renewal_cancelled' THEN 'cancellation'
            WHEN 'subscription_renewal_reactivated' THEN 'uncancellation'
            WHEN 'trial_renewal_reactivated' THEN 'uncancellation'
            WHEN 'subscription_expired' THEN 'expiration'
            WHEN 'trial_expired' THEN 'expiration'
            WHEN 'billing_issue_detected' THEN 'billing_issue'
            WHEN 'entered_grace_period' THEN 'billing_issue'
            WHEN 'subscription_refunded' THEN 'refund'
            WHEN 'non_subscription_purchase_refunded' THEN 'refund'
            WHEN 'non_subscription_purchase' THEN 'non_renewing_purchase'
            ELSE 'other'
        END AS event_type,
        event_type AS raw_event_type, event_datetime AS occurred_at, source_date, profile_id AS user_key,
        CAST(NULL AS VARCHAR) AS store_app_ref, store, product_id, lower(environment) AS environment,
        revenue_local AS price, currency, revenue_usd AS price_usd, store_country AS country,
        CAST(NULL AS BIGINT) AS renewal_number, CAST(NULL AS VARCHAR) AS period_type, transaction_id,
        original_transaction_id, 'as_reported' AS amount_semantics, 'export' AS observation_source,
        CAST(NULL AS TIMESTAMPTZ) AS first_seen_at, pulled_at, pull_id
    FROM adapty
),
events AS (
    SELECT * FROM lifecycle
    UNION ALL BY NAME
    SELECT * FROM export_events
    UNION ALL BY NAME
    SELECT * FROM webhook_events
    UNION ALL BY NAME
    SELECT * FROM rest_events
    UNION ALL BY NAME
    SELECT * FROM adapty_events
),
bound AS (
    SELECT
        source,
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE (source = 'revenuecat' AND selector_type = 'rc_project')
        OR (source = 'adapty' AND selector_type = 'adapty_app')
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
LEFT JOIN bound AS p ON p.source = e.provider AND p.account_id = e.account_id
