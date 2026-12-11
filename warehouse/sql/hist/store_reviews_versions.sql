-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store review (its newest observation), in every complete pull that held it
-- keys: source, account_id, review_id, pull_id
-- Every pull version of core.store_reviews (P7.15, V-02): the rows of every complete pull, the replacement
-- rule not applied. The model is core.store_reviews with each winner selection replayed in pulled_at order
-- under the core precedence: valid_from is the pulled_at at which a version became the one core shows,
-- valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a
-- version that never won). The open versions are core.store_reviews; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Rating-only Google Play lines carry the MIA line key and review_kind of core (P14.27). Nothing is
-- computed (U-01).
WITH pulls AS (
    -- every published reviews pull; an unchanged pull ranks with its own time, its rows are data_pull_id's
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'app_store_connect' AND stream = 'customer_reviews'
),
observed AS (
    SELECT
        p.pulled_at AS valid_from,
        coalesce(
            lead(p.pulled_at) OVER (PARTITION BY r.account_id, r.review_id ORDER BY p.pulled_at, p.pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to,
        r.account_id, r.review_id, r.app_id, r.rating, r.title, r.body, r.reviewer_nickname, r.territory,
        r.created_at, r.source_date AS reported_day, r.source_tz AS reported_tz, r.response_body,
        r.response_last_modified_at, r.response_state, p.pulled_at, p.pull_id
    FROM pulls AS p
    JOIN raw.app_store_connect__customer_reviews AS r
        ON r.account_id = p.account_id AND r.pull_id = p.data_pull_id
),
asc_reviews AS (
    SELECT
        'app_store_connect' AS source, account_id, review_id, 'review' AS review_kind, app_id AS store_app_ref,
        rating, title, body, reviewer_nickname, territory, CAST(NULL AS VARCHAR) AS reviewer_language,
        CAST(NULL AS VARCHAR) AS app_version, created_at, CAST(NULL AS TIMESTAMPTZ) AS updated_at,
        -- the day in Apple's reported offset; a file written before P14.27 has none, then the UTC day
        coalesce(reported_day, CAST(timezone('UTC', created_at) AS DATE)) AS source_date,
        CASE WHEN reported_day IS NULL THEN 'UTC' ELSE reported_tz END AS source_tz,
        response_body AS reply_body, response_last_modified_at AS reply_updated_at,
        response_state AS reply_state, pulled_at, pull_id, valid_from, valid_to
    FROM observed
),
play_api_pulls AS (
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'google_play' AND stream = 'reviews'
),
play_api AS (
    SELECT
        r.account_id, r.review_id, 'review' AS review_kind, r.package_name, r.rating,
        CAST(NULL AS VARCHAR) AS title, r.text AS body,
        r.author_name, r.reviewer_language, r.app_version_name AS app_version,
        CAST(NULL AS TIMESTAMPTZ) AS submitted_at, r.last_modified_at AS updated_at,
        r.reply_text, r.reply_last_modified_at, p.pulled_at, p.pull_id,
        -- an API observation stays available from its pull on (keyed_upsert)
        p.pulled_at AS avail_from, CAST('infinity' AS TIMESTAMPTZ) AS avail_to
    FROM play_api_pulls AS p
    JOIN raw.google_play__reviews AS r ON r.account_id = p.account_id AND r.pull_id = p.data_pull_id
),
play_file_pulls AS (
    -- every published review file pull; the object is the part of the revision before "@"
    SELECT
        account_id, pull_id, data_pull_id, pulled_at, source_revision,
        regexp_extract(source_revision, '^(.*)@[0-9]+$', 1) AS object_name
    FROM raw.published_pulls
    WHERE source = 'google_play' AND stream = 'bucket_reviews'
),
play_file_replayed_ranked AS (
    SELECT
        *,
        struct_pack(
            has_revision := source_revision IS NOT NULL,
            revision := coalesce(source_revision, ''),
            pulled_at := pulled_at,
            pull_id := pull_id
        ) AS precedence
    FROM play_file_pulls
),
play_file_replayed_wins AS (
    -- in pulled_at order: a pull wins when it outranks every earlier pull of its unit (the core precedence)
    SELECT
        account_id, object_name, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (
                PARTITION BY account_id, object_name ORDER BY pulled_at, pull_id
            ),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT
            *,
            max(precedence) OVER (
                PARTITION BY account_id, object_name ORDER BY pulled_at, pull_id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ) AS earlier_best
        FROM play_file_replayed_ranked
    )
    WHERE earlier_best IS NULL OR precedence > earlier_best
),
play_file_replayed AS (
    -- every pull of a unit; valid_from/valid_to NULL for one that never won
    SELECT a.* EXCLUDE (precedence), w.valid_from, w.valid_to
    FROM play_file_replayed_ranked AS a
    LEFT JOIN play_file_replayed_wins AS w
        ON w.account_id = a.account_id
        AND w.object_name = a.object_name
        AND w.pull_id = a.pull_id
),
play_file_lines AS (
    SELECT
        b.account_id,
        b.package_name,
        b.fields_json,
        b.object_name,
        b.line_number,
        w.pulled_at,
        w.pull_id,
        -- a file line is available while its object generation is the one core reads
        w.valid_from AS avail_from,
        w.valid_to AS avail_to,
        nullif(
            regexp_extract(json_extract_string(b.fields_json, '$."Review Link"'), '(?i)reviewid=([^&#]+)', 1), ''
        ) AS link_review_id,
        CAST(nullif(json_extract_string(b.fields_json, '$."Review Submit Millis Since Epoch"'), '') AS BIGINT)
            AS submitted_ms,
        CAST(nullif(json_extract_string(b.fields_json, '$."Review Last Update Millis Since Epoch"'), '') AS BIGINT)
            AS updated_ms,
        CAST(nullif(json_extract_string(b.fields_json, '$."Developer Reply Millis Since Epoch"'), '') AS BIGINT)
            AS reply_ms
    FROM play_file_replayed AS w
    JOIN raw.google_play__bucket_reviews AS b
        ON b.account_id = w.account_id AND b.pull_id = w.data_pull_id AND b.object_name = w.object_name
),
play_file_keyed AS (
    -- a rating-only line's MIA key from source-reported fields (as core); NULL without package or submit time
    SELECT
        *,
        'gp-rating:' || package_name || ':' || CAST(submitted_ms AS VARCHAR) || ':'
            || coalesce(nullif(json_extract_string(fields_json, '$."Device"'), ''), '') || ':'
            || coalesce(nullif(json_extract_string(fields_json, '$."Reviewer Language"'), ''), '') AS line_key
    FROM play_file_lines
),
play_file_ided AS (
    SELECT
        *,
        CASE
            WHEN link_review_id IS NOT NULL THEN link_review_id
            WHEN key_rank = 1 THEN line_key
            ELSE line_key || '#' || CAST(key_rank AS VARCHAR)
        END AS review_id,
        CASE WHEN link_review_id IS NULL THEN 'rating_only' ELSE 'review' END AS review_kind
    FROM (
        -- an exact key collision ranks its lines by their reported fields (T-04: a file re-read in another line
        -- order keeps the ids); only lines that are equal in every field fall back to the line order
        SELECT
            *,
            row_number() OVER (
                PARTITION BY account_id, pull_id, object_name, link_review_id IS NULL, line_key
                ORDER BY
                    updated_ms NULLS FIRST,
                    json_extract_string(fields_json, '$."Star Rating"') NULLS FIRST,
                    json_extract_string(fields_json, '$."App Version Code"') NULLS FIRST,
                    json_extract_string(fields_json, '$."App Version Name"') NULLS FIRST,
                    reply_ms NULLS FIRST,
                    json_extract_string(fields_json, '$."Review Title"') NULLS FIRST,
                    json_extract_string(fields_json, '$."Review Text"') NULLS FIRST,
                    json_extract_string(fields_json, '$."Developer Reply Text"') NULLS FIRST,
                    fields_json,
                    line_number
            ) AS key_rank
        FROM play_file_keyed
    )
),
play_file AS (
    SELECT
        account_id, review_id, review_kind, package_name,
        CAST(nullif(json_extract_string(fields_json, '$."Star Rating"'), '') AS BIGINT) AS rating,
        nullif(json_extract_string(fields_json, '$."Review Title"'), '') AS title,
        nullif(json_extract_string(fields_json, '$."Review Text"'), '') AS body,
        CAST(NULL AS VARCHAR) AS author_name,
        nullif(json_extract_string(fields_json, '$."Reviewer Language"'), '') AS reviewer_language,
        nullif(json_extract_string(fields_json, '$."App Version Name"'), '') AS app_version,
        to_timestamp(submitted_ms / 1000) AS submitted_at,
        to_timestamp(updated_ms / 1000) AS updated_at,
        nullif(json_extract_string(fields_json, '$."Developer Reply Text"'), '') AS reply_text,
        to_timestamp(reply_ms / 1000) AS reply_last_modified_at,
        pulled_at, pull_id, avail_from, avail_to
    FROM play_file_ided
    WHERE review_id IS NOT NULL
),
play_observed AS (
    SELECT * FROM play_api
    UNION ALL BY NAME
    SELECT * FROM play_file
),
play_ranked AS (
    SELECT
        *,
        md5(concat_ws('|', pull_id, review_id, coalesce(CAST(updated_at AS VARCHAR), ''))) AS observation_id,
        struct_pack(
            has_revision := updated_at IS NOT NULL,
            revision := coalesce(updated_at, CAST('-infinity' AS TIMESTAMPTZ)),
            pulled_at := pulled_at,
            pull_id := pull_id
        ) AS precedence
    FROM play_observed
),
play_bounds AS (
    -- the instants at which the observations available for a review change
    SELECT account_id, review_id, avail_from AS bound_at FROM play_ranked WHERE avail_from IS NOT NULL
    UNION
    SELECT account_id, review_id, avail_to AS bound_at
    FROM play_ranked
    WHERE avail_to IS NOT NULL AND avail_to < CAST('infinity' AS TIMESTAMPTZ)
),
play_segments AS (
    SELECT
        account_id, review_id, bound_at AS seg_from,
        coalesce(
            lead(bound_at) OVER (PARTITION BY account_id, review_id ORDER BY bound_at),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS seg_to
    FROM play_bounds
),
play_segment_winners AS (
    -- per segment the available observation of the newest review update, then the newest pull (as core)
    SELECT s.account_id, s.review_id, s.seg_from, s.seg_to, arg_max(o.observation_id, o.precedence) AS winner
    FROM play_segments AS s
    JOIN play_ranked AS o
        ON o.account_id = s.account_id AND o.review_id = s.review_id AND o.avail_from <= s.seg_from
        AND o.avail_to > s.seg_from
    GROUP BY s.account_id, s.review_id, s.seg_from, s.seg_to
),
play_islands AS (
    -- consecutive segments with the same winner form one version interval
    SELECT
        *,
        sum(CASE WHEN prev_winner IS NOT DISTINCT FROM winner AND prev_to = seg_from THEN 0 ELSE 1 END) OVER (
            PARTITION BY account_id, review_id ORDER BY seg_from
        ) AS island
    FROM (
        SELECT
            *,
            lag(winner) OVER (PARTITION BY account_id, review_id ORDER BY seg_from) AS prev_winner,
            lag(seg_to) OVER (PARTITION BY account_id, review_id ORDER BY seg_from) AS prev_to
        FROM play_segment_winners
    )
),
play_intervals AS (
    SELECT winner AS observation_id, min(seg_from) AS valid_from, max(seg_to) AS valid_to
    FROM play_islands
    GROUP BY account_id, review_id, winner, island
),
play_reviews AS (
    -- reviewer_nickname and created_at come from whichever observation core reads reports them (today's)
    SELECT
        'google_play' AS source, o.account_id, o.review_id, o.review_kind, o.package_name AS store_app_ref,
        o.rating, o.title, o.body,
        max(o.author_name) FILTER (WHERE o.avail_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (
            PARTITION BY o.account_id, o.review_id
        ) AS reviewer_nickname,
        CAST(NULL AS VARCHAR) AS territory, o.reviewer_language, o.app_version,
        min(o.submitted_at) FILTER (WHERE o.avail_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (
            PARTITION BY o.account_id, o.review_id
        ) AS created_at,
        o.updated_at,
        -- the UTC day of this version's last update (as core)
        CAST(timezone('UTC', coalesce(o.updated_at, o.submitted_at)) AS DATE) AS source_date, 'UTC' AS source_tz,
        o.reply_text AS reply_body, o.reply_last_modified_at AS reply_updated_at,
        CAST(NULL AS VARCHAR) AS reply_state, o.pulled_at, o.pull_id, i.valid_from, i.valid_to
    FROM play_ranked AS o
    LEFT JOIN play_intervals AS i ON i.observation_id = o.observation_id
),
reviews AS (
    SELECT * FROM asc_reviews
    UNION ALL BY NAME
    SELECT * FROM play_reviews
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
versioned AS (
    SELECT
        o.source AS source,
        o.account_id AS account_id,
        o.review_id AS review_id,
        o.review_kind AS review_kind,
        o.store_app_ref AS store_app_ref,
        o.rating AS rating,
        o.title AS title,
        o.body AS body,
        o.reviewer_nickname AS reviewer_nickname,
        o.territory AS territory,
        cc.alpha2 AS country,
        o.reviewer_language AS reviewer_language,
        o.app_version AS app_version,
        o.created_at AS created_at,
        o.updated_at AS updated_at,
        o.source_date AS source_date,
        o.source_tz AS source_tz,
        o.reply_body AS reply_body,
        o.reply_updated_at AS reply_updated_at,
        o.reply_state AS reply_state,
        p.project_id AS project_id,
        o.pulled_at AS pulled_at,
        o.pull_id AS pull_id,
        o.valid_from AS valid_from,
        o.valid_to AS valid_to
    FROM reviews AS o
    LEFT JOIN app_projects AS p ON p.source = o.source AND p.app_ref = o.store_app_ref
    -- P15.23: the App Store territory as ISO 3166-1 alpha-2 by exact lookup (as core); NULL for Google Play
    LEFT JOIN link.country_codes AS cc ON o.source = 'app_store_connect' AND cc.alpha3 = o.territory
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.source, v.account_id, v.review_id
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.source, v.account_id, v.review_id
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
            k.source, k.account_id, k.review_id, k.review_kind, k.store_app_ref, k.rating, k.title, k.body,
            k.reviewer_nickname, k.territory, k.country, k.reviewer_language, k.app_version, k.created_at,
            k.updated_at, k.source_date, k.source_tz, k.reply_body, k.reply_updated_at, k.reply_state, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.source AS source,
    r.account_id AS account_id,
    r.review_id AS review_id,
    r.review_kind AS review_kind,
    r.store_app_ref AS store_app_ref,
    r.rating AS rating,
    r.title AS title,
    r.body AS body,
    r.reviewer_nickname AS reviewer_nickname,
    r.territory AS territory,
    r.country AS country,
    r.reviewer_language AS reviewer_language,
    r.app_version AS app_version,
    r.created_at AS created_at,
    r.updated_at AS updated_at,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.reply_body AS reply_body,
    r.reply_updated_at AS reply_updated_at,
    r.reply_state AS reply_state,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
