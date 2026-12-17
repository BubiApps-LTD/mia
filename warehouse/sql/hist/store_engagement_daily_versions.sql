-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per line of the newest Analytics Reports instance of a store app day, in every complete pull that held it
-- keys: source, account_id, store_app_ref, source_date, line_number, pull_id
-- partition: source_date
-- Every pull version of core.store_engagement_daily (P7.15, V-02): the rows of every complete pull, the
-- replacement rule not applied. The model is core.store_engagement_daily with each winner selection replayed
-- in pulled_at order under the core precedence: valid_from is the pulled_at at which a version became the one
-- core shows, valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both
-- NULL for a version that never won). The open versions are core.store_engagement_daily; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
WITH reported AS (
    SELECT * FROM raw.app_store_connect__analytics_engagement_daily
),
pulls AS (
    -- every published instance pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, source_revision
    FROM raw.published_pulls
    WHERE source = 'app_store_connect' AND stream = 'analytics_engagement_daily'
),
covered AS (
    -- the app days an instance replaces: every app and Date it has lines for
    SELECT DISTINCT
        p.account_id, p.pull_id, p.data_pull_id, p.pulled_at, p.source_revision, r.app_id, r.source_date
    FROM pulls AS p
    JOIN reported AS r ON r.account_id = p.account_id AND r.pull_id = p.data_pull_id
),
replayed_ranked AS (
    SELECT
        *,
        struct_pack(
            has_revision := source_revision IS NOT NULL,
            revision := coalesce(source_revision, ''),
            pulled_at := pulled_at,
            pull_id := pull_id
        ) AS precedence
    FROM covered
),
replayed_wins AS (
    -- in pulled_at order: a pull wins when it outranks every earlier pull of its unit (the core precedence)
    SELECT
        account_id, app_id, source_date, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (
                PARTITION BY account_id, app_id, source_date ORDER BY pulled_at, pull_id
            ),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT
            *,
            max(precedence) OVER (
                PARTITION BY account_id, app_id, source_date ORDER BY pulled_at, pull_id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ) AS earlier_best
        FROM replayed_ranked
    )
    WHERE earlier_best IS NULL OR precedence > earlier_best
),
replayed AS (
    -- every pull of a unit; valid_from/valid_to NULL for one that never won
    SELECT a.* EXCLUDE (precedence), w.valid_from, w.valid_to
    FROM replayed_ranked AS a
    LEFT JOIN replayed_wins AS w
        ON w.account_id = a.account_id
        AND w.app_id = a.app_id
        AND w.source_date = a.source_date
        AND w.pull_id = a.pull_id
),
parsed AS (
    SELECT
        r.account_id,
        r.app_id,
        r.source_date,
        r.source_tz,
        r.line_number,
        r.processing_date,
        r.privacy_note,
        nullif(json_extract_string(r.fields_json, '$."Territory"'), '') AS territory,
        nullif(json_extract_string(r.fields_json, '$."Event"'), '') AS event,
        nullif(json_extract_string(r.fields_json, '$."Page Type"'), '') AS page_type,
        nullif(json_extract_string(r.fields_json, '$."Source Type"'), '') AS source_type,
        nullif(json_extract_string(r.fields_json, '$."Engagement Type"'), '') AS engagement_type,
        nullif(json_extract_string(r.fields_json, '$."Device"'), '') AS device,
        nullif(json_extract_string(r.fields_json, '$."Platform Version"'), '') AS platform_version,
        CAST(json_extract_string(r.fields_json, '$."Counts"') AS BIGINT) AS counts,
        CAST(nullif(json_extract_string(r.fields_json, '$."Unique Counts"'), '') AS BIGINT) AS unique_counts,
        w.pulled_at,
        w.pull_id,
        w.valid_from,
        w.valid_to
    FROM replayed AS w
    JOIN reported AS r
        ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id AND r.app_id = w.app_id
        AND r.source_date = w.source_date
),
app_projects AS (
    SELECT
        source,
        selector_value AS app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'store_app'
    GROUP BY source, selector_value
),
countries AS (
    -- every code of link.country_codes, two- and three-letter, with its alpha-2 (no code is in both columns):
    -- one equality lookup. An IN over both columns makes DuckDB 2.0.0 fail the whole build with an internal
    -- error ("dict-surviving cache") on a real report lake
    SELECT alpha2 AS code, alpha2 FROM link.country_codes
    UNION ALL
    SELECT alpha3 AS code, alpha2 FROM link.country_codes
),
versioned AS (
    SELECT
        'app_store_connect' AS source,
        l.account_id AS account_id,
        l.app_id AS store_app_ref,
        l.source_date AS source_date,
        l.source_tz AS source_tz,
        cc.alpha2 AS country,
        l.territory AS territory,
        l.event AS event,
        l.page_type AS page_type,
        l.source_type AS source_type,
        l.engagement_type AS engagement_type,
        l.device AS device,
        l.platform_version AS platform_version,
        l.counts AS counts,
        l.unique_counts AS unique_counts,
        l.line_number AS line_number,
        l.processing_date AS processing_date,
        l.privacy_note AS privacy_note,
        p.project_id AS project_id,
        l.pulled_at AS pulled_at,
        l.pull_id AS pull_id,
        l.valid_from AS valid_from,
        l.valid_to AS valid_to
    FROM parsed AS l
    LEFT JOIN app_projects AS p ON p.source = 'app_store_connect' AND p.app_ref = l.app_id
    -- P15.23: country is Apple's Territory as ISO 3166-1 alpha-2 by exact lookup (V-07): a listed two-letter
    -- code stays, a three-letter one (XKS for Kosovo included) maps to its alpha-2; an unlisted code gives NULL
    LEFT JOIN countries AS cc ON cc.code = l.territory
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.source, v.account_id, v.store_app_ref, v.source_date, v.line_number
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.source, v.account_id, v.store_app_ref, v.source_date, v.line_number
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
            k.source, k.account_id, k.store_app_ref, k.source_date, k.source_tz, k.country, k.territory, k.event,
            k.page_type, k.source_type, k.engagement_type, k.device, k.platform_version, k.counts,
            k.unique_counts, k.line_number, k.processing_date, k.privacy_note, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.source AS source,
    r.account_id AS account_id,
    r.store_app_ref AS store_app_ref,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.country AS country,
    r.territory AS territory,
    r.event AS event,
    r.page_type AS page_type,
    r.source_type AS source_type,
    r.engagement_type AS engagement_type,
    r.device AS device,
    r.platform_version AS platform_version,
    r.counts AS counts,
    r.unique_counts AS unique_counts,
    r.line_number AS line_number,
    r.processing_date AS processing_date,
    r.privacy_note AS privacy_note,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
