-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per Apple Ads ad group, keyword, search term, source day and country, from the winning pull of its account day, in every complete pull that held it
-- keys: account_id, adgroup_id, keyword_id, search_term_text, source_date, country_reported, pull_id
-- partition: source_date
-- Every pull version of core.asa_search_terms_daily (P7.15, V-02): the rows of every complete pull, the
-- replacement rule not applied. The model is core.asa_search_terms_daily with each winner selection replayed
-- in pulled_at order under the core precedence: valid_from is the pulled_at at which a version became the one
-- core shows, valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both
-- NULL for a version that never won). The open versions are core.asa_search_terms_daily; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
WITH pulls AS (
    -- every published pull of the stream; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'apple_ads' AND stream = 'search_terms_daily'
),
covered AS (
    SELECT
        source, account_id, pull_id,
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
        c.account_id, c.source_date, p.data_pull_id, p.pulled_at, p.pull_id
    FROM covered AS c
    JOIN pulls AS p ON p.source = c.source AND p.account_id = c.account_id AND p.pull_id = c.pull_id
),
versioned AS (
    SELECT
        r.account_id AS account_id,
        r.campaign_id AS campaign_id,
        r.adgroup_id AS adgroup_id,
        r.keyword_id AS keyword_id,
        r.keyword AS keyword,
        r.match_type AS match_type,
        r.search_term_text AS search_term_text,
        r.search_term_source AS search_term_source,
        r.source_date AS source_date,
        r.source_tz AS source_tz,
        r.country AS country,
        r.country_reported AS country_reported,
        r.spend AS spend,
        r.currency AS currency,
        r.impressions AS impressions,
        r.taps AS taps,
        r.installs_reported AS installs_reported,
        r.tap_installs AS tap_installs,
        r.view_installs AS view_installs,
        l.project_id AS project_id,
        w.pulled_at AS pulled_at,
        w.pull_id AS pull_id,
        w.valid_from AS valid_from,
        w.valid_to AS valid_to
    FROM replayed AS w
    JOIN raw.apple_ads__search_terms_daily AS r
        ON r.account_id = w.account_id AND r.source_date = w.source_date AND r.pull_id = w.data_pull_id
    LEFT JOIN link.campaign_app AS l ON l.platform = r.source AND l.campaign_id = r.campaign_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.account_id, v.adgroup_id, v.keyword_id, v.search_term_text, v.source_date, v.country_reported
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.account_id, v.adgroup_id, v.keyword_id, v.search_term_text, v.source_date, v.country_reported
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
            k.account_id, k.campaign_id, k.adgroup_id, k.keyword_id, k.keyword, k.match_type,
            k.search_term_text, k.search_term_source, k.source_date, k.source_tz, k.country,
            k.country_reported, k.spend, k.currency, k.impressions, k.taps, k.installs_reported,
            k.tap_installs, k.view_installs, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.account_id AS account_id,
    r.campaign_id AS campaign_id,
    r.adgroup_id AS adgroup_id,
    r.keyword_id AS keyword_id,
    r.keyword AS keyword,
    r.match_type AS match_type,
    r.search_term_text AS search_term_text,
    r.search_term_source AS search_term_source,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.country AS country,
    r.country_reported AS country_reported,
    r.spend AS spend,
    r.currency AS currency,
    r.impressions AS impressions,
    r.taps AS taps,
    r.installs_reported AS installs_reported,
    r.tap_installs AS tap_installs,
    r.view_installs AS view_installs,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
