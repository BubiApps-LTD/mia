-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per ad platform campaign with a campaign binding
-- keys: platform, campaign_id
-- Minimal campaign -> project link (P1.08, U-09). Fact models join it on (platform, campaign_id) to derive
-- project_id; raw data never carries it. A manual binding overrides automatic ones; a campaign bound to
-- more than one project after that has no project (status 'conflict') and so never mixes into either.
-- app_id stays NULL until the app registry links campaigns to apps (P7.01).
WITH campaign_bindings AS (
    SELECT
        source AS platform,
        selector_value AS campaign_id,
        project_id,
        method,
        CASE WHEN method = 'manual' THEN 0 ELSE 1 END AS method_rank
    FROM core.project_bindings
    WHERE selector_type = 'campaign'
),
preferred AS (
    SELECT platform, campaign_id, project_id, method
    FROM campaign_bindings
    QUALIFY method_rank = min(method_rank) OVER (PARTITION BY platform, campaign_id)
)
SELECT
    platform,
    campaign_id,
    CAST(NULL AS VARCHAR) AS app_id,
    CASE WHEN min(project_id) = max(project_id) THEN min(project_id) END AS project_id,
    min(method) AS method,
    CASE WHEN min(project_id) = max(project_id) THEN 'assigned' ELSE 'conflict' END AS status
FROM preferred
GROUP BY platform, campaign_id
