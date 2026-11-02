-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per acquisition event a source reports for one of its users (install, reinstall, re-attribution, first open)
-- keys: episode_id
-- Acquisition episodes (P7.04): the install, reinstall and re-engagement events the sources report themselves.
--   appsflyer  every line of the raw installs and organic installs reports (core.mmp_installs), user = AppsFlyer ID
--   adjust     every install, reinstall and reattribution line of the cloud storage upload, user = adid
--   ga4        every first_open (app stream) or first_visit (web stream) event of the BigQuery export,
--              user = user_pseudo_id (the Firebase app instance id on app streams)
-- Times, conversion type, retargeting and primary attribution flags and the re-engagement window are as
-- reported; MIA builds no episode from a guess and joins nothing across sources (V-07). Attribution claims
-- carry the episode_id of the event they attribute, so a user's revenue is not repeated once per claim.
-- episode_id is a deterministic hash of the reporting source, account, user and the event's reported times.
-- project_id comes from the source rows' own bindings (U-09); app_id only from an exact store key.
WITH mmp AS (
    SELECT
        mmp AS episode_source,
        app_id AS account_id,
        app_id AS app_ref,
        CASE mmp WHEN 'appsflyer' THEN 'appsflyer_id' ELSE 'adjust_adid' END AS user_id_type,
        CASE mmp WHEN 'appsflyer' THEN appsflyer_id ELSE adid END AS user_key,
        conversion_type,
        installed_at AS install_at,
        touch_at,
        touch_type,
        is_retargeting,
        is_primary_attribution,
        reengagement_window,
        source_date,
        source_tz,
        project_id,
        pulled_at,
        pull_id
    FROM core.mmp_installs
),
ga4 AS (
    SELECT
        'ga4' AS episode_source,
        dataset AS account_id,
        app_store_id AS app_ref,
        CASE WHEN platform IN ('IOS', 'ANDROID') THEN 'firebase_app_instance_id' ELSE 'ga4_client_id' END
            AS user_id_type,
        user_pseudo_id AS user_key,
        event_name AS conversion_type,
        event_ts AS install_at,
        CAST(NULL AS TIMESTAMPTZ) AS touch_at,
        CAST(NULL AS VARCHAR) AS touch_type,
        CAST(NULL AS BOOLEAN) AS is_retargeting,
        CAST(NULL AS BOOLEAN) AS is_primary_attribution,
        CAST(NULL AS VARCHAR) AS reengagement_window,
        source_date,
        source_tz,
        project_id,
        pulled_at,
        pull_id
    FROM core.firebase_events
    WHERE event_name IN ('first_open', 'first_visit')
),
episodes AS (
    SELECT
        md5(concat_ws(
            '|', episode_source, account_id, user_key, coalesce(conversion_type, ''),
            coalesce(CAST(epoch_us(install_at) AS VARCHAR), ''),
            coalesce(CAST(epoch_us(touch_at) AS VARCHAR), '')
        )) AS episode_id,
        *
    FROM (
        SELECT * FROM mmp
        UNION ALL BY NAME
        SELECT * FROM ga4
    )
    WHERE user_key IS NOT NULL AND user_key <> ''
),
deduplicated AS (
    -- a source can report one event on two lines of one pull; the newest pull's line is kept
    SELECT *
    FROM episodes
    QUALIFY row_number() OVER (
        PARTITION BY episode_id ORDER BY pulled_at DESC, pull_id DESC, source_date DESC
    ) = 1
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
    e.episode_id AS episode_id,
    e.episode_source AS episode_source,
    e.account_id AS account_id,
    e.app_ref AS app_ref,
    a.app_id AS app_id,
    e.user_id_type AS user_id_type,
    e.user_key AS user_key,
    e.conversion_type AS conversion_type,
    e.install_at AS install_at,
    e.touch_at AS touch_at,
    e.touch_type AS touch_type,
    e.is_retargeting AS is_retargeting,
    e.is_primary_attribution AS is_primary_attribution,
    e.reengagement_window AS reengagement_window,
    e.source_date AS source_date,
    e.source_tz AS source_tz,
    e.project_id AS project_id,
    e.pulled_at AS pulled_at,
    e.pull_id AS pull_id
FROM deduplicated AS e
LEFT JOIN apps AS a ON a.project_id = e.project_id AND a.store_key = e.app_ref
