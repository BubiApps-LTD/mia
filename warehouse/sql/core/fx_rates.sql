-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per reference day, base and quote currency
-- keys: source_date, base, quote
-- partition: source_date
-- ECB daily euro reference rates as published (C-17): rate units of quote for one base (EUR). MIA keeps
-- the rate and converts nothing (U-01, V-04); cross rates are the agent's work. Each ECB pull replaces the
-- days of its window (replace_scope by account day), so a day the ECB withdrew or corrected follows the
-- newest pull. Reference data: no project_id, the same rows for every project.
WITH reported AS (
    SELECT account_id, source_date, source_tz, base, quote, rate, source_revision, pulled_at, pull_id
    FROM raw.ecb_fx__daily_rates
),
pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, source_revision, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'ecb_fx' AND stream = 'daily_rates'
),
row_days AS (
    SELECT account_id, pull_id AS data_pull_id, source_date, max(source_revision) AS row_revision
    FROM reported
    GROUP BY account_id, pull_id, source_date
),
covered AS (
    -- the account days a pull replaces: every day of its window, rows or not, and every day it holds rows for
    SELECT
        account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
    UNION
    SELECT p.account_id, p.pull_id, d.source_date
    FROM pulls AS p
    JOIN row_days AS d ON d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id
),
winners AS (
    -- per account day the pull of the newest source revision, then the newest pull (V-02)
    SELECT c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at
    FROM covered AS c
    JOIN pulls AS p ON p.account_id = c.account_id AND p.pull_id = c.pull_id
    LEFT JOIN row_days AS d
        ON d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id AND d.source_date = c.source_date
    QUALIFY row_number() OVER (
        PARTITION BY c.account_id, c.source_date
        ORDER BY coalesce(p.source_revision, d.row_revision) DESC NULLS LAST, p.pulled_at DESC, p.pull_id DESC
    ) = 1
)
SELECT
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.base AS base,
    r.quote AS quote,
    CAST(r.rate AS DECIMAL(38, 9)) AS rate,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM winners AS w
JOIN reported AS r
    ON r.account_id = w.account_id AND r.source_date = w.source_date AND r.pull_id = w.data_pull_id
