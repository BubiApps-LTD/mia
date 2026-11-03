-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per paywall event of a revenue provider, in every complete pull that held it
-- keys: provider, account_id, event_id, pull_id
-- Every pull version of core.paywall_events (P7.15, V-02): the rows of every complete pull, the replacement
-- rule not applied. The model is core.paywall_events with each winner selection replayed in pulled_at order
-- under the core precedence: valid_from is the pulled_at at which a version became the one core shows,
-- valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a
-- version that never won). The open versions are core.paywall_events; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
WITH visits AS (
    -- the first copy pulled of a visit is core from its pull on; a later copy never is
    SELECT
        *,
        CASE WHEN row_number() OVER (PARTITION BY account_id, visit_key ORDER BY pulled_at, pull_id) = 1
            THEN pulled_at END AS valid_from,
        CASE WHEN row_number() OVER (PARTITION BY account_id, visit_key ORDER BY pulled_at, pull_id) = 1
            THEN CAST('infinity' AS TIMESTAMPTZ) END AS valid_to
    FROM raw.adapty__paywall_visits
),
adapty_rows AS (
    SELECT
        'adapty' AS provider,
        v.account_id AS account_id,
        v.visit_key AS event_id,
        'paywall_view' AS event_type,
        v.paywall_showed_at AS occurred_at,
        v.source_date AS source_date,
        v.profile_id AS user_key,
        v.store AS store,
        v.developer_id AS placement_id,
        v.paywall_name AS paywall_name,
        v.paywall_revision AS paywall_revision,
        v.ab_test_name AS experiment_name,
        v.ab_test_revision AS experiment_revision,
        v.profile_country AS country,
        v.install_date AS installed_at,
        v.pulled_at AS pulled_at,
        v.pull_id AS pull_id,
        v.valid_from AS valid_from,
        v.valid_to AS valid_to
    FROM visits AS v
),
sw_pulls AS (
    -- every published events pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'superwall' AND stream = 'events'
),
sw_covered AS (
    SELECT
        account_id, pull_id, data_pull_id, pulled_at,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM sw_pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
sw_replayed AS (
    SELECT
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (PARTITION BY account_id, source_date ORDER BY pulled_at, pull_id),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to,
        *
    FROM sw_covered
),
sw_events AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id, w.valid_from, w.valid_to
    FROM sw_replayed AS w
    JOIN raw.superwall__events AS r
        ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id AND r.source_date = w.source_date
    WHERE r.name IN ('paywall_open', 'paywall_close', 'paywall_decline')
        AND NOT coalesce(r.is_sandbox, false)
    -- one row per event_key inside a version (replica copies repeat a row)
    QUALIFY row_number() OVER (
        PARTITION BY r.account_id, r.event_key, w.pull_id, w.source_date ORDER BY r.ts
    ) = 1
),
superwall_rows AS (
    SELECT
        'superwall' AS provider,
        e.account_id AS account_id,
        e.event_key AS event_id,
        CASE e.name
            WHEN 'paywall_open' THEN 'paywall_view'
            WHEN 'paywall_close' THEN 'paywall_close'
            ELSE 'paywall_decline'
        END AS event_type,
        e.ts AS occurred_at,
        e.source_date AS source_date,
        e.app_user_id AS user_key,
        CAST(NULL AS VARCHAR) AS store,
        json_extract_string(e.props, '$."$presented_by_event_name"') AS placement_id,
        CAST(NULL AS VARCHAR) AS paywall_name,
        CAST(NULL AS VARCHAR) AS paywall_revision,
        CAST(NULL AS VARCHAR) AS experiment_name,
        CAST(NULL AS VARCHAR) AS experiment_revision,
        CAST(NULL AS VARCHAR) AS country,
        CAST(NULL AS TIMESTAMPTZ) AS installed_at,
        e.won_at AS pulled_at,
        e.won_pull_id AS pull_id,
        e.valid_from AS valid_from,
        e.valid_to AS valid_to
    FROM sw_events AS e
),
events AS (
    SELECT * FROM adapty_rows
    UNION ALL BY NAME
    SELECT * FROM superwall_rows
),
bound AS (
    SELECT
        source,
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE (source = 'adapty' AND selector_type = 'adapty_app')
        OR (source = 'superwall' AND selector_type = 'superwall_app')
    GROUP BY source, selector_value
),
versioned AS (
    SELECT
        e.provider AS provider,
        e.account_id AS account_id,
        e.event_id AS event_id,
        e.event_type AS event_type,
        e.occurred_at AS occurred_at,
        e.source_date AS source_date,
        e.user_key AS user_key,
        e.store AS store,
        e.placement_id AS placement_id,
        e.paywall_name AS paywall_name,
        e.paywall_revision AS paywall_revision,
        e.experiment_name AS experiment_name,
        e.experiment_revision AS experiment_revision,
        e.country AS country,
        e.installed_at AS installed_at,
        p.project_id AS project_id,
        e.pulled_at AS pulled_at,
        e.pull_id AS pull_id,
        e.valid_from AS valid_from,
        e.valid_to AS valid_to
    FROM events AS e
    LEFT JOIN bound AS p ON p.source = e.provider AND p.account_id = e.account_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.provider, v.account_id, v.event_id
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.provider, v.account_id, v.event_id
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
            k.provider, k.account_id, k.event_id, k.event_type, k.occurred_at, k.source_date, k.user_key,
            k.store, k.placement_id, k.paywall_name, k.paywall_revision, k.experiment_name,
            k.experiment_revision, k.country, k.installed_at, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.provider AS provider,
    r.account_id AS account_id,
    r.event_id AS event_id,
    r.event_type AS event_type,
    r.occurred_at AS occurred_at,
    r.source_date AS source_date,
    r.user_key AS user_key,
    r.store AS store,
    r.placement_id AS placement_id,
    r.paywall_name AS paywall_name,
    r.paywall_revision AS paywall_revision,
    r.experiment_name AS experiment_name,
    r.experiment_revision AS experiment_revision,
    r.country AS country,
    r.installed_at AS installed_at,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
