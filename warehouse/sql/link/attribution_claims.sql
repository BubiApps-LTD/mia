-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per claim source, provider account, user and attributed acquisition episode
-- keys: claim_source, provider, account_id, user_key, episode_id
-- Attribution claims as the sources report them; a user can have several and MIA does not arbitrate between
-- claims (link layer). Claim sources (P7.04):
--   revenuecat_attr  a RevenueCat customer's attribution attributes ($mediaSource, $campaign, $adGroup, $ad,
--                    $keyword, $creative), one claim per customer with no Apple Ads id
--   asa_adservices   the AdServices answer the app hands to RevenueCat: a customer whose attributes carry the
--                    Apple Ads ids ($appleAdsCampaignId, ...), one claim per customer, platform apple_ads
--   appsflyer        every non-organic line of the raw installs report (core.mmp_installs)
--   adjust           every install, reinstall and reattribution line of the upload whose network is not Organic
--   ga4_first_user   GA4's first-user traffic source (traffic_source) of the user's first_open or first_visit
--                    event; a user with no such event in the export gets it from the earliest exported event
-- meta_install_referrer is not built: no source reports it under a standard field (owner decision KR3), and
-- tenjin reports no user-level rows. The MMP and GA4 claims carry the episode_id of the
-- link.acquisition_episodes event they attribute (same hash); RevenueCat claims report no install event and
-- have none. Platform ids only as the source reports them (V-07): the Apple Ads ids of the AdServices claim;
-- for an MMP claim the platform comes from an exact equality of the MMP's own media source with the network
-- identifiers below, and campaign_id, adset_id and ad_id are the ids the MMP reports. Meta-attributed MMP
-- lines keep no campaign, ad set or ad (hidden in core.mmp_installs.meta_amm_fields, M-12).
WITH attribution AS (
    SELECT provider, account_id, user_key, key, value, updated_at, project_id, pulled_at, pull_id
    FROM core.customer_attributes
    WHERE key IN (
        '$mediaSource', '$campaign', '$adGroup', '$ad', '$keyword', '$creative', '$appleAdsCampaignId',
        '$appleAdsAdGroupId', '$appleAdsKeywordId', '$appleAdsAdId', '$appleAdsOrgId',
        '$appleAdsCountryOrRegion', '$claimType', '$conversionType', '$supplyPlacement'
    )
    AND value IS NOT NULL
),
claims AS (
    SELECT
        provider,
        account_id,
        user_key,
        project_id,
        pulled_at,
        pull_id,
        max(value) FILTER (WHERE key = '$mediaSource') AS media_source,
        max(value) FILTER (WHERE key = '$campaign') AS campaign,
        max(value) FILTER (WHERE key = '$adGroup') AS ad_group,
        max(value) FILTER (WHERE key = '$ad') AS ad,
        max(value) FILTER (WHERE key = '$keyword') AS keyword,
        max(value) FILTER (WHERE key = '$creative') AS creative,
        max(value) FILTER (WHERE key = '$appleAdsCampaignId') AS apple_ads_campaign_id,
        max(value) FILTER (WHERE key = '$appleAdsAdGroupId') AS apple_ads_ad_group_id,
        max(value) FILTER (WHERE key = '$appleAdsKeywordId') AS apple_ads_keyword_id,
        max(value) FILTER (WHERE key = '$appleAdsAdId') AS apple_ads_ad_id,
        max(value) FILTER (WHERE key = '$appleAdsOrgId') AS apple_ads_org_id,
        max(value) FILTER (WHERE key = '$appleAdsCountryOrRegion') AS apple_ads_country_or_region,
        max(value) FILTER (WHERE key = '$claimType') AS claim_type,
        max(value) FILTER (WHERE key = '$conversionType') AS conversion_type,
        max(value) FILTER (WHERE key = '$supplyPlacement') AS supply_placement,
        min(updated_at) AS claimed_at
    FROM attribution
    GROUP BY provider, account_id, user_key, project_id, pulled_at, pull_id
),
rc_claims AS (
    SELECT
        CASE
            WHEN coalesce(apple_ads_campaign_id, apple_ads_ad_group_id, apple_ads_keyword_id, apple_ads_ad_id)
                IS NOT NULL THEN 'asa_adservices'
            ELSE 'revenuecat_attr'
        END AS claim_source,
        provider AS provider,
        account_id AS account_id,
        'revenuecat_app_user_id' AS user_id_type,
        user_key AS user_key,
        CAST(NULL AS VARCHAR) AS episode_id,
        CAST(NULL AS VARCHAR) AS app_ref,
        CASE
            WHEN coalesce(apple_ads_campaign_id, apple_ads_ad_group_id, apple_ads_keyword_id, apple_ads_ad_id)
                IS NOT NULL THEN 'apple_ads'
        END AS platform,
        apple_ads_campaign_id AS campaign_id,
        apple_ads_ad_group_id AS adset_id,
        apple_ads_ad_id AS ad_id,
        apple_ads_keyword_id AS keyword_id,
        media_source AS media_source,
        CAST(NULL AS VARCHAR) AS medium,
        campaign AS campaign,
        ad_group AS ad_group,
        ad AS ad,
        keyword AS keyword,
        creative AS creative,
        apple_ads_org_id AS apple_ads_org_id,
        apple_ads_country_or_region AS apple_ads_country_or_region,
        claim_type AS claim_type,
        conversion_type AS conversion_type,
        supply_placement AS supply_placement,
        claimed_at AS claimed_at,
        project_id AS project_id,
        pulled_at AS pulled_at,
        pull_id AS pull_id
    FROM claims
),
mmp_claims AS (
    SELECT
        mmp AS claim_source,
        mmp AS provider,
        app_id AS account_id,
        CASE mmp WHEN 'appsflyer' THEN 'appsflyer_id' ELSE 'adjust_adid' END AS user_id_type,
        CASE mmp WHEN 'appsflyer' THEN appsflyer_id ELSE adid END AS user_key,
        md5(concat_ws(
            '|', mmp, app_id, CASE mmp WHEN 'appsflyer' THEN appsflyer_id ELSE adid END,
            coalesce(conversion_type, ''), coalesce(CAST(epoch_us(installed_at) AS VARCHAR), ''),
            coalesce(CAST(epoch_us(touch_at) AS VARCHAR), '')
        )) AS episode_id,
        app_id AS app_ref,
        CASE
            WHEN mmp = 'appsflyer' AND media_source = 'googleadwords_int' THEN 'google_ads'
            WHEN mmp = 'appsflyer' AND media_source = 'Facebook Ads' THEN 'meta_ads'
            WHEN mmp = 'appsflyer' AND media_source = 'Apple Search Ads' THEN 'apple_ads'
            WHEN mmp = 'appsflyer' AND media_source = 'tiktokglobal_int' THEN 'tiktok_ads'
            WHEN mmp = 'adjust' AND media_source = 'Apple Search Ads' THEN 'apple_ads'
            WHEN mmp = 'adjust' AND media_source IN (
                'Facebook Installs', 'Instagram Installs', 'Off-Facebook Installs', 'Facebook Messenger Installs',
                'Audience Network Installs'
            ) THEN 'meta_ads'
        END AS platform,
        campaign_id AS campaign_id,
        adset_id AS adset_id,
        ad_id AS ad_id,
        CAST(NULL AS VARCHAR) AS keyword_id,
        media_source AS media_source,
        channel AS medium,
        campaign AS campaign,
        adset AS ad_group,
        ad AS ad,
        keywords AS keyword,
        CAST(NULL AS VARCHAR) AS creative,
        CAST(NULL AS VARCHAR) AS apple_ads_org_id,
        CAST(NULL AS VARCHAR) AS apple_ads_country_or_region,
        touch_type AS claim_type,
        conversion_type AS conversion_type,
        CAST(NULL AS VARCHAR) AS supply_placement,
        installed_at AS claimed_at,
        project_id AS project_id,
        pulled_at AS pulled_at,
        pull_id AS pull_id
    FROM core.mmp_installs
    WHERE report <> 'organic_installs_report'
        AND NOT (mmp = 'adjust' AND media_source = 'Organic')
        AND media_source IS NOT NULL
        AND coalesce(CASE mmp WHEN 'appsflyer' THEN appsflyer_id ELSE adid END, '') <> ''
),
ga4_events AS (
    SELECT
        dataset, app_store_id, platform, user_pseudo_id, event_name, event_ts, source_date,
        traffic_source_name, traffic_source_medium, traffic_source_source, project_id, pulled_at, pull_id,
        event_name IN ('first_open', 'first_visit') AS acquisition
    FROM core.firebase_events
    WHERE user_pseudo_id IS NOT NULL AND user_pseudo_id <> ''
        AND coalesce(traffic_source_name, traffic_source_medium, traffic_source_source) IS NOT NULL
),
ga4_acquired AS (
    SELECT DISTINCT dataset, user_pseudo_id FROM ga4_events WHERE acquisition
),
ga4_rows AS (
    SELECT * FROM ga4_events WHERE acquisition
    UNION ALL
    SELECT e.*
    FROM ga4_events AS e
    ANTI JOIN ga4_acquired AS a ON a.dataset = e.dataset AND a.user_pseudo_id = e.user_pseudo_id
    QUALIFY row_number() OVER (
        PARTITION BY e.dataset, e.user_pseudo_id ORDER BY e.event_ts, e.source_date, e.pull_id
    ) = 1
),
ga4_claims AS (
    SELECT
        'ga4_first_user' AS claim_source,
        'ga4' AS provider,
        dataset AS account_id,
        CASE WHEN platform IN ('IOS', 'ANDROID') THEN 'firebase_app_instance_id' ELSE 'ga4_client_id' END
            AS user_id_type,
        user_pseudo_id AS user_key,
        CASE WHEN acquisition THEN md5(concat_ws(
            '|', 'ga4', dataset, user_pseudo_id, event_name, coalesce(CAST(epoch_us(event_ts) AS VARCHAR), ''), ''
        )) END AS episode_id,
        app_store_id AS app_ref,
        CAST(NULL AS VARCHAR) AS platform,
        CAST(NULL AS VARCHAR) AS campaign_id,
        CAST(NULL AS VARCHAR) AS adset_id,
        CAST(NULL AS VARCHAR) AS ad_id,
        CAST(NULL AS VARCHAR) AS keyword_id,
        traffic_source_source AS media_source,
        traffic_source_medium AS medium,
        traffic_source_name AS campaign,
        CAST(NULL AS VARCHAR) AS ad_group,
        CAST(NULL AS VARCHAR) AS ad,
        CAST(NULL AS VARCHAR) AS keyword,
        CAST(NULL AS VARCHAR) AS creative,
        CAST(NULL AS VARCHAR) AS apple_ads_org_id,
        CAST(NULL AS VARCHAR) AS apple_ads_country_or_region,
        CAST(NULL AS VARCHAR) AS claim_type,
        CAST(NULL AS VARCHAR) AS conversion_type,
        CAST(NULL AS VARCHAR) AS supply_placement,
        event_ts AS claimed_at,
        project_id AS project_id,
        pulled_at AS pulled_at,
        pull_id AS pull_id
    FROM ga4_rows
),
all_claims AS (
    SELECT * FROM rc_claims
    UNION ALL BY NAME
    SELECT * FROM mmp_claims
    UNION ALL BY NAME
    SELECT * FROM ga4_claims
)
SELECT
    claim_source,
    provider,
    account_id,
    user_id_type,
    user_key,
    episode_id,
    app_ref,
    platform,
    campaign_id,
    adset_id,
    ad_id,
    keyword_id,
    media_source,
    medium,
    campaign,
    ad_group,
    ad,
    keyword,
    creative,
    apple_ads_org_id,
    apple_ads_country_or_region,
    claim_type,
    conversion_type,
    supply_placement,
    claimed_at,
    project_id,
    pulled_at,
    pull_id
FROM all_claims
-- one claim per key: a line reported twice in one pull keeps the newest pull's copy
QUALIFY row_number() OVER (
    PARTITION BY claim_source, provider, account_id, user_key, episode_id ORDER BY pulled_at DESC, pull_id DESC
) = 1
