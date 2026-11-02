-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform campaign, source day, measurement product and action type in every complete pull of its account day
-- keys: platform, campaign_id, source_date, measurement_product, action_type, pull_id
-- partition: source_date
-- Every pull version of core.ad_conversions_daily (P7.05, V-02): the rows of every complete pull of an
-- account day, the replacement rule not applied, with the validity interval and retracted_at derived exactly
-- as in hist.ad_perf_campaign_country_daily_versions (ADR-0026). The rows whose valid_to is 'infinity' are
-- core.ad_conversions_daily. Measurement products overlap and are never added to each other (U-01).
WITH reported AS (
    SELECT
        source, account_id, campaign_id, source_date, source_tz, measurement_product, action_type,
        action_name, action_category, value_count, value_amount, currency, source_revision, pulled_at, pull_id
    FROM raw.google_ads__conversions_daily
    UNION ALL BY NAME
    SELECT
        source, account_id, campaign_id, source_date, source_tz, measurement_product, action_type,
        value_count, value_amount, currency, source_revision, pulled_at, pull_id
    FROM raw.meta_ads__conversions_daily
),
pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source, account_id, pull_id, data_pull_id, pulled_at, source_revision, window_start, window_end
    FROM raw.published_pulls
    WHERE stream = 'conversions_daily' AND source IN ('google_ads', 'meta_ads')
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
ranked AS (
    SELECT
        c.source, c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at,
        coalesce(p.source_revision, d.row_revision) AS source_revision,
        struct_pack(
            has_revision := coalesce(p.source_revision, d.row_revision) IS NOT NULL,
            revision := coalesce(p.source_revision, d.row_revision, ''),
            pulled_at := p.pulled_at,
            pull_id := p.pull_id
        ) AS precedence
    FROM covered AS c
    JOIN pulls AS p ON p.source = c.source AND p.account_id = c.account_id AND p.pull_id = c.pull_id
    LEFT JOIN row_days AS d
        ON d.source = p.source AND d.account_id = p.account_id AND d.data_pull_id = p.data_pull_id
        AND d.source_date = c.source_date
),
replayed AS (
    -- in pulled_at order: does the pull outrank every earlier pull of its account day?
    SELECT
        *,
        max(precedence) OVER (
            PARTITION BY source, account_id, source_date ORDER BY pulled_at, pull_id
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ) AS earlier_best
    FROM ranked
),
wins AS (
    SELECT
        source, account_id, source_date, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (PARTITION BY source, account_id, source_date ORDER BY pulled_at, pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM replayed
    WHERE earlier_best IS NULL OR precedence > earlier_best
),
versions AS (
    SELECT
        r.source, r.account_id, r.campaign_id, r.source_date, r.source_tz, r.measurement_product,
        r.action_type, r.action_name, r.action_category, r.value_count, r.value_amount, r.currency,
        k.source_revision, k.pulled_at, k.pull_id, w.valid_from, w.valid_to
    FROM replayed AS k
    JOIN reported AS r
        ON r.source = k.source AND r.account_id = k.account_id AND r.source_date = k.source_date
        AND r.pull_id = k.data_pull_id
    LEFT JOIN wins AS w
        ON w.source = k.source AND w.account_id = k.account_id AND w.source_date = k.source_date
        AND w.pull_id = k.pull_id
),
key_history AS (
    -- per key: still in core, and when the last winning version holding it ended
    SELECT
        source, account_id, source_date, campaign_id, measurement_product, action_type,
        coalesce(bool_or(valid_to = CAST('infinity' AS TIMESTAMPTZ)), false) AS current,
        max(valid_to) AS left_core_at
    FROM versions
    GROUP BY source, account_id, source_date, campaign_id, measurement_product, action_type
),
retracted AS (
    SELECT
        v.*,
        CASE WHEN NOT h.current THEN min(greatest(coalesce(h.left_core_at, v.pulled_at), v.pulled_at)) OVER (
            PARTITION BY v.source, v.account_id, v.source_date, v.campaign_id, v.source_tz,
                v.measurement_product, v.action_type, v.action_name, v.action_category, v.value_count,
                v.value_amount, v.currency
        ) END AS retracted_at
    FROM versions AS v
    JOIN key_history AS h
        ON h.source = v.source AND h.account_id = v.account_id AND h.source_date = v.source_date
        AND h.campaign_id IS NOT DISTINCT FROM v.campaign_id
        AND h.measurement_product IS NOT DISTINCT FROM v.measurement_product
        AND h.action_type IS NOT DISTINCT FROM v.action_type
)
SELECT
    v.source AS platform,
    v.account_id AS account_id,
    v.campaign_id AS campaign_id,
    v.source_date AS source_date,
    v.source_tz AS source_tz,
    v.measurement_product AS measurement_product,
    v.action_type AS action_type,
    v.action_name AS action_name,
    v.action_category AS action_category,
    CAST(v.value_count AS DECIMAL(38, 9)) AS value_count,
    CAST(v.value_amount AS DECIMAL(38, 9)) AS value_amount,
    v.currency AS currency,
    l.project_id AS project_id,
    v.source_revision AS source_revision,
    v.pulled_at AS pulled_at,
    v.pull_id AS pull_id,
    v.valid_from AS valid_from,
    v.valid_to AS valid_to,
    v.retracted_at AS retracted_at
FROM retracted AS v
LEFT JOIN link.campaign_app AS l ON l.platform = v.source AND l.campaign_id = v.campaign_id
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
