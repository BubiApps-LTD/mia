-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per Apple Ads targeting keyword, its newest snapshot
-- keys: account_id, keyword_id
-- Apple Ads keywords (C-10, P4.12; keyed_upsert by pull time): text, match type, status and bid as Apple
-- reports them, the bid an amount in its currency. project_id comes from the keyword's campaign binding
-- (link.campaign_app, U-09).
WITH newest AS (
    SELECT *
    FROM raw.apple_ads__keywords
    QUALIFY row_number() OVER (PARTITION BY account_id, keyword_id ORDER BY pulled_at DESC, pull_id DESC) = 1
)
SELECT
    n.account_id AS account_id,
    n.keyword_id AS keyword_id,
    n.adgroup_id AS adgroup_id,
    n.campaign_id AS campaign_id,
    n.text AS text,
    n.match_type AS match_type,
    n.status AS status,
    n.bid AS bid,
    n.currency AS currency,
    n.deleted AS deleted,
    n.modified_at AS modified_at,
    l.project_id AS project_id,
    n.pulled_at AS pulled_at,
    n.pull_id AS pull_id
FROM newest AS n
LEFT JOIN link.campaign_app AS l ON l.platform = n.source AND l.campaign_id = n.campaign_id
