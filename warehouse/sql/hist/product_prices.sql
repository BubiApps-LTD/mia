-- SPDX-License-Identifier: AGPL-3.0-only
-- grain: one row per store product price entry and version as MIA observed it
-- keys: source, account_id, store_app_ref, product_id, base_plan_id, purchase_option_id, offer_id, offer_phase, country, country_reported, source_start_date, valid_from
-- Store price history (P7.05, SCD2): App Store Connect price schedules of in-app purchases and subscriptions
-- (app_store_connect/price_schedules, pulled since P7.11, App Manager role) and Google Play base plan, offer
-- phase and one-time product purchase option regional prices (google_play/base_plan_prices, pulled since
-- P7.12). A Play offer phase keeps how Google states its price (phase_pricing: price, absolute_discount,
-- relative_discount or free); no price is derived from a discount (U-01). App Store Connect introductory
-- offers (P14.28: free trial, pay-as-you-go, pay-up-front) are one-phase offer rows (offer_phase 0) of
-- the same snapshot; promotional offers, offer codes and win-back offers are not pulled.
-- Every published pull is a full snapshot of the account. A price entry (store app, product, base plan,
-- purchase option, offer, offer phase, country, the store's own start date) has a version per run of
-- snapshots with the same content:
-- valid_from is the pulled_at of the first snapshot that showed it, valid_to the pulled_at of the first
-- snapshot that showed something else or no entry, 'infinity' while current. The store's own schedule
-- dates stay in source_start_date/source_end_date; effective_end_date adds the start of the next scheduled
-- entry when the store gives no end (P15.22), so a newly scheduled price closes the previous entry's open
-- version. An unchanged snapshot reads its rows from data_pull_id
-- (V-08). project_id comes from the store_app binding (link.store_app, U-09). Prices are the store's own
-- amounts in their currency (V-04); nothing is converted or computed (U-01).
WITH pulls AS (
    SELECT source, stream, account_id, pull_id, data_pull_id, pulled_at
    FROM raw.published_pulls
    WHERE
        (source = 'app_store_connect' AND stream = 'price_schedules')
        OR (source = 'google_play' AND stream = 'base_plan_prices')
),
entries AS (
    -- an App Store introductory offer (offer_id set, P14.28) is a one-phase offer: Apple's duration enum
    -- is written as the ISO 8601 period it names; an enum value not listed here stays as Apple states it
    SELECT
        source, 'price_schedules' AS stream, account_id, pull_id, app_id AS store_app_ref, product_id,
        product_kind, CAST(NULL AS VARCHAR) AS base_plan_id, offer_id,
        territory AS country_reported, price_point_id, CAST(customer_price AS DECIMAL(38, 9)) AS price,
        CAST(proceeds AS DECIMAL(38, 9)) AS proceeds, currency, start_date AS source_start_date,
        end_date AS source_end_date, manual, CAST(NULL AS VARCHAR) AS state,
        CAST(NULL AS VARCHAR) AS purchase_option_id,
        CAST(CASE WHEN offer_id IS NOT NULL THEN 0 END AS BIGINT) AS offer_phase,
        CASE offer_duration
            WHEN 'THREE_DAYS' THEN 'P3D'
            WHEN 'ONE_WEEK' THEN 'P1W'
            WHEN 'TWO_WEEKS' THEN 'P2W'
            WHEN 'ONE_MONTH' THEN 'P1M'
            WHEN 'TWO_MONTHS' THEN 'P2M'
            WHEN 'THREE_MONTHS' THEN 'P3M'
            WHEN 'SIX_MONTHS' THEN 'P6M'
            WHEN 'ONE_YEAR' THEN 'P1Y'
            ELSE offer_duration
        END AS phase_duration,
        CAST(offer_periods AS BIGINT) AS phase_recurrence_count,
        CASE
            WHEN offer_id IS NULL THEN NULL
            WHEN offer_mode = 'FREE_TRIAL' THEN 'free'
            WHEN offer_mode IN ('PAY_AS_YOU_GO', 'PAY_UP_FRONT') THEN 'price'
        END AS phase_pricing,
        CAST(NULL AS DECIMAL(38, 9)) AS absolute_discount,
        CAST(NULL AS DECIMAL(38, 9)) AS relative_discount
    FROM raw.app_store_connect__price_schedules
    UNION ALL BY NAME
    SELECT
        source, 'base_plan_prices' AS stream, account_id, pull_id, package_name AS store_app_ref, product_id,
        coalesce(product_kind, CASE WHEN base_plan_id IS NULL THEN 'one_time' ELSE 'subscription' END)
            AS product_kind,
        base_plan_id, offer_id, region_code AS country_reported, CAST(NULL AS VARCHAR) AS price_point_id,
        CAST(price AS DECIMAL(38, 9)) AS price, CAST(NULL AS DECIMAL(38, 9)) AS proceeds, currency,
        CAST(NULL AS DATE) AS source_start_date, CAST(NULL AS DATE) AS source_end_date,
        CAST(NULL AS BOOLEAN) AS manual, state, purchase_option_id, offer_phase, phase_duration,
        phase_recurrence_count, phase_pricing, CAST(absolute_discount AS DECIMAL(38, 9)) AS absolute_discount,
        CAST(relative_discount AS DECIMAL(38, 9)) AS relative_discount
    FROM raw.google_play__base_plan_prices
),
coded AS (
    -- P15.23: country is ISO 3166-1 alpha-2 everywhere. Apple names territories by alpha-3 (XKS for Kosovo),
    -- turned into alpha-2 by exact lookup in link.country_codes (V-07); a code missing there gives NULL and
    -- is never guessed. Play region codes are alpha-2 already. country_reported keeps the store's own code.
    SELECT
        e.*,
        CASE WHEN e.source = 'app_store_connect' THEN c.alpha2 ELSE e.country_reported END AS country
    FROM entries AS e
    LEFT JOIN link.country_codes AS c ON e.source = 'app_store_connect' AND c.alpha3 = e.country_reported
),
dated AS (
    -- P15.22 (ADR-0056): Apple lists every scheduled entry of a territory, past ones included, each with only
    -- a start date; an entry ends where the store says, else where the next scheduled entry of the same
    -- product, territory and offer in the same snapshot starts (an entry without a start date is the
    -- original price, first in order). store_product_ref is RevenueCat's store identifier of the product:
    -- '<productId>:<basePlanId>' for a Play subscription base plan and its offer phases, else product_id.
    SELECT
        *,
        coalesce(source_end_date, lead(source_start_date) OVER (
            PARTITION BY source, account_id, pull_id, store_app_ref, product_id, base_plan_id,
                purchase_option_id, offer_id, offer_phase, country_reported
            ORDER BY source_start_date ASC NULLS FIRST
        )) AS effective_end_date,
        CASE
            WHEN source = 'google_play' AND base_plan_id IS NOT NULL THEN product_id || ':' || base_plan_id
            ELSE product_id
        END AS store_product_ref
    FROM coded
),
keyed AS (
    SELECT
        *,
        md5(to_json(struct_pack(
            store_app_ref, product_id, base_plan_id, purchase_option_id, offer_id, offer_phase, country,
            country_reported, source_start_date
        ))::VARCHAR) AS unit_key,
        md5(to_json(struct_pack(
            product_kind, price_point_id, price, proceeds, currency, source_end_date, effective_end_date,
            manual, state, phase_duration, phase_recurrence_count, phase_pricing, absolute_discount,
            relative_discount
        ))::VARCHAR) AS content
    FROM dated
),
units AS (
    SELECT DISTINCT source, stream, account_id, unit_key FROM keyed
),
observed AS (
    -- every snapshot of the account, with the entry's content in it ('' when the snapshot lacks it)
    SELECT
        p.source, p.stream, p.account_id, u.unit_key, p.pull_id, p.data_pull_id, p.pulled_at,
        coalesce((
            SELECT min(k.content)
            FROM keyed AS k
            WHERE k.source = p.source AND k.stream = p.stream AND k.account_id = p.account_id
                AND k.pull_id = p.data_pull_id AND k.unit_key = u.unit_key
        ), '') AS content
    FROM pulls AS p
    JOIN units AS u ON u.source = p.source AND u.stream = p.stream AND u.account_id = p.account_id
),
islands AS (
    SELECT
        *,
        sum(is_start) OVER (
            PARTITION BY source, stream, account_id, unit_key ORDER BY pulled_at, pull_id
            ROWS UNBOUNDED PRECEDING
        ) AS island
    FROM (
        SELECT
            *,
            CASE WHEN content IS DISTINCT FROM lag(content) OVER (
                PARTITION BY source, stream, account_id, unit_key ORDER BY pulled_at, pull_id
            ) THEN 1 ELSE 0 END AS is_start
        FROM observed
    )
),
versions AS (
    SELECT
        source, stream, account_id, unit_key, island, content,
        arg_min(data_pull_id, pulled_at) AS data_pull_id,
        arg_min(pull_id, pulled_at) AS first_pull_id,
        min(pulled_at) AS valid_from
    FROM islands
    GROUP BY source, stream, account_id, unit_key, island, content
),
bounded AS (
    SELECT
        *,
        coalesce(
            lead(valid_from) OVER (PARTITION BY source, stream, account_id, unit_key ORDER BY island),
            CAST('infinity' AS TIMESTAMPTZ)
        ) AS valid_to
    FROM versions
),
version_rows AS (
    SELECT
        b.valid_from, b.valid_to, b.first_pull_id, k.*,
        row_number() OVER (
            PARTITION BY b.source, b.stream, b.account_id, b.unit_key, b.island ORDER BY k.content
        ) AS duplicate
    FROM bounded AS b
    JOIN keyed AS k
        ON k.source = b.source AND k.stream = b.stream AND k.account_id = b.account_id
        AND k.pull_id = b.data_pull_id AND k.unit_key = b.unit_key AND k.content = b.content
    WHERE b.content <> ''
)
SELECT
    c.source AS source,
    c.account_id AS account_id,
    c.store_app_ref AS store_app_ref,
    c.product_id AS product_id,
    c.store_product_ref AS store_product_ref,
    c.product_kind AS product_kind,
    c.base_plan_id AS base_plan_id,
    c.purchase_option_id AS purchase_option_id,
    c.offer_id AS offer_id,
    c.offer_phase AS offer_phase,
    c.phase_duration AS phase_duration,
    c.phase_recurrence_count AS phase_recurrence_count,
    c.phase_pricing AS phase_pricing,
    c.country AS country,
    c.country_reported AS country_reported,
    c.price_point_id AS price_point_id,
    c.price AS price,
    c.proceeds AS proceeds,
    c.absolute_discount AS absolute_discount,
    c.relative_discount AS relative_discount,
    c.currency AS currency,
    c.source_start_date AS source_start_date,
    c.source_end_date AS source_end_date,
    c.effective_end_date AS effective_end_date,
    c.manual AS manual,
    c.state AS state,
    c.valid_from AS valid_from,
    c.valid_to AS valid_to,
    p.project_id AS project_id,
    c.valid_from AS pulled_at,
    c.first_pull_id AS pull_id
FROM version_rows AS c
LEFT JOIN link.store_app AS p ON p.source = c.source AND p.store_app_ref = c.store_app_ref
WHERE c.duplicate = 1
