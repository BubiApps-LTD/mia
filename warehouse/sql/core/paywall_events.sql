-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per paywall event of a revenue provider
-- keys: provider, account_id, event_id
-- Paywall events as the provider reports them. Adapty (C-02): the paywall visits file of the cloud export,
-- one paywall_view per visit_key (a hash of profile, showing time, placement and paywall revision; daily
-- files and manual range exports overlap, the first copy pulled is kept). MIA counts nothing (U-01);
-- project_id comes from the adapty_app binding (U-09).
WITH visits AS (
    SELECT *
    FROM raw.adapty__paywall_visits
    QUALIFY row_number() OVER (PARTITION BY account_id, visit_key ORDER BY pulled_at, pull_id) = 1
),
bound AS (
    SELECT
        source,
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE source = 'adapty' AND selector_type = 'adapty_app'
    GROUP BY source, selector_value
)
SELECT
    'adapty' AS provider,
    v.account_id AS account_id,
    v.visit_key AS event_id,
    'paywall_view' AS event_type,
    v.paywall_showed_at AS occurred_at,
    v.source_date AS source_date,
    v.profile_id AS user_key,
    v.store AS store,
    v.developer_id AS placement_id,
    v.paywall_name AS paywall_name,
    v.paywall_revision AS paywall_revision,
    v.ab_test_name AS experiment_name,
    v.ab_test_revision AS experiment_revision,
    v.profile_country AS country,
    v.install_date AS installed_at,
    p.project_id AS project_id,
    v.pulled_at AS pulled_at,
    v.pull_id AS pull_id
FROM visits AS v
LEFT JOIN bound AS p ON p.source = 'adapty' AND p.account_id = v.account_id
