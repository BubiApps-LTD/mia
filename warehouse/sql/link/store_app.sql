-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store app a store connection reported or a store_app binding names
-- keys: source, store_app_ref
-- Store app -> app -> project link (P7.02; U-09, V-07). The stores' own app keys are the discovery: the
-- App Store Connect team app list (raw.app_store_connect__apps: Apple ID, bundle ID, name) and every store
-- app the store reports carry (App Store Connect Apple ID, Google Play package name). A store app is matched
-- to a registered app (core.apps) only by exact equality of a key the store itself reports: the Apple ID
-- with apple_adam_id or the reported bundle ID with bundle_id of an iOS app, the package name with
-- package_name of an Android app. No name, case-folded or fuzzy matching (V-07).
-- A match alone assigns nothing: it is a candidate the user confirms in the panel (Unassigned), which writes
-- a store_app binding. Only a binding gives the project; picking an app through a store connection binds it
-- right away. A store app bound to several projects is a conflict and belongs to none.
WITH latest_lists AS (
    -- the newest published app list of each team; an unchanged list reads data_pull_id (V-08)
    SELECT account_id, data_pull_id
    FROM raw.published_pulls
    WHERE source = 'app_store_connect' AND stream = 'apps'
    QUALIFY row_number() OVER (PARTITION BY account_id ORDER BY pulled_at DESC, pull_id DESC) = 1
),
listed AS (
    SELECT
        'app_store_connect' AS source,
        min(a.account_id) AS account_id,
        a.app_id AS store_app_ref,
        min(a.bundle_id) AS bundle_id,
        min(a.name) AS name
    FROM latest_lists AS l
    JOIN raw.app_store_connect__apps AS a ON a.account_id = l.account_id AND a.pull_id = l.data_pull_id
    GROUP BY a.app_id
),
reported AS (
    -- every store app the store reports carry, with the account that reported it
    SELECT DISTINCT source, account_id, store_app_ref FROM core.store_installs_daily
    UNION
    SELECT DISTINCT source, account_id, store_app_ref FROM core.store_engagement_daily
    UNION
    SELECT DISTINCT source, account_id, store_app_ref FROM core.store_sales
    UNION
    SELECT DISTINCT source, account_id, store_app_ref FROM core.store_reviews
    UNION
    SELECT DISTINCT source, account_id, store_app_ref FROM core.store_vitals_daily
),
reported_apps AS (
    SELECT source, store_app_ref, min(account_id) AS account_id
    FROM reported
    WHERE store_app_ref IS NOT NULL
    GROUP BY source, store_app_ref
),
bindings AS (
    SELECT source, selector_value AS store_app_ref, project_id, method
    FROM core.project_bindings
    WHERE selector_type = 'store_app'
),
store_apps AS (
    SELECT source, store_app_ref FROM listed
    UNION
    SELECT source, store_app_ref FROM reported_apps
    UNION
    SELECT source, store_app_ref FROM bindings
),
described AS (
    SELECT
        s.source,
        s.store_app_ref,
        coalesce(l.account_id, r.account_id) AS account_id,
        CASE WHEN s.source = 'app_store_connect' THEN 'adam_id' WHEN s.source = 'google_play' THEN 'package_name'
            END AS store_key_type,
        l.bundle_id,
        l.name
    FROM store_apps AS s
    LEFT JOIN listed AS l ON l.source = s.source AND l.store_app_ref = s.store_app_ref
    LEFT JOIN reported_apps AS r ON r.source = s.source AND r.store_app_ref = s.store_app_ref
),
registry AS (
    SELECT 'adam_id' AS key_type, apple_adam_id AS store_key, app_id, project_id
    FROM core.apps WHERE platform = 'ios' AND apple_adam_id IS NOT NULL
    UNION ALL
    SELECT 'bundle_id', bundle_id, app_id, project_id FROM core.apps WHERE platform = 'ios' AND bundle_id IS NOT NULL
    UNION ALL
    SELECT 'package_name', package_name, app_id, project_id
    FROM core.apps WHERE platform = 'android' AND package_name IS NOT NULL
),
matches AS (
    -- exact equality of a key the store reports only (V-07): no case folding, no name or fuzzy matching
    SELECT d.source, d.store_app_ref, g.app_id, g.project_id
    FROM described AS d
    JOIN registry AS g ON g.key_type = d.store_key_type AND g.store_key = d.store_app_ref
    UNION
    SELECT d.source, d.store_app_ref, g.app_id, g.project_id
    FROM described AS d
    JOIN registry AS g ON g.key_type = 'bundle_id' AND g.store_key = d.bundle_id
    WHERE d.source = 'app_store_connect'
),
matched AS (
    SELECT
        source,
        store_app_ref,
        count(DISTINCT app_id) AS app_count,
        CASE WHEN count(DISTINCT app_id) = 1 THEN min(app_id) END AS app_id,
        CASE WHEN count(DISTINCT app_id) = 1 THEN min(project_id) END AS project_id
    FROM matches
    GROUP BY source, store_app_ref
),
bound AS (
    SELECT
        source,
        store_app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id,
        CASE WHEN min(project_id) = max(project_id) THEN min(method) END AS method,
        min(project_id) <> max(project_id) AS conflict
    FROM bindings
    GROUP BY source, store_app_ref
)
SELECT
    d.source,
    d.store_app_ref,
    d.account_id,
    d.store_key_type,
    d.bundle_id,
    d.name,
    m.app_id AS matched_app_id,
    CASE WHEN b.project_id IS NOT NULL AND m.project_id = b.project_id THEN m.app_id END AS app_id,
    b.project_id,
    b.method,
    CASE
        WHEN b.conflict THEN 'conflict'
        WHEN b.project_id IS NOT NULL THEN 'confirmed'
        WHEN m.app_id IS NOT NULL THEN 'candidate'
        WHEN m.app_count > 1 THEN 'ambiguous'
        ELSE 'unmatched'
    END AS status
FROM described AS d
LEFT JOIN matched AS m ON m.source = d.source AND m.store_app_ref = d.store_app_ref
LEFT JOIN bound AS b ON b.source = d.source AND b.store_app_ref = d.store_app_ref
