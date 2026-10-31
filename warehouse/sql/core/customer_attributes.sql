-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider customer and attribute key
-- keys: provider, account_id, user_key, key
-- RevenueCat subscriber attributes (reserved $ keys and custom keys) as of the newest complete scan (P4.03).
-- Contact details and device or ad identifiers go to personal_value (hashed for agents by default, S-10);
-- every other value, attribution included, to value. Values are untrusted source text (S-08).
WITH latest AS (
    -- the newest published scan of each RevenueCat project; an unchanged scan reads its rows from
    -- data_pull_id (V-08), an empty one leaves the project without rows (V-02)
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'revenuecat' AND stream = 'customer_attributes'
    QUALIFY row_number() OVER (PARTITION BY account_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
rc_projects AS (
    SELECT
        source,
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'rc_project'
    GROUP BY source, selector_value
)
SELECT
    'revenuecat' AS provider,
    l.account_id AS account_id,
    r.customer_id AS user_key,
    r.name AS key,
    CASE WHEN r.name IN ('$email', '$displayName', '$phoneNumber', '$ip', '$idfa', '$idfv', '$gpsAdId', '$androidId', '$fcmTokens', '$apnsTokens', '$firebaseAppInstanceId', '$appsflyerId', '$adjustId', '$mparticleId', '$amplitudeDeviceId', '$amplitudeUserId', '$mixpanelDistinctId', '$onesignalId', '$onesignalUserId', '$airshipChannelId', '$clevertapId', '$kochavaDeviceId', '$brazeAliasName', '$iterableUserId', '$tenjinId', '$posthogUserId') THEN NULL ELSE r.value END AS value,
    CASE WHEN r.name IN ('$email', '$displayName', '$phoneNumber', '$ip', '$idfa', '$idfv', '$gpsAdId', '$androidId', '$fcmTokens', '$apnsTokens', '$firebaseAppInstanceId', '$appsflyerId', '$adjustId', '$mparticleId', '$amplitudeDeviceId', '$amplitudeUserId', '$mixpanelDistinctId', '$onesignalId', '$onesignalUserId', '$airshipChannelId', '$clevertapId', '$kochavaDeviceId', '$brazeAliasName', '$iterableUserId', '$tenjinId', '$posthogUserId') THEN r.value END AS personal_value,
    r.updated_at AS updated_at,

    p.project_id AS project_id,
    l.pulled_at AS pulled_at,
    l.pull_id AS pull_id
FROM latest AS l
JOIN raw.revenuecat__customer_attributes AS r ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id
LEFT JOIN rc_projects AS p ON p.source = 'revenuecat' AND p.account_id = l.account_id
