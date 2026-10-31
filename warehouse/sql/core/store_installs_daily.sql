-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store app, source day and country
-- keys: source, store_app_ref, source_date, country
-- partition: source_date
-- Store install counts as each store reports them (replace_scope by account day). App Store Connect
-- reports first-time downloads and redownloads; Google Play reports first-time users and install events
-- (reinstalls included). project_id comes from the store_app binding of the app (U-09).
WITH reported AS (
    SELECT
        source, account_id, app_ref, source_date, country, first_time_downloads AS first_time_installs,
        redownloads, CAST(NULL AS BIGINT) AS install_events, source_revision, pulled_at, pull_id
    FROM raw.app_store_connect__installs_daily
    UNION ALL BY NAME
    SELECT
        source, account_id, app_ref, source_date, country, daily_user_installs AS first_time_installs,
        CAST(NULL AS BIGINT) AS redownloads, install_events, source_revision, pulled_at, pull_id
    FROM raw.google_play__installs_daily
),
winning AS (
    SELECT
        source, account_id, app_ref, source_date, country, first_time_installs, redownloads,
        install_events, source_revision, pulled_at, pull_id
    FROM reported
    QUALIFY dense_rank() OVER (
        PARTITION BY source, account_id, source_date
        ORDER BY source_revision DESC NULLS LAST, pulled_at DESC, pull_id DESC
    ) = 1
),
app_projects AS (
    SELECT
        source,
        selector_value AS app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'store_app'
    GROUP BY source, selector_value
)
SELECT
    w.source AS source,
    w.account_id AS account_id,
    w.app_ref AS store_app_ref,
    w.source_date AS source_date,
    w.country AS country,
    w.first_time_installs AS first_time_installs,
    w.redownloads AS redownloads,
    w.install_events AS install_events,
    p.project_id AS project_id,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM winning AS w
LEFT JOIN app_projects AS p ON p.source = w.source AND p.app_ref = w.app_ref
