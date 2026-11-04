-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per App Store product page experiment treatment and version as MIA observed it
-- keys: source, account_id, store_app_ref, experiment_id, treatment_id, valid_from
-- Product Page Optimization experiment history (P4.23, SP-16, SCD2): the experiments of the team's apps
-- with their state, traffic proportion, start and end time, one row per treatment with its name and
-- promotion time (app_store_connect/product_page_experiments); an experiment without treatments has one
-- row with treatment_id NULL. Apple serves no experiment results, so the table says which test ran when,
-- never how it did. Every published pull is a full snapshot of the account. A treatment has a version per
-- run of snapshots with the same content: valid_from is the pulled_at of the first snapshot that showed it,
-- valid_to the pulled_at of the first snapshot that showed something else or nothing, 'infinity' while
-- current. An unchanged snapshot reads its rows from data_pull_id (V-08). Nothing is computed (U-01).
-- project_id comes from the store_app binding (link.store_app, U-09).
WITH pulls AS (
    SELECT source, stream, account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'app_store_connect' AND stream = 'product_page_experiments'
),
entries AS (
    SELECT
        source, 'product_page_experiments' AS stream, account_id, pull_id, app_id AS store_app_ref,
        experiment_id, experiment_name, platform, state, traffic_proportion, started_at, ended_at,
        treatment_id, treatment_name, promoted_at
    FROM raw.app_store_connect__product_page_experiments
),
keyed AS (
    SELECT
        *,
        md5(to_json(struct_pack(
            store_app_ref, experiment_id, treatment_id
        ))::VARCHAR) AS unit_key,
        md5(to_json(struct_pack(
            experiment_name, platform, state, traffic_proportion, started_at, ended_at, treatment_name,
            promoted_at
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
    c.experiment_id AS experiment_id,
    c.experiment_name AS experiment_name,
    c.platform AS platform,
    c.state AS state,
    c.traffic_proportion AS traffic_proportion,
    c.started_at AS started_at,
    c.ended_at AS ended_at,
    c.treatment_id AS treatment_id,
    c.treatment_name AS treatment_name,
    c.promoted_at AS promoted_at,
    c.valid_from AS valid_from,
    c.valid_to AS valid_to,
    p.project_id AS project_id,
    c.valid_from AS pulled_at,
    c.first_pull_id AS pull_id
FROM version_rows AS c
LEFT JOIN link.store_app AS p ON p.source = c.source AND p.store_app_ref = c.store_app_ref
WHERE c.duplicate = 1
