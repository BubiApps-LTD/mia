-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per claim source, provider customer
-- keys: claim_source, provider, account_id, user_key
-- Attribution claims as the sources report them; MIA does not arbitrate between claims (link layer).
-- P4.03 builds the RevenueCat claim (claim_source revenuecat_attr): one row per customer with at least one
-- attribution attribute, the attribute values side by side as reported. Platform IDs are only those the
-- source reports itself (V-07): Apple Ads campaign, ad group, keyword and ad ids make platform apple_ads;
-- $campaign, $adGroup, $ad, $keyword and $creative stay as reported text (names or ids, by integration).
-- Acquisition episodes and the other claim sources join in P7.04.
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
)
SELECT
    'revenuecat_attr' AS claim_source,
    provider AS provider,
    account_id AS account_id,
    user_key AS user_key,
    CASE
        WHEN coalesce(apple_ads_campaign_id, apple_ads_ad_group_id, apple_ads_keyword_id, apple_ads_ad_id)
            IS NOT NULL THEN 'apple_ads'
    END AS platform,
    apple_ads_campaign_id AS campaign_id,
    apple_ads_ad_group_id AS adset_id,
    apple_ads_ad_id AS ad_id,
    apple_ads_keyword_id AS keyword_id,
    media_source AS media_source,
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
