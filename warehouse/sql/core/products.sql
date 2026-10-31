-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider product
-- keys: provider, account_id, product_id
-- RevenueCat's product catalog as of the newest complete scan (P4.03). store is the type of the product's
-- RevenueCat app (app_store, play_store, ...). RevenueCat does not report prices here.
WITH latest AS (
    -- the newest published scan of each RevenueCat project; an unchanged scan reads its rows from
    -- data_pull_id (V-08), an empty one leaves the project without rows (V-02)
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'revenuecat' AND stream = 'products'
    QUALIFY row_number() OVER (PARTITION BY account_id ORDER BY pulled_at DESC, pull_id DESC) = 1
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
    r.product_id AS product_id,
    r.store_identifier AS store_product_id,
    r.app_type AS store,
    r.app_id AS rc_app_id,
    r.type AS type,
    r.subscription_duration AS period,
    r.trial_duration AS trial_period,
    r.grace_period_duration AS grace_period,
    r.display_name AS display_name,
    r.created_at AS created_at,

    p.project_id AS project_id,
    l.pulled_at AS pulled_at,
    l.pull_id AS pull_id
FROM latest AS l
JOIN raw.revenuecat__products AS r ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id
LEFT JOIN rc_projects AS p ON p.source = 'revenuecat' AND p.account_id = l.account_id
