-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform campaign that a network reported or a campaign binding names
-- keys: platform, campaign_id
-- Campaign -> app -> project link (P1.08, P7.01; U-09, V-07). Fact models join it on (platform, campaign_id)
-- to derive project_id; raw data never carries it.
-- Automatic assignment follows only the key each network itself reports for the promoted app, compared by
-- exact equality with the store keys of the app registry (core.apps); nothing is guessed (V-07):
--   Google Ads  campaign.app_campaign_setting.app_id: the App Store ID (APPLE_APP_STORE) or the package
--               name (GOOGLE_APP_STORE);
--   Meta Ads    promoted_object.object_store_url of the campaign, else the one store URL of its ad sets:
--               the App Store ID of an apps.apple.com / itunes.apple.com URL, the id of a Google Play URL;
--   Apple Ads   promotedObjectId (else adamId) of a campaign whose promotedObjectType is APPSTORE_APP;
--   TikTok Ads  app_id, resolved through the advertiser's app list (raw.tiktok_ads__apps): the store URL,
--               else the package name TikTok reports for it.
-- Any other promotion type (an Apple Maps brand, a store URL of another store) is stored as unsupported; a
-- campaign that reports no app is no_app; a store key no registered app has is unmatched. Those campaigns
-- have no project and land in the panel's Unassigned list.
-- A manual binding (panel) overrides everything automatic. Without one, the automatic match and any auto
-- campaign binding of state.sqlite give the project; a campaign that ends up in more than one project has
-- status conflict and no project, so it never mixes into either.
WITH apple AS (
    SELECT
        source AS platform, account_id, campaign_id,
        coalesce(json_extract_string(config_json, '$.promotedObjectId'), promoted_app_ref) AS promoted_app_ref,
        json_extract_string(config_json, '$.promotedObjectType') AS promoted_type
    FROM raw.apple_ads__campaigns
    QUALIFY row_number() OVER (PARTITION BY campaign_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
google AS (
    SELECT source AS platform, account_id, campaign_id, promoted_app_ref, app_store
    FROM raw.google_ads__campaigns
    QUALIFY row_number() OVER (PARTITION BY campaign_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
meta_campaigns AS (
    SELECT source AS platform, account_id, campaign_id, promoted_app_ref
    FROM raw.meta_ads__campaigns
    QUALIFY row_number() OVER (PARTITION BY campaign_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
meta_adsets AS (
    SELECT campaign_id, promoted_app_ref
    FROM raw.meta_ads__adsets
    QUALIFY row_number() OVER (PARTITION BY adset_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
meta_adset_apps AS (
    -- a campaign without its own promoted_object carries the one store URL of its ad sets, never a pick
    SELECT campaign_id, min(promoted_app_ref) AS promoted_app_ref
    FROM meta_adsets
    WHERE promoted_app_ref IS NOT NULL
    GROUP BY campaign_id
    HAVING count(DISTINCT promoted_app_ref) = 1
),
meta AS (
    SELECT c.platform, c.account_id, c.campaign_id, coalesce(c.promoted_app_ref, a.promoted_app_ref) AS url
    FROM meta_campaigns AS c
    LEFT JOIN meta_adset_apps AS a ON a.campaign_id = c.campaign_id
),
tiktok AS (
    SELECT source AS platform, account_id, campaign_id, promoted_app_ref
    FROM raw.tiktok_ads__campaigns
    QUALIFY row_number() OVER (PARTITION BY campaign_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
tiktok_apps AS (
    SELECT tiktok_app_id, upper(platform) AS app_platform, package_name, download_url
    FROM raw.tiktok_ads__apps
    QUALIFY row_number() OVER (PARTITION BY tiktok_app_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
store_urls AS (
    -- the store key a store URL carries (Meta object_store_url, TikTok download_url)
    SELECT
        url,
        CASE
            WHEN regexp_matches(url, '^https?://(apps|itunes)\.apple\.com/(.*/)?id[0-9]+([/?#].*)?$')
                THEN 'adam_id'
            WHEN regexp_matches(url, '^https?://play\.google\.com/store/apps/details\?(.*&)?id=[^&#]+')
                THEN 'package_name'
        END AS key_type,
        CASE
            WHEN regexp_matches(url, '^https?://(apps|itunes)\.apple\.com/(.*/)?id[0-9]+([/?#].*)?$')
                THEN regexp_extract(url, '/id([0-9]+)([/?#].*)?$', 1)
            WHEN regexp_matches(url, '^https?://play\.google\.com/store/apps/details\?(.*&)?id=[^&#]+')
                THEN regexp_extract(url, '[?&]id=([^&#]+)', 1)
        END AS store_key
    FROM (
        SELECT url FROM meta WHERE url IS NOT NULL
        UNION
        SELECT download_url FROM tiktok_apps WHERE download_url IS NOT NULL
    ) AS u (url)
),
reported AS (
    -- one row per reported campaign: the network's own app key and the store key it stands for
    SELECT
        platform, account_id, campaign_id, promoted_app_ref,
        CASE WHEN promoted_type IS NULL OR promoted_type = 'APPSTORE_APP' THEN 'adam_id' END AS key_type,
        CASE WHEN promoted_type IS NULL OR promoted_type = 'APPSTORE_APP' THEN promoted_app_ref END AS store_key,
        promoted_type IS NOT NULL AND promoted_type <> 'APPSTORE_APP' AS unsupported
    FROM apple
    UNION ALL
    SELECT
        platform, account_id, campaign_id, promoted_app_ref,
        CASE
            WHEN app_store = 'APPLE_APP_STORE' THEN 'adam_id'
            WHEN app_store = 'GOOGLE_APP_STORE' THEN 'package_name'
            WHEN app_store IS NULL THEN 'any'
        END AS key_type,
        CASE WHEN app_store IS NULL OR app_store IN ('APPLE_APP_STORE', 'GOOGLE_APP_STORE')
            THEN promoted_app_ref END AS store_key,
        promoted_app_ref IS NOT NULL AND app_store IS NOT NULL
            AND app_store NOT IN ('APPLE_APP_STORE', 'GOOGLE_APP_STORE') AS unsupported
    FROM google
    UNION ALL
    SELECT
        m.platform, m.account_id, m.campaign_id, m.url AS promoted_app_ref, u.key_type, u.store_key,
        m.url IS NOT NULL AND u.key_type IS NULL AS unsupported
    FROM meta AS m
    LEFT JOIN store_urls AS u ON u.url = m.url
    UNION ALL
    SELECT
        t.platform, t.account_id, t.campaign_id, t.promoted_app_ref,
        CASE
            WHEN u.key_type IS NOT NULL THEN u.key_type
            WHEN a.package_name IS NOT NULL AND a.app_platform = 'ANDROID' THEN 'package_name'
            WHEN a.package_name IS NOT NULL AND a.app_platform = 'IOS' THEN 'bundle_id'
        END AS key_type,
        CASE
            WHEN u.key_type IS NOT NULL THEN u.store_key
            WHEN a.app_platform IN ('ANDROID', 'IOS') THEN a.package_name
        END AS store_key,
        a.tiktok_app_id IS NOT NULL AND a.download_url IS NOT NULL AND u.key_type IS NULL
            AND NOT (a.package_name IS NOT NULL AND a.app_platform IN ('ANDROID', 'IOS')) AS unsupported
    FROM tiktok AS t
    LEFT JOIN tiktok_apps AS a ON a.tiktok_app_id = t.promoted_app_ref
    LEFT JOIN store_urls AS u ON u.url = a.download_url
),
registry AS (
    SELECT 'adam_id' AS key_type, apple_adam_id AS store_key, app_id, project_id
    FROM core.apps WHERE apple_adam_id IS NOT NULL
    UNION ALL
    SELECT 'package_name', package_name, app_id, project_id FROM core.apps WHERE package_name IS NOT NULL
    UNION ALL
    SELECT 'bundle_id', bundle_id, app_id, project_id FROM core.apps WHERE bundle_id IS NOT NULL
),
matched AS (
    -- exact equality of the store key only (V-07): no case folding, no name or fuzzy matching
    SELECT
        r.platform, r.campaign_id,
        CASE WHEN count(DISTINCT g.app_id) = 1 THEN min(g.app_id) END AS app_id,
        CASE WHEN count(DISTINCT g.app_id) = 1 THEN min(g.project_id) END AS project_id
    FROM reported AS r
    JOIN registry AS g
        ON g.store_key = r.store_key
        AND (g.key_type = r.key_type OR (r.key_type = 'any' AND g.key_type IN ('adam_id', 'package_name')))
    GROUP BY r.platform, r.campaign_id
),
derived AS (
    SELECT
        r.platform, r.campaign_id, r.account_id, r.promoted_app_ref, r.key_type, r.store_key,
        m.app_id, m.project_id,
        CASE
            WHEN m.project_id IS NOT NULL THEN 'assigned'
            WHEN r.unsupported THEN 'unsupported'
            WHEN r.promoted_app_ref IS NULL THEN 'no_app'
            ELSE 'unmatched'
        END AS reason
    FROM reported AS r
    LEFT JOIN matched AS m ON m.platform = r.platform AND m.campaign_id = r.campaign_id
),
bindings AS (
    SELECT source AS platform, selector_value AS campaign_id, project_id, method
    FROM core.project_bindings
    WHERE selector_type = 'campaign'
),
candidates AS (
    -- a manual binding wins; else the automatic match and every auto binding take part together
    SELECT platform, campaign_id, project_id, method, CASE WHEN method = 'manual' THEN 0 ELSE 1 END AS rank
    FROM bindings
    UNION ALL
    SELECT platform, campaign_id, project_id, 'auto', 1 FROM derived WHERE project_id IS NOT NULL
),
preferred AS (
    SELECT platform, campaign_id, project_id, method
    FROM candidates
    QUALIFY rank = min(rank) OVER (PARTITION BY platform, campaign_id)
),
chosen AS (
    SELECT
        platform, campaign_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id,
        min(method) AS method,
        CASE WHEN min(project_id) = max(project_id) THEN 'assigned' ELSE 'conflict' END AS status
    FROM preferred
    GROUP BY platform, campaign_id
),
campaigns AS (
    SELECT platform, campaign_id FROM derived
    UNION
    SELECT platform, campaign_id FROM bindings
)
SELECT
    k.platform,
    k.campaign_id,
    d.account_id,
    d.promoted_app_ref,
    d.key_type AS store_key_type,
    d.store_key,
    CASE WHEN c.project_id IS NOT NULL AND d.project_id = c.project_id THEN d.app_id END AS app_id,
    c.project_id,
    c.method,
    coalesce(c.status, d.reason) AS status
FROM campaigns AS k
LEFT JOIN derived AS d ON d.platform = k.platform AND d.campaign_id = k.campaign_id
LEFT JOIN chosen AS c ON c.platform = k.platform AND c.campaign_id = k.campaign_id
