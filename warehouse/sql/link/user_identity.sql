-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per source namespace, account, reported app and pair of ids the source reports together
-- keys: namespace, account_id, app_ref, id_type_a, value_a, ad_value_a, id_type_b, value_b, personal_value_b, ad_value_b
-- Identity links (P7.03, V-07): two ids are linked only when one source reports them on the same record:
--   revenuecat     a customer's app user id with each id attribute ($idfv, $gpsAdId, $appsflyerId, ...)
--   applovin_max   the user-level ad revenue row's User Id, IDFV and IDFA/GAID
--   appsflyer      the raw install or event row's AppsFlyer ID with its Customer User ID and device ids
--   adjust         the raw activity's adid with its device ids
--   ga4            the BigQuery export event's user_pseudo_id with its user_id
--   adapty         the export event's profile_id with its customer_user_id and device ids
-- Side A is the record's first reported id in the source's own order, side B each other id of the record.
-- Values are compared and grouped only as reported: no fuzzy, case-folded or similarity matching, no
-- matching on IP, device model, country or time, and no chaining of links across records or sources.
-- The all-zero advertising id (no tracking consent) is not an identity and links nothing.
-- project_id comes from the source rows' own bindings (U-09); app_id only from an exact store key.
-- Exposure (S-10): a RevenueCat id attribute comes from core.customer_attributes.personal_value, which agents
-- see hashed; its side B stays hashed here (personal_value_b or ad_value_b), never in plain value_b. Side A of
-- a RevenueCat pair is always the app user id: a customer without one has a single id and no pair.
WITH rc_attributes AS (
    SELECT
        'revenuecat' AS namespace, account_id, CAST(NULL AS VARCHAR) AS app_ref, updated_at AS observed_at,
        CAST(timezone('UTC', updated_at) AS DATE) AS source_date, updated_at AS set_at, project_id,
        [
            {'t': 'revenuecat_app_user_id', 'v': user_key},
            {
                't': CASE key
                    WHEN '$idfa' THEN 'idfa'
                    WHEN '$idfv' THEN 'idfv'
                    WHEN '$gpsAdId' THEN 'gaid'
                    WHEN '$androidId' THEN 'android_id'
                    WHEN '$firebaseAppInstanceId' THEN 'firebase_app_instance_id'
                    WHEN '$appsflyerId' THEN 'appsflyer_id'
                    WHEN '$adjustId' THEN 'adjust_adid'
                    WHEN '$tenjinId' THEN 'tenjin_id'
                    WHEN '$kochavaDeviceId' THEN 'kochava_device_id'
                    WHEN '$mparticleId' THEN 'mparticle_id'
                    WHEN '$amplitudeDeviceId' THEN 'amplitude_device_id'
                    WHEN '$amplitudeUserId' THEN 'amplitude_user_id'
                    WHEN '$mixpanelDistinctId' THEN 'mixpanel_distinct_id'
                    WHEN '$onesignalId' THEN 'onesignal_id'
                    WHEN '$onesignalUserId' THEN 'onesignal_user_id'
                    WHEN '$airshipChannelId' THEN 'airship_channel_id'
                    WHEN '$clevertapId' THEN 'clevertap_id'
                    WHEN '$brazeAliasName' THEN 'braze_alias_name'
                    WHEN '$iterableUserId' THEN 'iterable_user_id'
                    WHEN '$posthogUserId' THEN 'posthog_user_id'
                END,
                'v': coalesce(personal_value, value)
            }
        ] AS ids
    FROM core.customer_attributes
    WHERE provider = 'revenuecat'
        AND key IN (
            '$idfa', '$idfv', '$gpsAdId', '$androidId', '$firebaseAppInstanceId', '$appsflyerId', '$adjustId',
            '$tenjinId', '$kochavaDeviceId', '$mparticleId', '$amplitudeDeviceId', '$amplitudeUserId',
            '$mixpanelDistinctId', '$onesignalId', '$onesignalUserId', '$airshipChannelId', '$clevertapId',
            '$brazeAliasName', '$iterableUserId', '$posthogUserId'
        )
),
max_rows AS (
    SELECT
        'applovin_max' AS namespace, account_id, app_id AS app_ref, CAST(NULL AS TIMESTAMPTZ) AS observed_at,
        source_date, CAST(NULL AS TIMESTAMPTZ) AS set_at, project_id,
        [
            {'t': 'max_user_id', 'v': user_id},
            {'t': 'idfv', 'v': idfv},
            {
                't': CASE platform WHEN 'ios' THEN 'idfa' WHEN 'android' THEN 'gaid' ELSE 'amazon_advertising_id' END,
                'v': advertising_id
            }
        ] AS ids
    FROM core.user_ad_revenue
),
mmp_rows AS (
    SELECT mmp, app_id, installed_at AS observed_at, source_date, project_id,
        adid, appsflyer_id, customer_user_id, idfa, idfv, advertising_id, android_id
    FROM core.mmp_installs
    UNION ALL
    SELECT mmp, app_id, event_at AS observed_at, source_date, project_id,
        adid, appsflyer_id, customer_user_id, idfa, idfv, advertising_id, android_id
    FROM core.mmp_events
),
mmp_ids AS (
    SELECT
        mmp AS namespace, app_id AS account_id, app_id AS app_ref, observed_at, source_date,
        CAST(NULL AS TIMESTAMPTZ) AS set_at, project_id,
        [
            CASE mmp
                WHEN 'appsflyer' THEN {'t': 'appsflyer_id', 'v': appsflyer_id}
                ELSE {'t': 'adjust_adid', 'v': adid}
            END,
            {'t': mmp || '_customer_user_id', 'v': customer_user_id},
            {'t': 'idfa', 'v': idfa},
            {'t': 'idfv', 'v': idfv},
            {'t': 'gaid', 'v': advertising_id},
            {'t': 'android_id', 'v': android_id}
        ] AS ids
    FROM mmp_rows
),
ga4_ids AS (
    SELECT
        'ga4' AS namespace, dataset AS account_id, app_store_id AS app_ref, event_ts AS observed_at,
        source_date, CAST(NULL AS TIMESTAMPTZ) AS set_at, project_id,
        [
            -- on app streams GA4's user_pseudo_id is the Firebase app instance id
            {
                't': CASE WHEN platform IN ('IOS', 'ANDROID') THEN 'firebase_app_instance_id' ELSE 'ga4_client_id' END,
                'v': user_pseudo_id
            },
            {'t': 'ga4_user_id', 'v': user_id}
        ] AS ids
    FROM core.firebase_events
    WHERE user_id IS NOT NULL
),
adapty_apps AS (
    SELECT
        selector_value AS account_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE source = 'adapty' AND selector_type = 'adapty_app'
    GROUP BY selector_value
),
adapty_ids AS (
    SELECT
        'adapty' AS namespace, e.account_id, CAST(NULL AS VARCHAR) AS app_ref, e.event_datetime AS observed_at,
        e.source_date, CAST(NULL AS TIMESTAMPTZ) AS set_at, b.project_id,
        [
            {'t': 'adapty_profile_id', 'v': e.profile_id},
            {'t': 'adapty_customer_user_id', 'v': e.customer_user_id},
            {'t': 'idfa', 'v': e.idfa},
            {'t': 'idfv', 'v': e.idfv},
            {'t': 'gaid', 'v': e.advertising_id},
            {'t': 'android_id', 'v': e.android_id}
        ] AS ids
    FROM raw.adapty__events AS e
    LEFT JOIN adapty_apps AS b ON b.account_id = e.account_id
),
records AS (
    SELECT * FROM rc_attributes
    UNION ALL BY NAME
    SELECT * FROM max_rows
    UNION ALL BY NAME
    SELECT * FROM mmp_ids
    UNION ALL BY NAME
    SELECT * FROM ga4_ids
    UNION ALL BY NAME
    SELECT * FROM adapty_ids
),
reported AS (
    -- the ids each record actually carries, in the source's own order
    SELECT
        namespace, account_id, app_ref, observed_at, source_date, set_at, project_id,
        list_filter(
            ids,
            lambda x: x.t IS NOT NULL AND x.v IS NOT NULL AND x.v <> ''
                AND x.v <> '00000000-0000-0000-0000-000000000000'
        ) AS ids
    FROM records
),
pairs AS (
    SELECT
        namespace, account_id, app_ref, observed_at, source_date, set_at, project_id,
        ids[1] AS a, unnest(ids[2:]) AS b
    FROM reported
    WHERE len(ids) >= 2
),
links AS (
    SELECT
        namespace, account_id, app_ref, a.t AS id_type_a, a.v AS id_a, b.t AS id_type_b, b.v AS id_b,
        min(observed_at) AS first_observed_at,
        max(observed_at) AS last_observed_at,
        min(source_date) AS first_source_date,
        max(source_date) AS last_source_date,
        max(set_at) AS set_at,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM pairs
    GROUP BY namespace, account_id, app_ref, a.t, a.v, b.t, b.v
),
app_keys AS (
    -- the store keys a source reports as its app: bundle ID, package name, Apple ID, AppsFlyer's id<Apple ID>
    SELECT app_id, project_id, bundle_id AS store_key FROM core.apps WHERE bundle_id IS NOT NULL
    UNION
    SELECT app_id, project_id, package_name FROM core.apps WHERE package_name IS NOT NULL
    UNION
    SELECT app_id, project_id, apple_adam_id FROM core.apps WHERE apple_adam_id IS NOT NULL
    UNION
    SELECT app_id, project_id, 'id' || apple_adam_id FROM core.apps WHERE apple_adam_id IS NOT NULL
),
apps AS (
    SELECT
        project_id, store_key,
        CASE WHEN min(app_id) = max(app_id) THEN min(app_id) END AS app_id
    FROM app_keys
    GROUP BY project_id, store_key
)
SELECT
    l.namespace AS namespace,
    l.account_id AS account_id,
    l.app_ref AS app_ref,
    a.app_id AS app_id,
    l.id_type_a AS id_type_a,
    CASE WHEN l.id_type_a NOT IN ('idfa', 'idfv', 'gaid', 'android_id', 'amazon_advertising_id') THEN l.id_a END
        AS value_a,
    CASE WHEN l.id_type_a IN ('idfa', 'idfv', 'gaid', 'android_id', 'amazon_advertising_id') THEN l.id_a END
        AS ad_value_a,
    l.id_type_b AS id_type_b,
    CASE WHEN l.id_type_b NOT IN ('idfa', 'idfv', 'gaid', 'android_id', 'amazon_advertising_id')
        AND l.namespace <> 'revenuecat' THEN l.id_b END AS value_b,
    CASE WHEN l.id_type_b NOT IN ('idfa', 'idfv', 'gaid', 'android_id', 'amazon_advertising_id')
        AND l.namespace = 'revenuecat' THEN l.id_b END AS personal_value_b,
    CASE WHEN l.id_type_b IN ('idfa', 'idfv', 'gaid', 'android_id', 'amazon_advertising_id') THEN l.id_b END
        AS ad_value_b,
    l.first_observed_at AS first_observed_at,
    l.last_observed_at AS last_observed_at,
    l.first_source_date AS first_source_date,
    l.last_source_date AS last_source_date,
    l.set_at AS set_at,
    l.project_id AS project_id
FROM links AS l
LEFT JOIN apps AS a ON a.project_id = l.project_id AND a.store_key = l.app_ref
