-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per provider customer, linked app user id, relation and evidence source
-- keys: provider, account_id, user_key, alias_key, relation, evidence_source
-- Which app user ids a revenue provider itself says belong together (P7.03, V-07). Only links the provider
-- reports are listed, each with its evidence and observation range; nothing is inferred from names,
-- devices, times or similar values, and links are not chained into larger groups here.
-- RevenueCat reports them in three places:
--   webhook events: original_app_user_id with app_user_id and every id of the event's aliases list
--     (relation alias); a TRANSFER event's transferred_from ids with its transferred_to ids (relation transfer)
--   export transactions: rc_original_app_user_id with rc_last_seen_app_user_id_alias (relation alias)
--   the REST scan: a subscription found under one customer that another customer originally bought
--     (relation original_purchaser: the source does not say whether by alias merge or transfer)
-- project_id comes from the rc_project binding (U-09).
WITH webhook AS (
    SELECT *
    FROM raw.revenuecat__webhook_events
    WHERE event_type <> 'TEST'
),
webhook_aliases AS (
    SELECT
        account_id, original_app_user_id AS user_key, app_user_id AS alias_key, 'alias' AS relation,
        'revenuecat_webhook' AS evidence_source, event_id AS evidence_ref, occurred_at AS seen_at
    FROM webhook
    UNION ALL
    SELECT
        account_id, original_app_user_id AS user_key, unnest(aliases) AS alias_key, 'alias' AS relation,
        'revenuecat_webhook' AS evidence_source, event_id AS evidence_ref, occurred_at AS seen_at
    FROM webhook
),
transfers AS (
    -- RevenueCat moves the purchases of the transferred_from ids to the transferred_to ids
    SELECT
        t.account_id, t.alias_key AS user_key, unnest(t.transferred_from) AS alias_key, 'transfer' AS relation,
        'revenuecat_webhook' AS evidence_source, t.event_id AS evidence_ref, t.occurred_at AS seen_at
    FROM (
        SELECT account_id, event_id, occurred_at, transferred_from, unnest(transferred_to) AS alias_key
        FROM webhook
        WHERE event_type = 'TRANSFER'
    ) AS t
),
export_aliases AS (
    SELECT
        account_id, rc_original_app_user_id AS user_key, rc_last_seen_app_user_id_alias AS alias_key,
        'alias' AS relation, 'revenuecat_export' AS evidence_source, store_transaction_id AS evidence_ref,
        coalesce(updated_at, purchased_at) AS seen_at
    FROM core.transactions
    WHERE provider = 'revenuecat' AND observation_source = 'export'
),
scan_purchasers AS (
    SELECT
        account_id, user_key, original_user_key AS alias_key, 'original_purchaser' AS relation,
        'revenuecat_rest_subscription' AS evidence_source, subscription_id AS evidence_ref, starts_at AS seen_at
    FROM core.subscriptions
    WHERE provider = 'revenuecat'
),
reported AS (
    SELECT * FROM webhook_aliases
    UNION ALL
    SELECT * FROM transfers
    UNION ALL
    SELECT * FROM export_aliases
    UNION ALL
    SELECT * FROM scan_purchasers
),
links AS (
    -- a link between two different reported ids; an id equal to the customer's own is no alias
    SELECT
        account_id, user_key, alias_key, relation, evidence_source,
        min(evidence_ref) AS evidence_ref,
        min(seen_at) AS first_seen_at,
        max(seen_at) AS last_seen_at
    FROM reported
    WHERE user_key IS NOT NULL AND user_key <> '' AND alias_key IS NOT NULL AND alias_key <> ''
        AND alias_key <> user_key
    GROUP BY account_id, user_key, alias_key, relation, evidence_source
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
    l.user_key AS user_key,
    l.alias_key AS alias_key,
    l.relation AS relation,
    CASE WHEN l.relation = 'alias' THEN l.user_key END AS merged_into,
    l.evidence_source AS evidence_source,
    l.evidence_ref AS evidence_ref,
    l.first_seen_at AS first_seen_at,
    l.last_seen_at AS last_seen_at,
    p.project_id AS project_id
FROM links AS l
LEFT JOIN rc_projects AS p ON p.source = 'revenuecat' AND p.account_id = l.account_id
