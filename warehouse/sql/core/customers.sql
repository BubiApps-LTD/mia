-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider customer
-- keys: provider, account_id, user_key
-- RevenueCat customers as of the newest complete nightly scan of their project (C-01 REST path, P4.03).
-- A full snapshot: the newest scan replaces the project's customers (replace_scope by account).
-- project_id comes from the rc_project binding (U-09).
WITH latest AS (
    -- the newest published scan of each RevenueCat project; an unchanged scan reads its rows from
    -- data_pull_id (V-08), an empty one leaves the project without rows (V-02)
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'revenuecat' AND stream = 'customers'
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
    r.customer_id AS user_key,
    r.first_seen_at AS first_seen_at,
    r.last_seen_at AS last_seen_at,
    r.last_seen_app_version AS last_seen_app_version,
    r.last_seen_country AS last_seen_country,
    r.last_seen_platform AS last_seen_platform,
    r.last_seen_platform_version AS last_seen_platform_version,

    p.project_id AS project_id,
    l.pulled_at AS pulled_at,
    l.pull_id AS pull_id
FROM latest AS l
JOIN raw.revenuecat__customers AS r ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id
LEFT JOIN rc_projects AS p ON p.source = 'revenuecat' AND p.account_id = l.account_id
