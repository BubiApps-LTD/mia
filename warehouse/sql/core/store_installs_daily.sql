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
pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source, account_id, pull_id, data_pull_id, pulled_at, source_revision, window_start, window_end
    FROM raw.published_pulls
    WHERE stream = 'installs_daily' AND source IN ('app_store_connect', 'google_play')
),
row_days AS (
    SELECT source, account_id, pull_id AS data_pull_id, source_date, max(source_revision) AS row_revision
    FROM reported
    GROUP BY source, account_id, pull_id, source_date
),
covered AS (
    -- the account days a pull replaces: every day of its window, rows or not (an empty scope), and every
    -- day it holds rows for
    SELECT
        source, account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
    UNION
    SELECT p.source, p.account_id, p.pull_id, d.source_date
    FROM pulls AS p
    JOIN row_days AS d
        ON d.source = p.source AND d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id
),
winners AS (
    -- per account day the pull of the newest source revision, then the newest pull (V-02)
    SELECT
        c.source, c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at,
        coalesce(p.source_revision, d.row_revision) AS source_revision
    FROM covered AS c
    JOIN pulls AS p ON p.source = c.source AND p.account_id = c.account_id AND p.pull_id = c.pull_id
    LEFT JOIN row_days AS d
        ON d.source = p.source AND d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id
        AND d.source_date = c.source_date
    QUALIFY row_number() OVER (
        PARTITION BY c.source, c.account_id, c.source_date
        ORDER BY coalesce(p.source_revision, d.row_revision) DESC NULLS LAST, p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
winning AS (
    SELECT
        r.source, r.account_id, r.app_ref, r.source_date, r.country, r.first_time_installs, r.redownloads,
        r.install_events,
        w.source_revision, w.pulled_at, w.pull_id
    FROM winners AS w
    JOIN reported AS r
        ON r.source = w.source AND r.account_id = w.account_id AND r.source_date = w.source_date
        AND r.pull_id = w.data_pull_id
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
