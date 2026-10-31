-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store review (its newest observation)
-- keys: source, account_id, review_id
-- Store reviews as the store reports them (C-04 App Store Connect customer reviews). The stream is
-- keyed_upsert on the review id: a later pull that reads a review again (the monthly full re-read) brings
-- its newer reply, and the newest pull wins. Title, body and reply are untrusted free text (S-08); the
-- reviewer's nickname is hashed for agents by default. project_id comes from the store_app binding (U-09).
WITH pulls AS (
    -- every published reviews pull; an unchanged pull ranks with its own time, its rows are data_pull_id's
    SELECT account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE source = 'app_store_connect' AND stream = 'customer_reviews'
),
observed AS (
    SELECT
        r.account_id, r.review_id, r.app_id, r.rating, r.title, r.body, r.reviewer_nickname, r.territory,
        r.created_at, r.response_body, r.response_last_modified_at, r.response_state,
        p.pulled_at, p.pull_id
    FROM pulls AS p
    JOIN raw.app_store_connect__customer_reviews AS r
        ON r.account_id = p.account_id AND r.pull_id = p.data_pull_id
    QUALIFY row_number() OVER (
        PARTITION BY r.account_id, r.review_id ORDER BY p.pulled_at DESC, p.pull_id DESC
    ) = 1
),
app_projects AS (
    SELECT
        source,
        selector_value AS app_ref,
        CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id
    FROM core.project_bindings
    WHERE selector_type = 'store_app'
    GROUP BY source, selector_value
)
SELECT
    'app_store_connect' AS source,
    o.account_id AS account_id,
    o.review_id AS review_id,
    o.app_id AS store_app_ref,
    o.rating AS rating,
    o.title AS title,
    o.body AS body,
    o.reviewer_nickname AS reviewer_nickname,
    o.territory AS territory,
    CAST(NULL AS VARCHAR) AS app_version,
    o.created_at AS created_at,
    o.response_body AS reply_body,
    o.response_last_modified_at AS reply_updated_at,
    o.response_state AS reply_state,
    p.project_id AS project_id,
    o.pulled_at AS pulled_at,
    o.pull_id AS pull_id
FROM observed AS o
LEFT JOIN app_projects AS p ON p.source = 'app_store_connect' AND p.app_ref = o.app_id
