-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per paywall event of a revenue provider
-- keys: provider, account_id, event_id
-- Paywall events as the provider reports them. MIA counts nothing (U-01).
-- - Adapty (C-02): the paywall visits file of the cloud export, one paywall_view per visit_key (a hash of
--   profile, showing time, placement and paywall revision; daily files and manual range exports overlap, the
--   first copy pulled is kept); project_id from the adapty_app binding.
-- - Superwall (C-03): the paywall_open, paywall_close and paywall_decline SDK events of sw.events_rep. Each
--   events pull replaces its application days (replace_scope, the hourly pulls re-read 48 hours); inside the
--   winning pull one row per event_key (replica copies not merged yet repeat a row); sandbox events stay in
--   raw. The placement is the documented $presented_by_event_name property; project_id from the
--   superwall_app binding (U-09).
WITH visits AS (
    SELECT *
    FROM raw.adapty__paywall_visits
    QUALIFY row_number() OVER (PARTITION BY account_id, visit_key ORDER BY pulled_at, pull_id) = 1
),
adapty_rows AS (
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
        v.pulled_at AS pulled_at,
        v.pull_id AS pull_id
    FROM visits AS v
),
sw_pulls AS (
    -- every published events pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'superwall' AND stream = 'events'
),
sw_covered AS (
    SELECT
        account_id, pull_id, data_pull_id, pulled_at,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM sw_pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
sw_winners AS (
    SELECT *
    FROM sw_covered
    QUALIFY row_number() OVER (
        PARTITION BY account_id, source_date ORDER BY pulled_at DESC, pull_id DESC
    ) = 1
),
sw_events AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id
    FROM sw_winners AS w
    JOIN raw.superwall__events AS r
        ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id AND r.source_date = w.source_date
    WHERE r.name IN ('paywall_open', 'paywall_close', 'paywall_decline')
        AND NOT coalesce(r.is_sandbox, false)
    QUALIFY row_number() OVER (PARTITION BY r.account_id, r.event_key ORDER BY r.ts) = 1
),
superwall_rows AS (
    SELECT
        'superwall' AS provider,
        e.account_id AS account_id,
        e.event_key AS event_id,
        CASE e.name
            WHEN 'paywall_open' THEN 'paywall_view'
            WHEN 'paywall_close' THEN 'paywall_close'
            ELSE 'paywall_decline'
        END AS event_type,
        e.ts AS occurred_at,
        e.source_date AS source_date,
        e.app_user_id AS user_key,
        CAST(NULL AS VARCHAR) AS store,
        json_extract_string(e.props, '$."$presented_by_event_name"') AS placement_id,
        CAST(NULL AS VARCHAR) AS paywall_name,
        CAST(NULL AS VARCHAR) AS paywall_revision,
        CAST(NULL AS VARCHAR) AS experiment_name,
        CAST(NULL AS VARCHAR) AS experiment_revision,
        CAST(NULL AS VARCHAR) AS country,
        CAST(NULL AS TIMESTAMPTZ) AS installed_at,
        e.won_at AS pulled_at,
        e.won_pull_id AS pull_id
    FROM sw_events AS e
),
events AS (
    SELECT * FROM adapty_rows
    UNION ALL BY NAME
    SELECT * FROM superwall_rows
),
bound AS (
    SELECT
        source,
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE (source = 'adapty' AND selector_type = 'adapty_app')
        OR (source = 'superwall' AND selector_type = 'superwall_app')
    GROUP BY source, selector_value
)
SELECT
    e.provider AS provider,
    e.account_id AS account_id,
    e.event_id AS event_id,
    e.event_type AS event_type,
    e.occurred_at AS occurred_at,
    e.source_date AS source_date,
    e.user_key AS user_key,
    e.store AS store,
    e.placement_id AS placement_id,
    e.paywall_name AS paywall_name,
    e.paywall_revision AS paywall_revision,
    e.experiment_name AS experiment_name,
    e.experiment_revision AS experiment_revision,
    e.country AS country,
    e.installed_at AS installed_at,
    p.project_id AS project_id,
    e.pulled_at AS pulled_at,
    e.pull_id AS pull_id
FROM events AS e
LEFT JOIN bound AS p ON p.source = e.provider AND p.account_id = e.account_id
