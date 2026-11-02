-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store app build or release and version as MIA observed it
-- keys: source, account_id, store_app_ref, track, build, valid_from
-- App build and release history (P7.05, SCD2): App Store Connect builds with their app store version and
-- release state (app_store_connect/builds) and Google Play track releases with their version codes
-- (google_play/releases); repo_commit is the commit the build was made from when the source names it (App
-- Store: the Xcode Cloud run's source commit, never matched by version or date, V-07). The App Store Connect
-- stream is pulled since P7.11; the Play stream is declared but not pulled yet (owner decision KR4, TODO
-- P7.12), so its rows are missing until then.
-- Every published pull is a full snapshot of the account. A build (App Store) or track release of a version code (Play) has a version per run of snapshots with
-- the same content: valid_from is the pulled_at of the first snapshot that showed it, valid_to the pulled_at
-- of the first snapshot that showed something else or nothing, 'infinity' while current. An unchanged
-- snapshot reads its rows from data_pull_id (V-08). Nothing is computed (U-01).
-- project_id comes from the store_app binding (link.store_app, U-09).
WITH pulls AS (
    SELECT source, stream, account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE
        (source = 'app_store_connect' AND stream = 'builds')
        OR (source = 'google_play' AND stream = 'releases')
),
entries AS (
    SELECT
        source, 'builds' AS stream, account_id, pull_id, app_id AS store_app_ref, platform,
        CAST(NULL AS VARCHAR) AS track, version_string AS version, build_number AS build, uploaded_at,
        processing_state, release_state, released_at, CAST(NULL AS DECIMAL(38, 9)) AS user_fraction,
        repo_commit
    FROM raw.app_store_connect__builds
    UNION ALL BY NAME
    SELECT
        source, 'releases' AS stream, account_id, pull_id, package_name AS store_app_ref,
        'android' AS platform, track, version_name AS version, version_code AS build,
        CAST(NULL AS TIMESTAMPTZ) AS uploaded_at, CAST(NULL AS VARCHAR) AS processing_state,
        release_status AS release_state, CAST(NULL AS TIMESTAMPTZ) AS released_at,
        CAST(user_fraction AS DECIMAL(38, 9)) AS user_fraction, repo_commit
    FROM raw.google_play__releases
),
keyed AS (
    SELECT
        *,
        md5(to_json(struct_pack(
            store_app_ref, platform, track, build
        ))::VARCHAR) AS unit_key,
        md5(to_json(struct_pack(
            version, uploaded_at, processing_state, release_state, released_at, user_fraction, repo_commit
        ))::VARCHAR) AS content
    FROM entries
),
units AS (
    SELECT DISTINCT source, stream, account_id, unit_key FROM keyed
),
observed AS (
    -- every snapshot of the account, with the entry's content in it ('' when the snapshot lacks it)
    SELECT
        p.source, p.stream, p.account_id, u.unit_key, p.pull_id, p.data_pull_id, p.pulled_at,
        coalesce((
            SELECT min(k.content)
            FROM keyed AS k
            WHERE k.source = p.source AND k.stream = p.stream AND k.account_id = p.account_id
                AND k.pull_id = p.data_pull_id AND k.unit_key = u.unit_key
        ), '') AS content
    FROM pulls AS p
    JOIN units AS u ON u.source = p.source AND u.stream = p.stream AND u.account_id = p.account_id
),
islands AS (
    SELECT
        *,
        sum(is_start) OVER (
            PARTITION BY source, stream, account_id, unit_key ORDER BY pulled_at, pull_id
            ROWS UNBOUNDED PRECEDING
        ) AS island
    FROM (
        SELECT
            *,
            CASE WHEN content IS DISTINCT FROM lag(content) OVER (
                PARTITION BY source, stream, account_id, unit_key ORDER BY pulled_at, pull_id
            ) THEN 1 ELSE 0 END AS is_start
        FROM observed
    )
),
versions AS (
    SELECT
        source, stream, account_id, unit_key, island, content,
        arg_min(data_pull_id, pulled_at) AS data_pull_id,
        arg_min(pull_id, pulled_at) AS first_pull_id,
        min(pulled_at) AS valid_from
    FROM islands
    GROUP BY source, stream, account_id, unit_key, island, content
),
bounded AS (
    SELECT
        *,
        coalesce(
            lead(valid_from) OVER (PARTITION BY source, stream, account_id, unit_key ORDER BY island),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM versions
),
version_rows AS (
    SELECT
        b.valid_from, b.valid_to, b.first_pull_id, k.*,
        row_number() OVER (
            PARTITION BY b.source, b.stream, b.account_id, b.unit_key, b.island ORDER BY k.content
        ) AS duplicate
    FROM bounded AS b
    JOIN keyed AS k
        ON k.source = b.source AND k.stream = b.stream AND k.account_id = b.account_id
        AND k.pull_id = b.data_pull_id AND k.unit_key = b.unit_key AND k.content = b.content
    WHERE b.content <> ''
)
SELECT
    c.source AS source,
    c.account_id AS account_id,
    c.store_app_ref AS store_app_ref,
    c.platform AS platform,
    c.track AS track,
    c.version AS version,
    c.build AS build,
    c.uploaded_at AS uploaded_at,
    c.processing_state AS processing_state,
    c.release_state AS release_state,
    c.released_at AS released_at,
    c.user_fraction AS user_fraction,
    c.repo_commit AS repo_commit,
    c.valid_from AS valid_from,
    c.valid_to AS valid_to,
    p.project_id AS project_id,
    c.valid_from AS pulled_at,
    c.first_pull_id AS pull_id
FROM version_rows AS c
LEFT JOIN link.store_app AS p ON p.source = c.source AND p.store_app_ref = c.store_app_ref
WHERE c.duplicate = 1
