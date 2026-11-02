-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per exported GA4 event of a dataset day (its winning pull, by newest table revision)
-- keys: dataset, source_date, event_ts, event_name, user_pseudo_id, stream_id, event_bundle_sequence_id, batch_ordering_id, batch_page_id, batch_event_index
-- partition: source_date
-- Firebase / GA4 events of the BigQuery export (C-07 deep mode, P5.03): one pull per daily table
-- events_YYYYMMDD of a dataset analytics_<property id>. replace_scope (V-02): per dataset day the pull of the
-- newest source_revision (the table's lastModifiedTime, zero-padded), then the newest pull, replaces it in
-- full, also when it has no row, so a slower pull of an older table version never wins; the export adds late
-- events for up to 3 days, which the connector reads again. event_params and user_properties become MAPs keyed by the parameter name, each value
-- the export's typed value struct (the first entry wins when the export repeats a key). event_timestamp is
-- UTC microseconds; source_date is the table's day in the property's time zone. Nothing is computed (U-01).
-- project_id comes from the bq_dataset binding of the dataset (U-09).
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
winners AS (
    SELECT *
    FROM covered
    QUALIFY row_number() OVER (
        PARTITION BY account_id, source_date
        ORDER BY source_revision DESC NULLS LAST, pulled_at DESC, pull_id DESC
    ) = 1
),
events AS (
    SELECT r.*, w.pulled_at AS won_at, w.pull_id AS won_pull_id
    FROM winners AS w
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
)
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
    e.won_pull_id AS pull_id
FROM events AS e
LEFT JOIN dataset_projects AS d ON d.dataset = e.account_id
