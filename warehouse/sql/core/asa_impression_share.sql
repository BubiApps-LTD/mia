-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per Apple Ads app, search term, UTC day and country, from the winning pull of its account day
-- keys: account_id, adam_id, search_term, source_date, country_reported
-- partition: source_date
-- Apple's impression share insight (C-10, P4.12): Apple's own share range, rank and search popularity
-- (vendor_computed, D-10), never recomputed. Days are UTC days. replace_scope (V-02): an account day is
-- replaced in full by its newest pull. project_id is the app's project (U-09): from the app registry
-- (core.apps.apple_adam_id) and the bound Apple Ads campaigns promoting the app; NULL when they name more
-- than one project or none.
WITH pulls AS (
    SELECT source, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'apple_ads' AND stream = 'impression_share'
),
covered AS (
    SELECT
        source, account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
winners AS (
    SELECT c.account_id, c.source_date, p.data_pull_id, p.pulled_at, p.pull_id
    FROM covered AS c
    JOIN pulls AS p ON p.source = c.source AND p.account_id = c.account_id AND p.pull_id = c.pull_id
    QUALIFY row_number() OVER (
        PARTITION BY c.account_id, c.source_date ORDER BY p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
app_links AS (
    SELECT apple_adam_id AS adam_id, project_id
    FROM core.apps
    WHERE apple_adam_id IS NOT NULL
    UNION
    SELECT c.promoted_app_ref AS adam_id, l.project_id
    FROM raw.apple_ads__campaigns AS c
    JOIN link.campaign_app AS l ON l.platform = c.source AND l.campaign_id = c.campaign_id
    WHERE c.promoted_app_ref IS NOT NULL AND l.project_id IS NOT NULL
),
app_projects AS (
    SELECT adam_id, CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM app_links
    GROUP BY adam_id
)
SELECT
    r.account_id AS account_id,
    r.adam_id AS adam_id,
    r.app_name AS app_name,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.country AS country,
    r.country_reported AS country_reported,
    r.search_term AS search_term,
    r.share_low AS share_low,
    r.share_high AS share_high,
    r.rank AS rank,
    r.search_popularity AS search_popularity,
    true AS vendor_computed,
    a.project_id AS project_id,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM winners AS w
JOIN raw.apple_ads__impression_share AS r
    ON r.account_id = w.account_id AND r.source_date = w.source_date AND r.pull_id = w.data_pull_id
LEFT JOIN app_projects AS a ON a.adam_id = r.adam_id
