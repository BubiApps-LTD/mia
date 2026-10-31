-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform campaign, source day and country, from the winning revision of its account day
-- keys: platform, campaign_id, source_date, country
-- partition: source_date
-- replace_scope (V-02): an account day is replaced in full by its newest source revision, so rows that a
-- restatement dropped leave this table. Spend stays in the account currency (V-04); installs_reported is
-- the network's own claim and NULL where the network suppresses small counts.
WITH reported AS (
    SELECT
        source, account_id, campaign_id, source_date, source_tz, country, spend, currency, impressions,
        clicks, installs_reported, source_revision, pulled_at, pull_id
    FROM raw.apple_ads__campaign_country_daily
    UNION ALL BY NAME
    SELECT
        source, account_id, campaign_id, source_date, source_tz, country, spend, currency, impressions,
        clicks, installs_reported, source_revision, pulled_at, pull_id
    FROM raw.google_ads__campaign_country_daily
    UNION ALL BY NAME
    SELECT
        source, account_id, campaign_id, source_date, source_tz, country, spend, currency, impressions,
        clicks, installs_reported, source_revision, pulled_at, pull_id
    FROM raw.meta_ads__campaign_country_daily
    UNION ALL BY NAME
    SELECT
        source, account_id, campaign_id, source_date, source_tz, country, spend, currency, impressions,
        clicks, installs_reported, source_revision, pulled_at, pull_id
    FROM raw.tiktok_ads__campaign_country_daily
),
winning AS (
    SELECT
        source, account_id, campaign_id, source_date, source_tz, country, spend, currency, impressions,
        clicks, installs_reported, source_revision, pulled_at, pull_id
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
    w.country AS country,
    w.spend AS spend,
    w.currency AS currency,
    w.impressions AS impressions,
    w.clicks AS clicks,
    w.installs_reported AS installs_reported,
    l.project_id AS project_id,
    w.source_revision AS source_revision,
    w.pulled_at AS pulled_at,
    w.pull_id AS pull_id
FROM winning AS w
LEFT JOIN link.campaign_app AS l ON l.platform = w.source AND l.campaign_id = w.campaign_id
