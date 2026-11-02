-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per exported GA4 event of a dataset day (its winning pull, by newest table revision), in every complete pull that held it
-- keys: dataset, source_date, event_ts, event_name, user_pseudo_id, stream_id, event_bundle_sequence_id, batch_ordering_id, batch_page_id, batch_event_index, pull_id
-- partition: source_date
-- Every pull version of core.firebase_events (P7.15, V-02): the rows of every complete pull, the replacement
-- rule not applied. The model is core.firebase_events with each winner selection replayed in pulled_at order
-- under the core precedence: valid_from is the pulled_at at which a version became the one core shows,
-- valid_to the pulled_at at which the next winner replaced it ('infinity' while current; both NULL for a
-- version that never won). The open versions are core.firebase_events; retracted_at as in
-- mia.lake.replacement.resolve. project_id and other lookups (bindings, links) are today's, as in core.
-- Nothing is computed (U-01).
WITH pulls AS (
    -- every published events pull; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at, source_revision, window_start, window_end
    FROM raw.published_pulls
    WHERE source = 'bigquery_bridge' AND stream = 'events'
),
covered AS (
    SELECT
        account_id, pull_id, data_pull_id, pulled_at, source_revision,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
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
        account_id, source_date, pull_id,
        pulled_at AS valid_from,
        coalesce(
            lead(pulled_at) OVER (
                PARTITION BY account_id, source_date ORDER BY pulled_at, pull_id
            ),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM (
        SELECT
            *,
            max(precedence) OVER (
                PARTITION BY account_id, source_date ORDER BY pulled_at, pull_id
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
        AND w.source_date = a.source_date
        AND w.pull_id = a.pull_id
),
events AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id, w.valid_from, w.valid_to
    FROM replayed AS w
    JOIN raw.bigquery_bridge__events AS r
        ON r.account_id = w.account_id AND r.pull_id = w.data_pull_id AND r.source_date = w.source_date
),
dataset_projects AS (
    SELECT
        selector_value AS dataset,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE source = 'bigquery_bridge' AND selector_type = 'bq_dataset'
    GROUP BY selector_value
),
versioned AS (
    SELECT
        e.account_id AS dataset,
        regexp_extract(e.account_id, 'analytics_([0-9]+)$', 1) AS property_id,
        e.source_date AS source_date,
        e.source_tz AS source_tz,
        timezone('UTC', make_timestamp(e.event_timestamp)) AS event_ts,
        e.event_name AS event_name,
        e.user_pseudo_id AS user_pseudo_id,
        e.user_id AS user_id,
        e.platform AS platform,
        e.stream_id AS stream_id,
        e.app_info.id AS app_store_id,
        e.app_info.firebase_app_id AS firebase_app_id,
        e.app_info.version AS app_version,
        e.geo.country AS country,
        e.traffic_source.name AS traffic_source_name,
        e.traffic_source.medium AS traffic_source_medium,
        e.traffic_source.source AS traffic_source_source,
        map_from_entries(
            list_filter(
                e.event_params,
                lambda p, i: list_position(list_transform(e.event_params, lambda q: q.key), p.key) = i
            )
        ) AS params,
        map_from_entries(
            list_filter(
                e.user_properties,
                lambda p, i: list_position(list_transform(e.user_properties, lambda q: q.key), p.key) = i
            )
        ) AS user_props,
        e.event_bundle_sequence_id AS event_bundle_sequence_id,
        e.batch_ordering_id AS batch_ordering_id,
        e.batch_page_id AS batch_page_id,
        e.batch_event_index AS batch_event_index,
        d.project_id AS project_id,
        e.won_at AS pulled_at,
        e.won_pull_id AS pull_id,
        e.valid_from AS valid_from,
        e.valid_to AS valid_to
    FROM events AS e
    LEFT JOIN dataset_projects AS d ON d.dataset = e.account_id
),
keyed AS (
    -- per key (the core keys): is it still in core, and when did the last version that held it there end
    SELECT
        v.*,
        coalesce(bool_or(v.valid_to = CAST('infinity' AS TIMESTAMPTZ)) OVER (PARTITION BY 
            v.dataset, v.source_date, v.event_ts, v.event_name, v.user_pseudo_id, v.stream_id,
            v.event_bundle_sequence_id, v.batch_ordering_id, v.batch_page_id, v.batch_event_index
        ), false)
            AS key_current,
        max(v.valid_to) OVER (PARTITION BY 
            v.dataset, v.source_date, v.event_ts, v.event_name, v.user_pseudo_id, v.stream_id,
            v.event_bundle_sequence_id, v.batch_ordering_id, v.batch_page_id, v.batch_event_index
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
            k.dataset, k.property_id, k.source_date, k.source_tz, k.event_ts, k.event_name,
            k.user_pseudo_id, k.user_id, k.platform, k.stream_id, k.app_store_id, k.firebase_app_id,
            k.app_version, k.country, k.traffic_source_name, k.traffic_source_medium,
            k.traffic_source_source, k.params, k.user_props, k.event_bundle_sequence_id,
            k.batch_ordering_id, k.batch_page_id, k.batch_event_index, k.project_id
        ) END AS retracted_at
    FROM keyed AS k
)
SELECT
    r.dataset AS dataset,
    r.property_id AS property_id,
    r.source_date AS source_date,
    r.source_tz AS source_tz,
    r.event_ts AS event_ts,
    r.event_name AS event_name,
    r.user_pseudo_id AS user_pseudo_id,
    r.user_id AS user_id,
    r.platform AS platform,
    r.stream_id AS stream_id,
    r.app_store_id AS app_store_id,
    r.firebase_app_id AS firebase_app_id,
    r.app_version AS app_version,
    r.country AS country,
    r.traffic_source_name AS traffic_source_name,
    r.traffic_source_medium AS traffic_source_medium,
    r.traffic_source_source AS traffic_source_source,
    r.params AS params,
    r.user_props AS user_props,
    r.event_bundle_sequence_id AS event_bundle_sequence_id,
    r.batch_ordering_id AS batch_ordering_id,
    r.batch_page_id AS batch_page_id,
    r.batch_event_index AS batch_event_index,
    r.project_id AS project_id,
    r.pulled_at AS pulled_at,
    r.pull_id AS pull_id,
    r.valid_from AS valid_from,
    r.valid_to AS valid_to,
    r.retracted_at AS retracted_at
FROM retracted AS r
-- stored by (valid_to, source_date) so zone maps skip superseded versions for a recent as_of (ADR-0026)
ORDER BY valid_to, source_date
