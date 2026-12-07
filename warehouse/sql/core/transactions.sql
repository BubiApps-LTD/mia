-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider transaction (its newest observation)
-- keys: provider, account_id, observation_source, transaction_id
-- Store transactions as RevenueCat reports them (C-01). The export path (Scheduled Data Exports) is
-- keyed_upsert on the store transaction id: a later file can bring a newer revision of a transaction (a
-- refund sets refunded_at and zeroes price), and the revision with the newest updated_at wins, then the
-- newest pull. A project without export files gets its transactions from each customer's newest complete REST
-- read instead (per customer since P4.21): the non-subscription purchases and, since P14.11, every
-- transaction (initial purchase and renewal) of its App Store and Play Store subscriptions, keyed by the
-- store's transaction id, with store, country, environment and product of the parent subscription. One
-- project never mixes both paths. Amounts are as reported: MIA converts and sums nothing (U-01, V-04).
-- project_id comes from the rc_project binding (U-09).
WITH export_rows AS (
    SELECT *
    FROM raw.revenuecat__transactions
    QUALIFY row_number() OVER (
        PARTITION BY account_id, store_transaction_id
        ORDER BY updated_at DESC NULLS LAST, pulled_at DESC, pull_id DESC
    ) = 1
),
export_accounts AS (
    SELECT DISTINCT account_id FROM raw.revenuecat__transactions
),
reads AS (
    -- every customer each published REST pull read in full: a purchase row or its marker row (P4.21); an
    -- unchanged pull reads data_pull_id (V-08)
    SELECT DISTINCT l.account_id, r.customer_id, l.pull_id, l.data_pull_id, l.pulled_at
    FROM raw.published_pulls AS l
    JOIN raw.revenuecat__purchases AS r ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id
    WHERE l.source = 'revenuecat' AND l.stream = 'purchases'
),
latest_scan AS (
    -- replace_scope by account x customer: the customer's newest complete read
    SELECT *
    FROM reads
    QUALIFY row_number() OVER (
        PARTITION BY account_id, customer_id ORDER BY pulled_at DESC, pull_id DESC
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
rest_rows AS (
    SELECT p.*, l.pulled_at AS scan_pulled_at, l.pull_id AS scan_pull_id
    FROM listed AS l
    JOIN raw.revenuecat__purchases AS p
        ON p.account_id = l.account_id AND p.pull_id = l.data_pull_id AND p.customer_id = l.customer_id
    WHERE l.account_id NOT IN (SELECT account_id FROM export_accounts) AND p.purchase_id IS NOT NULL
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
    -- every customer each published subscription_transactions pull read in full: a transaction row or its
    -- marker row (P14.11); an unchanged pull reads data_pull_id (V-08)
    SELECT DISTINCT l.account_id, r.customer_id, l.pull_id, l.data_pull_id, l.pulled_at
    FROM raw.published_pulls AS l
    JOIN raw.revenuecat__subscription_transactions AS r
        ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id
    WHERE l.source = 'revenuecat' AND l.stream = 'subscription_transactions'
),
st_listed AS (
    -- replace_scope by account x customer: the customer's newest complete read, unless a customer list
    -- published after it no longer has the customer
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
st_rows AS (
    SELECT t.*, l.pulled_at AS scan_pulled_at, l.pull_id AS scan_pull_id
    FROM st_listed AS l
    JOIN raw.revenuecat__subscription_transactions AS t
        ON t.account_id = l.account_id AND t.pull_id = l.data_pull_id AND t.customer_id = l.customer_id
    WHERE l.account_id NOT IN (SELECT account_id FROM export_accounts) AND t.transaction_id IS NOT NULL
    AND NOT EXISTS (
        -- a newer read holds the same transaction under another customer (a transfer): the newest
        -- observation wins until the old customer is read again, as for purchases
        SELECT 1
        FROM raw.published_pulls AS q
        JOIN raw.revenuecat__subscription_transactions AS o
            ON o.account_id = q.account_id AND o.pull_id = q.data_pull_id
        WHERE q.source = 'revenuecat' AND q.stream = 'subscription_transactions' AND o.account_id = t.account_id
            AND o.transaction_id = t.transaction_id
            AND (q.pulled_at > l.pulled_at
                OR (q.pulled_at = l.pulled_at AND q.pull_id > l.pull_id))
    )
),
rc_projects AS (
    SELECT
        source,
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'rc_project'
    GROUP BY source, selector_value
),
observed AS (
    SELECT
        'revenuecat' AS provider,
        account_id,
        'export' AS observation_source,
        store_transaction_id AS transaction_id,
        store_transaction_id,
        original_store_transaction_id,
        rc_original_app_user_id,
        rc_last_seen_app_user_id_alias,
        product_identifier AS product_id,
        product_display_name,
        store,
        platform,
        country,
        country_source,
        CASE WHEN is_sandbox THEN 'sandbox' WHEN is_sandbox = false THEN 'production' END AS environment,
        ownership_type,
        product_duration,
        presented_offering,
        offer,
        offer_type,
        start_time AS purchased_at,
        end_time AS expires_at,
        effective_end_time,
        auto_resume_time,
        refunded_at,
        unsubscribe_detected_at,
        billing_issues_detected_at,
        updated_at,
        is_auto_renewable,
        is_trial_period,
        is_in_intro_offer_period,
        is_trial_conversion,
        renewal_number,
        purchased_currency AS currency,
        CAST(price_in_purchased_currency AS DECIMAL(38, 9)) AS price,
        CAST(purchase_price_in_purchased_currency AS DECIMAL(38, 9)) AS purchase_price,
        CAST(price_in_usd AS DECIMAL(38, 9)) AS price_usd,
        CAST(purchase_price_in_usd AS DECIMAL(38, 9)) AS purchase_price_usd,
        CAST(NULL AS DECIMAL(38, 9)) AS commission,
        CAST(NULL AS DECIMAL(38, 9)) AS tax,
        CAST(NULL AS DECIMAL(38, 9)) AS proceeds,
        CAST(NULL AS DECIMAL(38, 9)) AS commission_usd,
        CAST(NULL AS DECIMAL(38, 9)) AS tax_usd,
        CAST(NULL AS DECIMAL(38, 9)) AS proceeds_usd,
        CAST(takehome_percentage AS DECIMAL(38, 9)) AS takehome_percentage,
        CAST(tax_percentage AS DECIMAL(38, 9)) AS tax_percentage,
        CAST(commission_percentage AS DECIMAL(38, 9)) AS commission_percentage,
        export_file,
        source_date,
        source_tz,
        pulled_at,
        pull_id
    FROM export_rows
    UNION ALL
    SELECT
        'revenuecat' AS provider,
        account_id,
        'rest' AS observation_source,
        purchase_id AS transaction_id,
        store_purchase_identifier AS store_transaction_id,
        CAST(NULL AS VARCHAR) AS original_store_transaction_id,
        original_customer_id AS rc_original_app_user_id,
        customer_id AS rc_last_seen_app_user_id_alias,
        product_id,
        CAST(NULL AS VARCHAR) AS product_display_name,
        store,
        CAST(NULL AS VARCHAR) AS platform,
        country,
        CAST(NULL AS VARCHAR) AS country_source,
        environment,
        ownership AS ownership_type,
        CAST(NULL AS VARCHAR) AS product_duration,
        presented_offering_id AS presented_offering,
        CAST(NULL AS VARCHAR) AS offer,
        CAST(NULL AS VARCHAR) AS offer_type,
        purchased_at,
        CAST(NULL AS TIMESTAMPTZ) AS expires_at,
        CAST(NULL AS TIMESTAMPTZ) AS effective_end_time,
        CAST(NULL AS TIMESTAMPTZ) AS auto_resume_time,
        CAST(NULL AS TIMESTAMPTZ) AS refunded_at,
        CAST(NULL AS TIMESTAMPTZ) AS unsubscribe_detected_at,
        CAST(NULL AS TIMESTAMPTZ) AS billing_issues_detected_at,
        CAST(NULL AS TIMESTAMPTZ) AS updated_at,
        false AS is_auto_renewable,
        CAST(NULL AS BOOLEAN) AS is_trial_period,
        CAST(NULL AS BOOLEAN) AS is_in_intro_offer_period,
        CAST(NULL AS BOOLEAN) AS is_trial_conversion,
        CAST(NULL AS BIGINT) AS renewal_number,
        CAST(NULL AS VARCHAR) AS currency,
        CAST(NULL AS DECIMAL(38, 9)) AS price,
        CAST(NULL AS DECIMAL(38, 9)) AS purchase_price,
        CAST(revenue_usd_gross AS DECIMAL(38, 9)) AS price_usd,
        CAST(NULL AS DECIMAL(38, 9)) AS purchase_price_usd,
        CAST(NULL AS DECIMAL(38, 9)) AS commission,
        CAST(NULL AS DECIMAL(38, 9)) AS tax,
        CAST(NULL AS DECIMAL(38, 9)) AS proceeds,
        CAST(revenue_usd_commission AS DECIMAL(38, 9)) AS commission_usd,
        CAST(revenue_usd_tax AS DECIMAL(38, 9)) AS tax_usd,
        CAST(revenue_usd_proceeds AS DECIMAL(38, 9)) AS proceeds_usd,
        CAST(NULL AS DECIMAL(38, 9)) AS takehome_percentage,
        CAST(NULL AS DECIMAL(38, 9)) AS tax_percentage,
        CAST(NULL AS DECIMAL(38, 9)) AS commission_percentage,
        CAST(NULL AS VARCHAR) AS export_file,
        CAST(timezone('UTC', purchased_at) AS DATE) AS source_date,
        'UTC' AS source_tz,
        scan_pulled_at AS pulled_at,
        scan_pull_id AS pull_id
    FROM rest_rows
    UNION ALL
    SELECT
        'revenuecat' AS provider,
        account_id,
        'rest' AS observation_source,
        transaction_id,
        transaction_id AS store_transaction_id,
        CAST(NULL AS VARCHAR) AS original_store_transaction_id,
        CAST(NULL AS VARCHAR) AS rc_original_app_user_id,
        customer_id AS rc_last_seen_app_user_id_alias,
        product_id,
        CAST(NULL AS VARCHAR) AS product_display_name,
        store,
        CAST(NULL AS VARCHAR) AS platform,
        country,
        CAST(NULL AS VARCHAR) AS country_source,
        environment,
        CAST(NULL AS VARCHAR) AS ownership_type,
        CAST(NULL AS VARCHAR) AS product_duration,
        CAST(NULL AS VARCHAR) AS presented_offering,
        CAST(NULL AS VARCHAR) AS offer,
        CAST(NULL AS VARCHAR) AS offer_type,
        purchased_at,
        expires_at,
        effective_expires_at AS effective_end_time,
        CAST(NULL AS TIMESTAMPTZ) AS auto_resume_time,
        CAST(NULL AS TIMESTAMPTZ) AS refunded_at,
        CAST(NULL AS TIMESTAMPTZ) AS unsubscribe_detected_at,
        CAST(NULL AS TIMESTAMPTZ) AS billing_issues_detected_at,
        CAST(NULL AS TIMESTAMPTZ) AS updated_at,
        true AS is_auto_renewable,
        CAST(NULL AS BOOLEAN) AS is_trial_period,
        CAST(NULL AS BOOLEAN) AS is_in_intro_offer_period,
        CAST(NULL AS BOOLEAN) AS is_trial_conversion,
        CAST(NULL AS BIGINT) AS renewal_number,
        local_currency AS currency,
        CAST(local_gross AS DECIMAL(38, 9)) AS price,
        CAST(NULL AS DECIMAL(38, 9)) AS purchase_price,
        CAST(usd_gross AS DECIMAL(38, 9)) AS price_usd,
        CAST(NULL AS DECIMAL(38, 9)) AS purchase_price_usd,
        CAST(local_commission AS DECIMAL(38, 9)) AS commission,
        CAST(local_tax AS DECIMAL(38, 9)) AS tax,
        CAST(local_proceeds AS DECIMAL(38, 9)) AS proceeds,
        CAST(usd_commission AS DECIMAL(38, 9)) AS commission_usd,
        CAST(usd_tax AS DECIMAL(38, 9)) AS tax_usd,
        CAST(usd_proceeds AS DECIMAL(38, 9)) AS proceeds_usd,
        CAST(NULL AS DECIMAL(38, 9)) AS takehome_percentage,
        CAST(NULL AS DECIMAL(38, 9)) AS tax_percentage,
        CAST(NULL AS DECIMAL(38, 9)) AS commission_percentage,
        CAST(NULL AS VARCHAR) AS export_file,
        CAST(timezone('UTC', purchased_at) AS DATE) AS source_date,
        'UTC' AS source_tz,
        scan_pulled_at AS pulled_at,
        scan_pull_id AS pull_id
    FROM st_rows
)
SELECT
    o.provider AS provider,
    o.account_id AS account_id,
    o.observation_source AS observation_source,
    o.transaction_id AS transaction_id,
    o.store_transaction_id AS store_transaction_id,
    o.original_store_transaction_id AS original_store_transaction_id,
    o.rc_original_app_user_id AS rc_original_app_user_id,
    o.rc_last_seen_app_user_id_alias AS rc_last_seen_app_user_id_alias,
    o.product_id AS product_id,
    o.product_display_name AS product_display_name,
    o.store AS store,
    o.platform AS platform,
    o.country AS country,
    o.country_source AS country_source,
    o.environment AS environment,
    o.ownership_type AS ownership_type,
    o.product_duration AS product_duration,
    o.presented_offering AS presented_offering,
    o.offer AS offer,
    o.offer_type AS offer_type,
    o.purchased_at AS purchased_at,
    o.expires_at AS expires_at,
    o.effective_end_time AS effective_end_time,
    o.auto_resume_time AS auto_resume_time,
    o.refunded_at AS refunded_at,
    o.unsubscribe_detected_at AS unsubscribe_detected_at,
    o.billing_issues_detected_at AS billing_issues_detected_at,
    o.updated_at AS updated_at,
    o.is_auto_renewable AS is_auto_renewable,
    o.is_trial_period AS is_trial_period,
    o.is_in_intro_offer_period AS is_in_intro_offer_period,
    o.is_trial_conversion AS is_trial_conversion,
    o.renewal_number AS renewal_number,
    o.currency AS currency,
    o.price AS price,
    o.purchase_price AS purchase_price,
    o.price_usd AS price_usd,
    o.purchase_price_usd AS purchase_price_usd,
    o.commission AS commission,
    o.tax AS tax,
    o.proceeds AS proceeds,
    o.commission_usd AS commission_usd,
    o.tax_usd AS tax_usd,
    o.proceeds_usd AS proceeds_usd,
    o.takehome_percentage AS takehome_percentage,
    o.tax_percentage AS tax_percentage,
    o.commission_percentage AS commission_percentage,
    o.export_file AS export_file,
    o.source_date AS source_date,
    o.source_tz AS source_tz,
    p.project_id AS project_id,
    o.pulled_at AS pulled_at,
    o.pull_id AS pull_id
FROM observed AS o
LEFT JOIN rc_projects AS p ON p.source = 'revenuecat' AND p.account_id = o.account_id
