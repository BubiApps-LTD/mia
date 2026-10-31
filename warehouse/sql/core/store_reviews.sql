-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store review (its newest observation)
-- keys: source, account_id, review_id
-- Store reviews as the store reports them. C-04 App Store Connect customer reviews: the stream is
-- keyed_upsert on the review id; a later pull that reads a review again (the monthly full re-read) brings
-- its newer reply, and the newest pull wins. C-05 Google Play: the Reviews API (the last 7 days, keyed_upsert
-- on the review id) and the report bucket's monthly review files (per object the newest generation; a line
-- names its review through the review id in Review Link, rating-only lines have none and stay in raw). Per
-- Play review the observation with the newest review update wins, then the newest pull; the submit time and
-- the author's name come from whichever observation reports them. Title, body and reply are untrusted free
-- text (S-08); the reviewer's name is hashed for agents by default. project_id comes from the store_app
-- binding (U-09).
WITH pulls AS (
    -- every published reviews pull; an unchanged pull ranks with its own time, its rows are data_pull_id's
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'app_store_connect' AND stream = 'customer_reviews'
),
observed AS (
    SELECT
        r.account_id, r.review_id, r.app_id, r.rating, r.title, r.body, r.reviewer_nickname, r.territory,
        r.created_at, r.response_body, r.response_last_modified_at, r.response_state,
        p.pulled_at, p.pull_id
    FROM pulls AS p
    JOIN raw.app_store_connect__customer_reviews AS r
        ON r.account_id = p.account_id AND r.pull_id = p.data_pull_id
    QUALIFY row_number() OVER (
        PARTITION BY r.account_id, r.review_id ORDER BY p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
asc_reviews AS (
    SELECT
        'app_store_connect' AS source, account_id, review_id, app_id AS store_app_ref, rating, title, body,
        reviewer_nickname, territory, CAST(NULL AS VARCHAR) AS reviewer_language,
        CAST(NULL AS VARCHAR) AS app_version, created_at, CAST(NULL AS TIMESTAMPTZ) AS updated_at,
        response_body AS reply_body, response_last_modified_at AS reply_updated_at,
        response_state AS reply_state, pulled_at, pull_id
    FROM observed
),
play_api_pulls AS (
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'google_play' AND stream = 'reviews'
),
play_api AS (
    SELECT
        r.account_id, r.review_id, r.package_name, r.rating, CAST(NULL AS VARCHAR) AS title, r.text AS body,
        r.author_name, r.reviewer_language, r.app_version_name AS app_version,
        CAST(NULL AS TIMESTAMPTZ) AS submitted_at, r.last_modified_at AS updated_at,
        r.reply_text, r.reply_last_modified_at, p.pulled_at, p.pull_id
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
play_file_winners AS (
    -- per object the newest generation, then the newest pull
    SELECT *
    FROM play_file_pulls
    QUALIFY row_number() OVER (
        PARTITION BY account_id, object_name ORDER BY source_revision DESC, pulled_at DESC, pull_id DESC
    ) = 1
),
play_file_lines AS (
    SELECT
        b.account_id,
        b.package_name,
        b.fields_json,
        w.pulled_at,
        w.pull_id,
        nullif(
            regexp_extract(json_extract_string(b.fields_json, '$."Review Link"'), '(?i)reviewid=([^&#]+)', 1), ''
        ) AS review_id,
        CAST(nullif(json_extract_string(b.fields_json, '$."Review Submit Millis Since Epoch"'), '') AS BIGINT)
            AS submitted_ms,
        CAST(nullif(json_extract_string(b.fields_json, '$."Review Last Update Millis Since Epoch"'), '') AS BIGINT)
            AS updated_ms,
        CAST(nullif(json_extract_string(b.fields_json, '$."Developer Reply Millis Since Epoch"'), '') AS BIGINT)
            AS reply_ms
    FROM play_file_winners AS w
    JOIN raw.google_play__bucket_reviews AS b
        ON b.account_id = w.account_id AND b.pull_id = w.data_pull_id AND b.object_name = w.object_name
),
play_file AS (
    SELECT
        account_id, review_id, package_name,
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
        pulled_at, pull_id
    FROM play_file_lines
    WHERE review_id IS NOT NULL
),
play_observed AS (
    SELECT * FROM play_api
    UNION ALL BY NAME
    SELECT * FROM play_file
),
play_reviews AS (
    SELECT
        'google_play' AS source, account_id, review_id, package_name AS store_app_ref, rating, title, body,
        max(author_name) OVER (PARTITION BY account_id, review_id) AS reviewer_nickname,
        CAST(NULL AS VARCHAR) AS territory, reviewer_language, app_version,
        min(submitted_at) OVER (PARTITION BY account_id, review_id) AS created_at, updated_at,
        reply_text AS reply_body, reply_last_modified_at AS reply_updated_at,
        CAST(NULL AS VARCHAR) AS reply_state, pulled_at, pull_id
    FROM play_observed
    QUALIFY row_number() OVER (
        PARTITION BY account_id, review_id ORDER BY updated_at DESC NULLS LAST, pulled_at DESC, pull_id DESC
    ) = 1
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
)
SELECT
    o.source AS source,
    o.account_id AS account_id,
    o.review_id AS review_id,
    o.store_app_ref AS store_app_ref,
    o.rating AS rating,
    o.title AS title,
    o.body AS body,
    o.reviewer_nickname AS reviewer_nickname,
    o.territory AS territory,
    o.reviewer_language AS reviewer_language,
    o.app_version AS app_version,
    o.created_at AS created_at,
    o.updated_at AS updated_at,
    o.reply_body AS reply_body,
    o.reply_updated_at AS reply_updated_at,
    o.reply_state AS reply_state,
    p.project_id AS project_id,
    o.pulled_at AS pulled_at,
    o.pull_id AS pull_id
FROM reviews AS o
LEFT JOIN app_projects AS p ON p.source = o.source AND p.app_ref = o.store_app_ref
