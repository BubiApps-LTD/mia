-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider transaction (its newest observation), in every complete pull that held it
-- keys: provider, account_id, observation_source, transaction_id, pull_id
-- Every pull version of core.transactions (P7.15, V-02): the rows of every complete pull, the replacement
-- rule not applied. The model is core.transactions with each winner selection replayed in pulled_at order
-- under the core precedence: valid_from is the pulled_at at which a version became the one core shows,
-- valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a
-- version that never won). The open versions are core.transactions; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
WITH export_ranked AS (
    -- keyed_upsert on the store transaction id: the newest updated_at, then the newest pull
    SELECT
        *,
        struct_pack(
            has_revision := updated_at IS NOT NULL,
            revision := coalesce(updated_at, CAST('-infinity' AS TIMESTAMPTZ)),
            pulled_at := pulled_at,
            pull_id := pull_id
        ) AS precedence
    FROM raw.revenuecat__transactions
),
export_wins AS (
    -- in pulled_at order: a revision wins when it outranks every earlier one of its transaction
    SELECT
        account_id, store_transaction_id, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (PARTITION BY account_id, store_transaction_id ORDER BY pulled_at, pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT
            *,
            max(precedence) OVER (
                PARTITION BY account_id, store_transaction_id ORDER BY pulled_at, pull_id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ) AS earlier_best
        FROM export_ranked
    )
    WHERE earlier_best IS NULL OR precedence > earlier_best
),
export_rows AS (
    -- every revision of a transaction; valid_from/valid_to NULL for one that never won
    SELECT a.* EXCLUDE (precedence), w.valid_from, w.valid_to
    FROM export_ranked AS a
    LEFT JOIN export_wins AS w
        ON w.account_id = a.account_id AND w.store_transaction_id = a.store_transaction_id
        AND w.pull_id = a.pull_id
),
export_accounts AS (
    -- since when a project has export files: its REST purchases leave core then
    SELECT account_id, min(pulled_at) AS export_since
    FROM raw.revenuecat__transactions
    GROUP BY account_id
),
reads AS (
    -- every customer each published REST pull read in full (a purchase row or its marker row, P4.21); an
    -- unchanged pull reads data_pull_id (V-08)
    SELECT DISTINCT s.account_id, r.customer_id, s.pull_id, s.data_pull_id, s.pulled_at
    FROM raw.published_pulls AS s
    JOIN raw.revenuecat__purchases AS r ON r.account_id = s.account_id AND r.pull_id = s.data_pull_id
    WHERE s.source = 'revenuecat' AND s.stream = 'purchases'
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
scans AS (
    -- replace_scope by account x customer: a read holds the customer's purchases until its next read
    SELECT
        s.*,
        coalesce(
            lead(s.pulled_at) OVER (PARTITION BY s.account_id, s.customer_id ORDER BY s.pulled_at, s.pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS next_scan_at,
        coalesce(e.export_since, CAST('infinity' AS TIMESTAMPTZ)) AS export_since,
        coalesce((
            -- a newer legacy full scan without a row for the customer ends the read (as in core.transactions)
            SELECT min(f.pulled_at)
            FROM legacy_reads AS f
            WHERE f.account_id = s.account_id
                AND (f.pulled_at > s.pulled_at OR (f.pulled_at = s.pulled_at AND f.pull_id > s.pull_id))
        ), CAST('infinity' AS TIMESTAMPTZ)) AS next_full_at
    FROM reads AS s
    LEFT JOIN export_accounts AS e ON e.account_id = s.account_id
),
delisted AS (
    -- a read with purchases ends early at the first customer list before the next read that no longer has
    -- the customer (as in core.transactions)
    SELECT s.account_id, s.customer_id, s.pull_id, min(n.pulled_at) AS delisted_at
    FROM scans AS s
    JOIN lists AS n ON n.account_id = s.account_id AND n.pulled_at > s.pulled_at AND n.pulled_at < s.next_scan_at
    WHERE EXISTS (
        SELECT 1
        FROM raw.revenuecat__purchases AS p
        WHERE p.account_id = s.account_id AND p.pull_id = s.data_pull_id AND p.customer_id = s.customer_id
            AND p.purchase_id IS NOT NULL
    )
    AND NOT EXISTS (
        SELECT 1
        FROM raw.revenuecat__customers AS c
        WHERE c.account_id = n.account_id AND c.pull_id = n.data_pull_id AND c.customer_id = s.customer_id
    )
    GROUP BY s.account_id, s.customer_id, s.pull_id
),
observed_reads AS (
    -- every read row of a purchase with the next read that holds the same purchase, under any customer: a
    -- moved purchase (a transfer) shows its newest observation (as in core.transactions, P4 review r1)
    SELECT
        l.*, p.purchase_id,
        coalesce(
            lead(l.pulled_at) OVER (PARTITION BY l.account_id, p.purchase_id ORDER BY l.pulled_at, l.pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS next_seen_at
    FROM scans AS l
    JOIN raw.revenuecat__purchases AS p
        ON p.account_id = l.account_id AND p.pull_id = l.data_pull_id AND p.customer_id = l.customer_id
    WHERE p.purchase_id IS NOT NULL
),
rest_rows AS (
    SELECT
        p.*, l.pulled_at AS scan_pulled_at, l.pull_id AS scan_pull_id,
        CASE WHEN l.pulled_at < l.export_since THEN l.pulled_at END AS valid_from,
        CASE WHEN l.pulled_at < l.export_since THEN least(
            l.next_scan_at, l.next_full_at, l.next_seen_at, l.export_since,
            coalesce(d.delisted_at, CAST('infinity' AS TIMESTAMPTZ))
        ) END AS valid_to
    FROM observed_reads AS l
    LEFT JOIN delisted AS d
        ON d.account_id = l.account_id AND d.customer_id = l.customer_id AND d.pull_id = l.pull_id
    JOIN raw.revenuecat__purchases AS p
        ON p.account_id = l.account_id AND p.pull_id = l.data_pull_id AND p.customer_id = l.customer_id
        AND p.purchase_id = l.purchase_id
),
st_reads AS (
    -- every customer each published subscription_transactions pull read in full (a transaction row or its
    -- marker row, P14.11); an unchanged pull reads data_pull_id (V-08)
    SELECT DISTINCT s.account_id, r.customer_id, s.pull_id, s.data_pull_id, s.pulled_at
    FROM raw.published_pulls AS s
    JOIN raw.revenuecat__subscription_transactions AS r
        ON r.account_id = s.account_id AND r.pull_id = s.data_pull_id
    WHERE s.source = 'revenuecat' AND s.stream = 'subscription_transactions'
),
st_scans AS (
    -- replace_scope by account x customer: a read holds the customer's transactions until its next read
    SELECT
        s.*,
        coalesce(
            lead(s.pulled_at) OVER (PARTITION BY s.account_id, s.customer_id ORDER BY s.pulled_at, s.pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS next_scan_at,
        coalesce(e.export_since, CAST('infinity' AS TIMESTAMPTZ)) AS export_since
    FROM st_reads AS s
    LEFT JOIN export_accounts AS e ON e.account_id = s.account_id
),
st_delisted AS (
    -- a read with transactions ends early at the first customer list before the next read that no longer
    -- has the customer (as in core.transactions)
    SELECT s.account_id, s.customer_id, s.pull_id, min(n.pulled_at) AS delisted_at
    FROM st_scans AS s
    JOIN lists AS n ON n.account_id = s.account_id AND n.pulled_at > s.pulled_at AND n.pulled_at < s.next_scan_at
    WHERE EXISTS (
        SELECT 1
        FROM raw.revenuecat__subscription_transactions AS t
        WHERE t.account_id = s.account_id AND t.pull_id = s.data_pull_id AND t.customer_id = s.customer_id
            AND t.transaction_id IS NOT NULL
    )
    AND NOT EXISTS (
        SELECT 1
        FROM raw.revenuecat__customers AS c
        WHERE c.account_id = n.account_id AND c.pull_id = n.data_pull_id AND c.customer_id = s.customer_id
    )
    GROUP BY s.account_id, s.customer_id, s.pull_id
),
st_observed AS (
    -- every read row of a transaction with the next read that holds the same transaction, under any
    -- customer: a moved subscription shows its newest observation (as in core.transactions)
    SELECT
        l.*, t.transaction_id,
        coalesce(
            lead(l.pulled_at) OVER (PARTITION BY l.account_id, t.transaction_id ORDER BY l.pulled_at, l.pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS next_seen_at
    FROM st_scans AS l
    JOIN raw.revenuecat__subscription_transactions AS t
        ON t.account_id = l.account_id AND t.pull_id = l.data_pull_id AND t.customer_id = l.customer_id
    WHERE t.transaction_id IS NOT NULL
),
st_rows AS (
    SELECT
        t.*, l.pulled_at AS scan_pulled_at, l.pull_id AS scan_pull_id,
        CASE WHEN l.pulled_at < l.export_since THEN l.pulled_at END AS valid_from,
        CASE WHEN l.pulled_at < l.export_since THEN least(
            l.next_scan_at, l.next_seen_at, l.export_since,
            coalesce(d.delisted_at, CAST('infinity' AS TIMESTAMPTZ))
        ) END AS valid_to
    FROM st_observed AS l
    LEFT JOIN st_delisted AS d
        ON d.account_id = l.account_id AND d.customer_id = l.customer_id AND d.pull_id = l.pull_id
    JOIN raw.revenuecat__subscription_transactions AS t
        ON t.account_id = l.account_id AND t.pull_id = l.data_pull_id AND t.customer_id = l.customer_id
        AND t.transaction_id = l.transaction_id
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
        pull_id,
        valid_from,
        valid_to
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
        scan_pull_id AS pull_id,
        valid_from,
        valid_to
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
        scan_pull_id AS pull_id,
        valid_from,
        valid_to
    FROM st_rows
),
versioned AS (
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
        o.pull_id AS pull_id,
        o.valid_from AS valid_from,
        o.valid_to AS valid_to
    FROM observed AS o
    LEFT JOIN rc_projects AS p ON p.source = 'revenuecat' AND p.account_id = o.account_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.provider, v.account_id, v.observation_source, v.transaction_id
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.provider, v.account_id, v.observation_source, v.transaction_id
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
            k.provider, k.account_id, k.observation_source, k.transaction_id, k.store_transaction_id,
            k.original_store_transaction_id, k.rc_original_app_user_id, k.rc_last_seen_app_user_id_alias,
            k.product_id, k.product_display_name, k.store, k.platform, k.country, k.country_source,
            k.environment, k.ownership_type, k.product_duration, k.presented_offering, k.offer, k.offer_type,
            k.purchased_at, k.expires_at, k.effective_end_time, k.auto_resume_time,
            k.refunded_at, k.unsubscribe_detected_at, k.billing_issues_detected_at, k.updated_at,
            k.is_auto_renewable, k.is_trial_period, k.is_in_intro_offer_period, k.is_trial_conversion,
            k.renewal_number, k.currency, k.price, k.purchase_price, k.price_usd, k.purchase_price_usd,
            k.commission, k.tax, k.proceeds, k.commission_usd, k.tax_usd, k.proceeds_usd, k.takehome_percentage, k.tax_percentage, k.commission_percentage, k.export_file, k.source_date,
            k.source_tz, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.provider AS provider,
    r.account_id AS account_id,
    r.observation_source AS observation_source,
    r.transaction_id AS transaction_id,
    r.store_transaction_id AS store_transaction_id,
    r.original_store_transaction_id AS original_store_transaction_id,
    r.rc_original_app_user_id AS rc_original_app_user_id,
    r.rc_last_seen_app_user_id_alias AS rc_last_seen_app_user_id_alias,
    r.product_id AS product_id,
    r.product_display_name AS product_display_name,
    r.store AS store,
    r.platform AS platform,
    r.country AS country,
    r.country_source AS country_source,
    r.environment AS environment,
    r.ownership_type AS ownership_type,
    r.product_duration AS product_duration,
    r.presented_offering AS presented_offering,
    r.offer AS offer,
    r.offer_type AS offer_type,
    r.purchased_at AS purchased_at,
    r.expires_at AS expires_at,
    r.effective_end_time AS effective_end_time,
    r.auto_resume_time AS auto_resume_time,
    r.refunded_at AS refunded_at,
    r.unsubscribe_detected_at AS unsubscribe_detected_at,
    r.billing_issues_detected_at AS billing_issues_detected_at,
    r.updated_at AS updated_at,
    r.is_auto_renewable AS is_auto_renewable,
    r.is_trial_period AS is_trial_period,
    r.is_in_intro_offer_period AS is_in_intro_offer_period,
    r.is_trial_conversion AS is_trial_conversion,
    r.renewal_number AS renewal_number,
    r.currency AS currency,
    r.price AS price,
    r.purchase_price AS purchase_price,
    r.price_usd AS price_usd,
    r.purchase_price_usd AS purchase_price_usd,
    r.commission AS commission,
    r.tax AS tax,
    r.proceeds AS proceeds,
    r.commission_usd AS commission_usd,
    r.tax_usd AS tax_usd,
    r.proceeds_usd AS proceeds_usd,
    r.takehome_percentage AS takehome_percentage,
    r.tax_percentage AS tax_percentage,
    r.commission_percentage AS commission_percentage,
    r.export_file AS export_file,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
