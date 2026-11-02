-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per RevenueCat offering, package and product and version as MIA observed it
-- keys: provider, account_id, offering_id, package_id, product_id, valid_from
-- RevenueCat offering history (P7.05, SCD2): offerings with their packages, products, metadata and targeting
-- (revenuecat/offerings). The stream is declared but not pulled yet (owner decision KR4; the pull and its
-- project configuration read permission are TODO P7.13), so the table is empty until then.
-- Every published pull is a full snapshot of the account. A offering package product has a version per run of snapshots with
-- the same content: valid_from is the pulled_at of the first snapshot that showed it, valid_to the pulled_at
-- of the first snapshot that showed something else or nothing, 'infinity' while current. An unchanged
-- snapshot reads its rows from data_pull_id (V-08). Nothing is computed (U-01).
-- project_id comes from the rc_project binding (U-09).
WITH pulls AS (
    SELECT source, stream, account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE
        source = 'revenuecat' AND stream = 'offerings'
),
entries AS (
    SELECT
        source, 'offerings' AS stream, account_id, pull_id, offering_id, offering_lookup_key,
        offering_display_name, is_current, package_id, package_lookup_key, package_position, product_id,
        metadata_json, targeting_json
    FROM raw.revenuecat__offerings
),
keyed AS (
    SELECT
        *,
        md5(to_json(struct_pack(
            offering_id, package_id, product_id
        ))::VARCHAR) AS unit_key,
        md5(to_json(struct_pack(
            offering_lookup_key, offering_display_name, is_current, package_lookup_key, package_position,
            metadata_json, targeting_json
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
    'revenuecat' AS provider,
    c.account_id AS account_id,
    c.offering_id AS offering_id,
    c.offering_lookup_key AS offering_lookup_key,
    c.offering_display_name AS offering_display_name,
    c.is_current AS is_current,
    c.package_id AS package_id,
    c.package_lookup_key AS package_lookup_key,
    c.package_position AS package_position,
    c.product_id AS product_id,
    c.metadata_json AS metadata_json,
    c.targeting_json AS targeting_json,
    c.valid_from AS valid_from,
    c.valid_to AS valid_to,
    p.project_id AS project_id,
    c.valid_from AS pulled_at,
    c.first_pull_id AS pull_id
FROM version_rows AS c
LEFT JOIN (
    SELECT
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE source = 'revenuecat' AND selector_type = 'rc_project'
    GROUP BY selector_value
) AS p ON p.account_id = c.account_id
WHERE c.duplicate = 1
