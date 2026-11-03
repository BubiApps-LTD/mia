-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per Google Ads ad group, asset, field type and source day, from the winning pull of its account day, in every complete pull that held it
-- keys: account_id, ad_group_id, asset_id, field_type, source_date, pull_id
-- partition: source_date
-- Every pull version of core.google_asset_perf_daily (P7.15, V-02): the rows of every complete pull, the
-- replacement rule not applied. The model is core.google_asset_perf_daily with each winner selection replayed
-- in pulled_at order under the core precedence: valid_from is the pulled_at at which a version became the one
-- core shows, valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both
-- NULL for a version that never won). The open versions are core.google_asset_perf_daily; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
WITH pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'google_ads' AND stream = 'asset_perf_daily'
),
covered AS (
    SELECT
        account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
replayed AS (
    -- per account day the newest pull (V-02)
    SELECT
        p.pulled_at AS valid_from,
        coalesce(
            lead(p.pulled_at) OVER (PARTITION BY c.account_id, c.source_date ORDER BY p.pulled_at, p.pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to,
        c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at
    FROM covered AS c
    JOIN pulls AS p ON p.account_id = c.account_id AND p.pull_id = c.pull_id
),
winning AS (
    SELECT
        r.account_id, r.campaign_id, r.ad_group_id, r.asset_id, r.asset_type, r.asset_name, r.field_type,
        r.performance_label, r.enabled, r.source_date, r.source_tz, r.impressions, r.clicks, r.spend,
        r.currency, r.conversions, r.conversions_value, w.pulled_at, w.pull_id, w.valid_from, w.valid_to
    FROM replayed AS w
    JOIN raw.google_ads__asset_perf_daily AS r
        ON r.account_id = w.account_id AND r.source_date = w.source_date AND r.pull_id = w.data_pull_id
),
versioned AS (
    SELECT
        w.account_id AS account_id,
        w.campaign_id AS campaign_id,
        w.ad_group_id AS ad_group_id,
        w.asset_id AS asset_id,
        w.asset_type AS asset_type,
        w.asset_name AS asset_name,
        w.field_type AS field_type,
        w.source_date AS source_date,
        w.source_tz AS source_tz,
        w.performance_label AS performance_label,
        w.enabled AS enabled,
        w.impressions AS impressions,
        w.clicks AS clicks,
        w.spend AS spend,
        w.currency AS currency,
        w.conversions AS conversions,
        w.conversions_value AS conversions_value,
        TRUE AS vendor_computed,
        l.project_id AS project_id,
        w.pulled_at AS pulled_at,
        w.pull_id AS pull_id,
        w.valid_from AS valid_from,
        w.valid_to AS valid_to
    FROM winning AS w
    LEFT JOIN link.campaign_app AS l ON l.platform = 'google_ads' AND l.campaign_id = w.campaign_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.account_id, v.ad_group_id, v.asset_id, v.field_type, v.source_date
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.account_id, v.ad_group_id, v.asset_id, v.field_type, v.source_date
        ) AS key_left_core_at
    FROM versioned AS v
),
retracted AS (
    -- a key no longer in core: absent since the end of its last version in core, never before the row's own
    -- pull; identical rows of several pulls share the earliest such instant (mia.lake.replacement.resolve)
    SELECT
        k.*,
        CASE WHEN NOT k.key_current THEN min(
            greatest(coalesce(k.key_left_core_at, k.pulled_at), k.pulled_at)
        ) OVER (
            PARTITION BY
            k.account_id, k.campaign_id, k.ad_group_id, k.asset_id, k.asset_type, k.asset_name,
            k.field_type, k.source_date, k.source_tz, k.performance_label, k.enabled, k.impressions,
            k.clicks, k.spend, k.currency, k.conversions, k.conversions_value, k.vendor_computed,
            k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.account_id AS account_id,
    r.campaign_id AS campaign_id,
    r.ad_group_id AS ad_group_id,
    r.asset_id AS asset_id,
    r.asset_type AS asset_type,
    r.asset_name AS asset_name,
    r.field_type AS field_type,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.performance_label AS performance_label,
    r.enabled AS enabled,
    r.impressions AS impressions,
    r.clicks AS clicks,
    r.spend AS spend,
    r.currency AS currency,
    r.conversions AS conversions,
    r.conversions_value AS conversions_value,
    r.vendor_computed AS vendor_computed,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
