-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider customer and attribute key
-- keys: provider, account_id, user_key, key
-- RevenueCat subscriber attributes (reserved $ keys and custom keys) as of the customer's newest complete read
-- (P4.03; per customer since P4.21).
-- Contact details and device or ad identifiers go to personal_value (hashed for agents by default, S-10);
-- every other value, attribution included, to value. Values are untrusted source text (S-08).
WITH reads AS (
    -- every customer each published pull read in full: a attribute row or its marker row (P4.21); an unchanged
    -- pull reads its rows from data_pull_id (V-08)
    SELECT DISTINCT l.account_id, r.customer_id, l.pull_id, l.data_pull_id, l.pulled_at
    FROM raw.published_pulls AS l
    JOIN raw.revenuecat__customer_attributes AS r ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id
    WHERE l.source = 'revenuecat' AND l.stream = 'customer_attributes'
),
latest AS (
    -- replace_scope by account x customer: the customer's newest complete read is its state
    SELECT *
    FROM reads
    QUALIFY row_number() OVER (
        PARTITION BY account_id, customer_id ORDER BY pulled_at DESC, pull_id DESC
    ) = 1
),
lists AS (
    -- every published customer list of the project; an unchanged one reads data_pull_id (V-08)
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'revenuecat' AND stream = 'customers'
),
legacy_reads AS (
    -- a pull right after a customer list without details_read (no other customer_attributes pull in between) is a
    -- full scan from before P4.21: it read every customer in full and wrote no marker rows, so it replaces
    -- the older read of every customer it has no row for (P4 review r1)
    SELECT account_id, pull_id, pulled_at
    FROM (
        SELECT
            e.*,
            lag(e.legacy_list) OVER (PARTITION BY e.account_id ORDER BY e.pulled_at, e.pull_id) AS after_legacy
        FROM (
            SELECT
                n.account_id, n.pull_id, n.pulled_at,
                count(c.customer_id) > 0 AND count(c.details_read) = 0 AS legacy_list, false AS is_read
            FROM lists AS n
            LEFT JOIN raw.revenuecat__customers AS c ON c.account_id = n.account_id AND c.pull_id = n.data_pull_id
            GROUP BY n.account_id, n.pull_id, n.pulled_at
            UNION ALL
            SELECT account_id, pull_id, pulled_at, NULL AS legacy_list, true AS is_read
            FROM raw.published_pulls
            WHERE source = 'revenuecat' AND stream = 'customer_attributes'
        ) AS e
    ) AS ordered
    WHERE is_read AND coalesce(after_legacy, false)
),
current AS (
    -- the customer's newest read, unless a newer legacy full scan has no row for the customer
    SELECT *
    FROM latest AS l
    WHERE NOT EXISTS (
        SELECT 1
        FROM legacy_reads AS f
        WHERE f.account_id = l.account_id
            AND (f.pulled_at > l.pulled_at OR (f.pulled_at = l.pulled_at AND f.pull_id > l.pull_id))
    )
),
listed AS (
    -- a customer that a customer list published after its read no longer has (deleted in RevenueCat, or an
    -- empty project) leaves core; a project without a customer list keeps every read
    SELECT *
    FROM current AS l
    WHERE NOT EXISTS (
        SELECT 1
        FROM lists AS n
        WHERE n.account_id = l.account_id AND n.pulled_at > l.pulled_at
            AND NOT EXISTS (
                SELECT 1
                FROM raw.revenuecat__customers AS c
                WHERE c.account_id = n.account_id AND c.pull_id = n.data_pull_id AND c.customer_id = l.customer_id
            )
    )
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
FROM listed AS l
JOIN raw.revenuecat__customer_attributes AS r
    ON r.account_id = l.account_id AND r.pull_id = l.data_pull_id AND r.customer_id = l.customer_id
LEFT JOIN rc_projects AS p ON p.source = 'revenuecat' AND p.account_id = l.account_id
WHERE r.name IS NOT NULL
