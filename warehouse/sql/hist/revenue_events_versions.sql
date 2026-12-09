-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per revenue provider event, in every complete pull that held it
-- keys: provider, account_id, event_id, pull_id
-- Every pull version of core.revenue_events (P7.15, V-02): the rows of every complete pull, the replacement
-- rule not applied. The model is core.revenue_events with each winner selection replayed in pulled_at order
-- under the core precedence: valid_from is the pulled_at at which a version became the one core shows,
-- valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a
-- version that never won). The open versions are core.revenue_events; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
WITH lifecycle AS (
    SELECT
        source AS provider, account_id, event_id, event_type, event_type AS raw_event_type, occurred_at,
        source_date, app_user_id AS user_key, app_ref AS store_app_ref, store, product_id,
        CAST(NULL AS VARCHAR) AS environment, price, currency, CAST(NULL AS DECIMAL(38, 9)) AS price_usd,
        country, CAST(NULL AS BIGINT) AS renewal_number, CAST(NULL AS VARCHAR) AS period_type,
        CAST(NULL AS VARCHAR) AS transaction_id, CAST(NULL AS VARCHAR) AS original_transaction_id,
        'signed_price' AS amount_semantics, 'lifecycle' AS observation_source, first_seen_at, pulled_at,
        pull_id,
        -- the first copy pulled of an event is core from its pull on; a later copy never is
        CASE WHEN row_number() OVER (PARTITION BY source, account_id, event_id ORDER BY pulled_at, pull_id) = 1
            THEN pulled_at END AS valid_from,
        CASE WHEN row_number() OVER (PARTITION BY source, account_id, event_id ORDER BY pulled_at, pull_id) = 1
            THEN CAST('infinity' AS TIMESTAMPTZ) END AS valid_to
    FROM raw.revenuecat__events
),
export_ranked AS (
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
export_tx AS (
    -- every revision of a transaction; valid_from/valid_to NULL for one that never won
    SELECT a.* EXCLUDE (precedence), w.valid_from, w.valid_to
    FROM export_ranked AS a
    LEFT JOIN export_wins AS w
        ON w.account_id = a.account_id AND w.store_transaction_id = a.store_transaction_id
        AND w.pull_id = a.pull_id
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
        'export' AS observation_source, CAST(NULL AS TIMESTAMPTZ) AS first_seen_at, pulled_at, pull_id,
        valid_from, valid_to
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
        CAST(NULL AS TIMESTAMPTZ) AS first_seen_at, pulled_at, pull_id, valid_from, valid_to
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
export_reported AS (
    -- since when the export reports a transaction's purchase (its first revision) and its refund (the first
    -- winning revision with refunded_at; a refund is never taken back); a webhook event of that kind and
    -- transaction leaves core then
    SELECT
        account_id, store_transaction_id AS transaction_id,
        min(pulled_at) AS purchase_at,
        min(valid_from) FILTER (WHERE refunded_at IS NOT NULL) AS refund_at
    FROM export_tx
    GROUP BY account_id, store_transaction_id
),
webhook_events AS (
    SELECT
        'revenuecat' AS provider, w.account_id, w.event_id, w.common_type AS event_type,
        w.event_type AS raw_event_type, w.occurred_at, w.source_date, w.app_user_id AS user_key,
        CAST(NULL AS VARCHAR) AS store_app_ref, lower(w.store) AS store, w.product_id,
        lower(w.environment) AS environment, w.price_in_purchased_currency AS price, w.currency,
        w.price_usd, w.country, w.renewal_number, w.period_type, w.transaction_id,
        w.original_transaction_id, 'signed_price' AS amount_semantics, 'webhook' AS observation_source,
        CAST(NULL AS TIMESTAMPTZ) AS first_seen_at, w.pulled_at, w.pull_id,
        CASE WHEN w.pulled_at < coalesce(w.dropped_at, CAST('infinity' AS TIMESTAMPTZ)) THEN w.pulled_at END
            AS valid_from,
        CASE WHEN w.pulled_at < coalesce(w.dropped_at, CAST('infinity' AS TIMESTAMPTZ))
            THEN coalesce(w.dropped_at, CAST('infinity' AS TIMESTAMPTZ)) END AS valid_to
    FROM (
        SELECT
            h.*,
            CASE
                WHEN h.common_type = 'refund' THEN x.refund_at
                WHEN h.common_type IN (
                    'trial_start', 'trial_convert', 'initial_purchase', 'renewal', 'non_renewing_purchase'
                ) THEN x.purchase_at
            END AS dropped_at
        FROM webhook AS h
        LEFT JOIN export_reported AS x ON x.account_id = h.account_id AND x.transaction_id = h.transaction_id
    ) AS w
),
lists AS (
    -- every published customer list of the project; an unchanged one reads data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'revenuecat' AND stream = 'customers'
),
ce_reads AS (
    -- every customer each published customer_events pull read in full (an event row or its marker row,
    -- P14.11); a read holds the customer's events until its next read (replace_scope by account x customer)
    SELECT
        s.*,
        coalesce(
            lead(s.pulled_at) OVER (PARTITION BY s.account_id, s.customer_id ORDER BY s.pulled_at, s.pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS next_scan_at
    FROM (
        SELECT DISTINCT l.account_id, r.customer_id, l.pull_id, l.data_pull_id, l.pulled_at
        FROM raw.published_pulls AS l
        JOIN raw.revenuecat__customer_events AS r ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id
        WHERE l.source = 'revenuecat' AND l.stream = 'customer_events'
    ) AS s
),
ce_delisted AS (
    -- a read with events ends early at the first customer list before the next read that no longer has the
    -- customer (as in core.revenue_events)
    SELECT s.account_id, s.customer_id, s.pull_id, min(n.pulled_at) AS delisted_at
    FROM ce_reads AS s
    JOIN lists AS n ON n.account_id = s.account_id AND n.pulled_at > s.pulled_at AND n.pulled_at < s.next_scan_at
    WHERE EXISTS (
        SELECT 1
        FROM raw.revenuecat__customer_events AS e
        WHERE e.account_id = s.account_id AND e.pull_id = s.data_pull_id AND e.customer_id = s.customer_id
            AND e.event_id IS NOT NULL
    )
    AND NOT EXISTS (
        SELECT 1
        FROM raw.revenuecat__customers AS c
        WHERE c.account_id = n.account_id AND c.pull_id = n.data_pull_id AND c.customer_id = s.customer_id
    )
    GROUP BY s.account_id, s.customer_id, s.pull_id
),
rest AS (
    -- every read row of an event with the next read that holds the same event id, under any customer
    SELECT
        e.*,
        l.pulled_at AS scan_pulled_at,
        l.pull_id AS scan_pull_id,
        l.next_scan_at,
        coalesce(d.delisted_at, CAST('infinity' AS TIMESTAMPTZ)) AS delisted_at,
        coalesce(
            lead(l.pulled_at) OVER (PARTITION BY l.account_id, e.event_id ORDER BY l.pulled_at, l.pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS next_seen_at,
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
    FROM ce_reads AS l
    LEFT JOIN ce_delisted AS d
        ON d.account_id = l.account_id AND d.customer_id = l.customer_id AND d.pull_id = l.pull_id
    JOIN raw.revenuecat__customer_events AS e
        ON e.account_id = l.account_id AND e.pull_id = l.data_pull_id AND e.customer_id = l.customer_id
    WHERE e.event_id IS NOT NULL
),
rest_cut AS (
    -- when a rest event leaves core for good: the webhook delivered the same event id, or (purchase and
    -- refund events) the project got its first export file
    SELECT
        r.*,
        least(
            coalesce((
                SELECT min(w.pulled_at)
                FROM raw.revenuecat__webhook_events AS w
                WHERE w.account_id = r.account_id AND w.event_id = r.event_id AND w.event_type <> 'TEST'
            ), CAST('infinity' AS TIMESTAMPTZ)),
            CASE WHEN r.common_type IN (
                'trial_start', 'trial_convert', 'initial_purchase', 'renewal', 'non_renewing_purchase', 'refund'
            ) THEN coalesce((
                SELECT min(x.pulled_at) FROM raw.revenuecat__transactions AS x WHERE x.account_id = r.account_id
            ), CAST('infinity' AS TIMESTAMPTZ)) ELSE CAST('infinity' AS TIMESTAMPTZ) END
        ) AS cut_at
    FROM rest AS r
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
        CAST(NULL AS TIMESTAMPTZ) AS first_seen_at, r.scan_pulled_at AS pulled_at, r.scan_pull_id AS pull_id,
        CASE WHEN r.scan_pulled_at < r.cut_at THEN r.scan_pulled_at END AS valid_from,
        CASE WHEN r.scan_pulled_at < r.cut_at
            THEN least(r.next_scan_at, r.next_seen_at, r.delisted_at, r.cut_at) END AS valid_to
    FROM rest_cut AS r
),
adapty AS (
    SELECT
        *,
        -- the first copy pulled of an event is core from its pull on; a later copy never is
        CASE WHEN row_number() OVER (PARTITION BY account_id, event_key ORDER BY pulled_at, pull_id) = 1
            THEN pulled_at END AS valid_from,
        CASE WHEN row_number() OVER (PARTITION BY account_id, event_key ORDER BY pulled_at, pull_id) = 1
            THEN CAST('infinity' AS TIMESTAMPTZ) END AS valid_to
    FROM raw.adapty__events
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
        CAST(NULL AS TIMESTAMPTZ) AS first_seen_at, pulled_at, pull_id, valid_from, valid_to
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
),
versioned AS (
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
        e.pull_id AS pull_id,
        e.valid_from AS valid_from,
        e.valid_to AS valid_to
    FROM events AS e
    LEFT JOIN bound AS p ON p.source = e.provider AND p.account_id = e.account_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.provider, v.account_id, v.event_id
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.provider, v.account_id, v.event_id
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
            k.provider, k.account_id, k.event_id, k.event_type, k.raw_event_type, k.occurred_at,
            k.source_date, k.user_key, k.store_app_ref, k.store, k.product_id, k.environment, k.price,
            k.currency, k.price_usd, k.amount_semantics, k.country, k.renewal_number, k.period_type,
            k.transaction_id, k.original_transaction_id, k.observation_source, k.first_seen_at, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.provider AS provider,
    r.account_id AS account_id,
    r.event_id AS event_id,
    r.event_type AS event_type,
    r.raw_event_type AS raw_event_type,
    r.occurred_at AS occurred_at,
    r.source_date AS source_date,
    r.user_key AS user_key,
    r.store_app_ref AS store_app_ref,
    r.store AS store,
    r.product_id AS product_id,
    r.environment AS environment,
    r.price AS price,
    r.currency AS currency,
    r.price_usd AS price_usd,
    r.amount_semantics AS amount_semantics,
    r.country AS country,
    r.renewal_number AS renewal_number,
    r.period_type AS period_type,
    r.transaction_id AS transaction_id,
    r.original_transaction_id AS original_transaction_id,
    r.observation_source AS observation_source,
    r.first_seen_at AS first_seen_at,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
