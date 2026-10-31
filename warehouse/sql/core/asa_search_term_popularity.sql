-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per search term, country, genre and period, from the winning pull of its account period
-- keys: account_id, source_date, granularity, country_reported, genre, search_term
-- partition: source_date
-- Apple Ads search term popularity (C-10, P4.12): Apple's own rank and popularity of App Store search terms
-- (1-5 and 1-100 scales in separate columns; vendor_computed, D-10), read for the countries the ad
-- account's campaigns target. source_date is the period's first day (UTC). replace_scope (V-02): the
-- periods starting in a pull's window are replaced in full by its newest pull. The rows are no campaign's:
-- they carry the ad account (no project_id), so a project sees them only when the account serves it alone
-- (U-09).
WITH pulls AS (
    SELECT source, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'apple_ads' AND stream = 'search_term_popularity'
),
covered AS (
    SELECT
        source, account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
winners AS (
    SELECT c.source, c.account_id, c.source_date, p.data_pull_id, p.pulled_at, p.pull_id
    FROM covered AS c
    JOIN pulls AS p ON p.source = c.source AND p.account_id = c.account_id AND p.pull_id = c.pull_id
    QUALIFY row_number() OVER (
        PARTITION BY c.account_id, c.source_date ORDER BY p.pulled_at DESC, p.pull_id DESC
    ) = 1
)
SELECT
    w.source AS platform,
    r.account_id AS account_id,
    r.source_date AS source_date,
    r.period_end AS period_end,
    r.source_tz AS source_tz,
    r.granularity AS granularity,
    r.country AS country,
    r.country_reported AS country_reported,
    r.genre AS genre,
    r.search_term AS search_term,
    r.rank AS rank,
    r.popularity_1_5 AS popularity_1_5,
    r.popularity_1_100 AS popularity_1_100,
    true AS vendor_computed,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM winners AS w
JOIN raw.apple_ads__search_term_popularity AS r
    ON r.account_id = w.account_id AND r.source_date = w.source_date AND r.pull_id = w.data_pull_id
