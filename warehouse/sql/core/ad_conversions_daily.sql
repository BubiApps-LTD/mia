-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform campaign, source day, measurement product and action type
-- keys: platform, campaign_id, source_date, measurement_product, action_type
-- partition: source_date
-- Conversion claims by measurement product (replace_scope by account day). Products describe the same
-- conversions in different ways and overlap; they are never added to each other.
WITH reported AS (
    SELECT
        source, account_id, campaign_id, source_date, source_tz, measurement_product, action_type,
        value_count, source_revision, pulled_at, pull_id
    FROM raw.google_ads__conversions_daily
    UNION ALL BY NAME
    SELECT
        source, account_id, campaign_id, source_date, source_tz, measurement_product, action_type,
        value_count, source_revision, pulled_at, pull_id
    FROM raw.meta_ads__conversions_daily
),
winning AS (
    SELECT
        source, account_id, campaign_id, source_date, source_tz, measurement_product, action_type,
        value_count, source_revision, pulled_at, pull_id
    FROM reported
    QUALIFY dense_rank() OVER (
        PARTITION BY source, account_id, source_date
        ORDER BY source_revision DESC NULLS LAST, pulled_at DESC, pull_id DESC
    ) = 1
)
SELECT
    w.source AS platform,
    w.account_id AS account_id,
    w.campaign_id AS campaign_id,
    w.source_date AS source_date,
    w.source_tz AS source_tz,
    w.measurement_product AS measurement_product,
    w.action_type AS action_type,
    w.value_count AS value_count,
    l.project_id AS project_id,
    w.source_revision AS source_revision,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM winning AS w
LEFT JOIN link.campaign_app AS l ON l.platform = w.source AND l.campaign_id = w.campaign_id
