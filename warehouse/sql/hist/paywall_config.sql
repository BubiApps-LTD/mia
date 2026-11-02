-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per paywall provider placement, paywall and variant and version as MIA observed it
-- keys: provider, account_id, app_id, placement_id, paywall_id, variant_id, valid_from
-- Paywall configuration history (P7.05, SCD2): Superwall and Adapty placements with the paywall, experiment
-- variant and products they show (superwall/paywall_configs, adapty/paywall_configs; pulled daily since
-- P7.14, owner decision KR4: Superwall campaigns and paywalls through the REST API V2, Adapty paywalls
-- through the server-side API, which has no placement or A/B test endpoint).
-- Every published pull is a full snapshot of the account. A placement, paywall and variant has a version per run of snapshots with
-- the same content: valid_from is the pulled_at of the first snapshot that showed it, valid_to the pulled_at
-- of the first snapshot that showed something else or nothing, 'infinity' while current. An unchanged
-- snapshot reads its rows from data_pull_id (V-08). Nothing is computed (U-01).
-- project_id comes from the superwall_app or adapty_app binding (U-09).
WITH pulls AS (
    SELECT source, stream, account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE
        (source = 'superwall' OR source = 'adapty') AND stream = 'paywall_configs'
),
entries AS (
    SELECT
        source, 'paywall_configs' AS stream, account_id, pull_id, app_id, placement_id, paywall_id,
        paywall_name, paywall_revision, experiment_id, variant_id, product_ids_json, config_json
    FROM raw.superwall__paywall_configs
    UNION ALL BY NAME
    SELECT
        source, 'paywall_configs' AS stream, account_id, pull_id, app_id, placement_id, paywall_id,
        paywall_name, paywall_revision, experiment_id, variant_id, product_ids_json, config_json
    FROM raw.adapty__paywall_configs
),
keyed AS (
    SELECT
        *,
        md5(to_json(struct_pack(
            app_id, placement_id, paywall_id, variant_id
        ))::VARCHAR) AS unit_key,
        md5(to_json(struct_pack(
            paywall_name, paywall_revision, experiment_id, product_ids_json, config_json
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
    c.source AS provider,
    c.account_id AS account_id,
    c.app_id AS app_id,
    c.placement_id AS placement_id,
    c.paywall_id AS paywall_id,
    c.paywall_name AS paywall_name,
    c.paywall_revision AS paywall_revision,
    c.experiment_id AS experiment_id,
    c.variant_id AS variant_id,
    c.product_ids_json AS product_ids_json,
    c.config_json AS config_json,
    c.valid_from AS valid_from,
    c.valid_to AS valid_to,
    p.project_id AS project_id,
    c.valid_from AS pulled_at,
    c.first_pull_id AS pull_id
FROM version_rows AS c
LEFT JOIN (
    SELECT
        source,
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE (source = 'adapty' AND selector_type = 'adapty_app')
        OR (source = 'superwall' AND selector_type = 'superwall_app')
    GROUP BY source, selector_value
) AS p ON p.source = c.source AND p.account_id = c.account_id
WHERE c.duplicate = 1
