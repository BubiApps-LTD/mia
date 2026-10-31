-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform change event and changed field, from the winning pull of its account day
-- keys: platform, account_id, change_event_id, field
-- The ad networks' own change history (V-06). Google Ads change_event (C-08): an account day is replaced in
-- full by its newest pull (an empty pull included: its window says which days it covers, V-02). actor_type
-- groups Google's client_type: ui (web, mobile app, Editor, bulk upload), api (Google Ads API, Search Ads
-- 360), automation (automated rules, scripts, applied recommendations, Google's internal tools); NULL when
-- Google names none. project_id comes from the campaign's binding (link.campaign_app, U-09); an
-- account-level change (no campaign) has none.
-- Meta Ads activities (C-09, P4.11): one row per activity; Meta names no field, so field is Meta's
-- event_type (e.g. update_ad_set_bid_amount). Meta's object types are its legacy names: CAMPAIGN_GROUP is a
-- campaign, CAMPAIGN an ad set, ADGROUP an ad. The campaign and ad set of an ad set or ad come from the
-- entity snapshots (Meta never moves an ad set or ad to another parent). actor_type: ui for Meta's own
-- apps (Ads Manager, Business Suite), api for any other app, NULL when Meta names none.
-- Apple Ads audit history (C-10, P4.12): one row per change and changed field; actor_type from Apple's
-- source (UI ui, API api, SYSTEM automation); entity_type is Apple's object type in lower case (campaign,
-- adgroup, keyword, ...); Apple names the campaign and ad group of every change itself.
WITH pulls AS (
    -- every published pull of the streams; an unchanged pull reads its rows from data_pull_id (V-08)
    SELECT source, account_id, pull_id, data_pull_id, pulled_at, window_start, window_end
    FROM raw.published_pulls
    WHERE
        (source = 'google_ads' AND stream = 'change_events')
        OR (source = 'meta_ads' AND stream = 'activities')
        OR (source = 'apple_ads' AND stream = 'audit_history')
),
covered AS (
    SELECT
        source, account_id, pull_id,
        CAST(unnest(generate_series(window_start, window_end, INTERVAL 1 DAY)) AS DATE) AS source_date
    FROM pulls
    WHERE window_start IS NOT NULL AND window_end IS NOT NULL
),
winners AS (
    -- per source account day the newest pull (V-02)
    SELECT c.source, c.account_id, c.source_date, p.pull_id, p.data_pull_id, p.pulled_at
    FROM covered AS c
    JOIN pulls AS p ON p.source = c.source AND p.account_id = c.account_id AND p.pull_id = c.pull_id
    QUALIFY row_number() OVER (
        PARTITION BY c.source, c.account_id, c.source_date ORDER BY p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
meta_adsets AS (
    SELECT account_id, adset_id, any_value(campaign_id ORDER BY pulled_at DESC, pull_id DESC) AS campaign_id
    FROM raw.meta_ads__adsets
    GROUP BY ALL
),
meta_ads AS (
    SELECT
        account_id, ad_id,
        any_value(campaign_id ORDER BY pulled_at DESC, pull_id DESC) AS campaign_id,
        any_value(adset_id ORDER BY pulled_at DESC, pull_id DESC) AS adset_id
    FROM raw.meta_ads__ads
    GROUP BY ALL
),
meta_rows AS (
    SELECT
        r.source, r.account_id, r.activity_id AS change_event_id, r.effective_at, r.source_date, r.source_tz,
        r.application_name AS client_type, r.application_id, r.actor_name AS actor, r.object_type,
        r.object_id, r.event_type, r.old_value, r.new_value, w.pulled_at, w.pull_id
    FROM winners AS w
    JOIN raw.meta_ads__activities AS r
        ON w.source = 'meta_ads' AND r.account_id = w.account_id AND r.source_date = w.source_date
        AND r.pull_id = w.data_pull_id
),
meta_events AS (
    SELECT
        m.source AS platform,
        m.account_id AS account_id,
        m.change_event_id AS change_event_id,
        m.effective_at AS effective_at,
        m.source_date AS source_date,
        m.source_tz AS source_tz,
        CASE
            WHEN m.application_name_ui THEN 'ui'
            WHEN m.application_id IS NOT NULL OR m.client_type IS NOT NULL THEN 'api'
        END AS actor_type,
        m.actor AS actor,
        m.client_type AS client_type,
        CASE upper(m.object_type)
            WHEN 'CAMPAIGN_GROUP' THEN 'campaign'
            WHEN 'CAMPAIGN' THEN 'adset'
            WHEN 'ADGROUP' THEN 'ad'
            WHEN 'AD_ACCOUNT' THEN 'account'
            ELSE lower(m.object_type)
        END AS entity_type,
        m.object_id AS entity,
        CASE
            WHEN starts_with(m.event_type, 'create') THEN 'CREATE'
            WHEN starts_with(m.event_type, 'delete') OR starts_with(m.event_type, 'remove') THEN 'REMOVE'
            WHEN starts_with(m.event_type, 'update') THEN 'UPDATE'
        END AS operation,
        CASE upper(m.object_type)
            WHEN 'CAMPAIGN_GROUP' THEN m.object_id
            WHEN 'CAMPAIGN' THEN s.campaign_id
            WHEN 'ADGROUP' THEN a.campaign_id
        END AS campaign_id,
        CASE upper(m.object_type) WHEN 'CAMPAIGN' THEN m.object_id WHEN 'ADGROUP' THEN a.adset_id END
            AS ad_group_id,
        m.event_type AS field,
        m.old_value AS old_value,
        m.new_value AS new_value,
        m.pulled_at AS pulled_at,
        m.pull_id AS pull_id
    FROM (
        SELECT
            *,
            coalesce(client_type IN (
                'Ads Manager', 'Meta Ads Manager', 'Facebook Ads Manager', 'Ads Manager App',
                'Meta Business Suite', 'Business Manager'
            ), false) AS application_name_ui
        FROM meta_rows
    ) AS m
    LEFT JOIN meta_adsets AS s
        ON upper(m.object_type) = 'CAMPAIGN' AND s.account_id = m.account_id AND s.adset_id = m.object_id
    LEFT JOIN meta_ads AS a
        ON upper(m.object_type) = 'ADGROUP' AND a.account_id = m.account_id AND a.ad_id = m.object_id
),
google AS (
    SELECT
        r.source, r.account_id, r.change_event_id, r.effective_at, r.source_date, r.source_tz,
        r.client_type, r.user_email, r.resource_type, r.resource_name, r.operation, r.campaign_id,
        r.ad_group_id, r.field, r.old_value, r.new_value, w.pulled_at, w.pull_id
    FROM winners AS w
    JOIN raw.google_ads__change_events AS r
        ON w.source = 'google_ads' AND r.account_id = w.account_id AND r.source_date = w.source_date AND r.pull_id = w.data_pull_id
),
google_events AS (
    SELECT
        g.source AS platform,
        g.account_id AS account_id,
        g.change_event_id AS change_event_id,
        g.effective_at AS effective_at,
        g.source_date AS source_date,
        g.source_tz AS source_tz,
        CASE
            WHEN g.client_type IN (
                'GOOGLE_ADS_WEB_CLIENT', 'GOOGLE_ADS_MOBILE_APP', 'GOOGLE_ADS_EDITOR', 'GOOGLE_ADS_BULK_UPLOAD'
            ) THEN 'ui'
            WHEN g.client_type IN ('GOOGLE_ADS_API', 'SEARCH_ADS_360_SYNC', 'SEARCH_ADS_360_POST') THEN 'api'
            WHEN g.client_type IN (
                'GOOGLE_ADS_AUTOMATED_RULE', 'GOOGLE_ADS_SCRIPTS', 'GOOGLE_ADS_RECOMMENDATIONS',
                'GOOGLE_ADS_RECOMMENDATIONS_SUBSCRIPTION', 'INTERNAL_TOOL'
            ) THEN 'automation'
        END AS actor_type,
        g.user_email AS actor,
        g.client_type AS client_type,
        lower(g.resource_type) AS entity_type,
        g.resource_name AS entity,
        g.operation AS operation,
        g.campaign_id AS campaign_id,
        g.ad_group_id AS ad_group_id,
        g.field AS field,
        g.old_value AS old_value,
        g.new_value AS new_value,
        g.pulled_at AS pulled_at,
        g.pull_id AS pull_id
    FROM google AS g
),
apple_events AS (
    SELECT
        r.source AS platform,
        r.account_id AS account_id,
        r.change_id AS change_event_id,
        r.effective_at AS effective_at,
        r.source_date AS source_date,
        r.source_tz AS source_tz,
        CASE upper(r.actor_source) WHEN 'UI' THEN 'ui' WHEN 'API' THEN 'api' WHEN 'SYSTEM' THEN 'automation' END
            AS actor_type,
        r.actor AS actor,
        r.actor_source AS client_type,
        lower(r.object_type) AS entity_type,
        r.object_id AS entity,
        CASE upper(r.operation) WHEN 'DELETE' THEN 'REMOVE' ELSE upper(r.operation) END AS operation,
        r.campaign_id AS campaign_id,
        r.adgroup_id AS ad_group_id,
        r.field AS field,
        r.old_value AS old_value,
        r.new_value AS new_value,
        w.pulled_at AS pulled_at,
        w.pull_id AS pull_id
    FROM winners AS w
    JOIN raw.apple_ads__audit_history AS r
        ON w.source = 'apple_ads' AND r.account_id = w.account_id AND r.source_date = w.source_date
        AND r.pull_id = w.data_pull_id
),
events AS (
    SELECT * FROM google_events
    UNION ALL BY NAME
    SELECT * FROM meta_events
    UNION ALL BY NAME
    SELECT * FROM apple_events
)
SELECT
    e.platform, e.account_id, e.change_event_id, e.effective_at, e.source_date, e.source_tz, e.actor_type,
    e.actor, e.client_type, e.entity_type, e.entity, e.operation, e.campaign_id, e.ad_group_id, e.field,
    e.old_value, e.new_value, l.project_id AS project_id, e.pulled_at, e.pull_id
FROM events AS e
LEFT JOIN link.campaign_app AS l ON l.platform = e.platform AND l.campaign_id = e.campaign_id
