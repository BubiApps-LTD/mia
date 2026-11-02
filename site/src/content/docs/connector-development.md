---
title: Connector development
description: Add a source to MIA.
---

A connector turns one source API into raw, provenance-tagged rows. It never computes anything on top. Start with a "Connector request" issue on GitHub, then read the [contributing guide](https://github.com/BubiApps-LTD/mia/blob/main/CONTRIBUTING.md#adding-a-connector), the [connector framework](https://github.com/BubiApps-LTD/mia/blob/main/docs/connectors/framework.md) and [connector testing](https://github.com/BubiApps-LTD/mia/blob/main/docs/connectors/testing.md).

## Steps

1. **Document the source first:** `docs/connectors/<id>.md` and a row in the source catalog, each fact checked against the official documentation (credential type, streams, history depth, restatement window, rate limits, retention).
2. **Declare it:** `backend/mia/connectors/<id>/connector.yaml` with the id, category, API version, the credential JSON schema (the panel form and the [source guides](/sources/) are generated from it), the official setup guides, the egress allowlist (the only hosts it may call), the rate limit and every stream with its window, backfill depth, restatement and replacement rule. Unknown keys are rejected.
3. **Implement it on the base:** HTTP, windows, retries and rate limits come from `backend/mia/connectors/base`. Implement `test_connection()`, `discover()` and the stream pulls; pulls are idempotent. Add a fake API that answers like the real one and register the connector.
4. **Record a fixture:** `uv run mia dev record <id> --start YYYY-MM-DD --end YYYY-MM-DD --secret-env MY_TOKEN` writes a redacted fixture; redaction cannot be turned off.
5. **Pass the contract:** `infra/scripts/gate connector:contract` drives every connector against its fake API (mapping, pagination, window split, idempotency, errors, refusal of any other host). Add a golden test from your fixture.
6. **Catalog the data:** every table or column gets a catalog entry in `warehouse/catalog/<layer>/<table>.yaml`; the [data dictionary](/reference/data-dictionary/) is generated from it. `catalog:check` and `metrics:guard` must pass.

## Rules

- No business metric, score or forecast: store what the source reports. A value the source computed is kept raw and marked `vendor_computed`.
- Money is a decimal with its currency, never a float. Time is UTC plus the source's own date and time zone.
- No external HTTP outside the connector base; no telemetry.
- Fixtures never contain a real credential or personal data.
- Write actions are a separate, critical path: open an issue before starting one.

After a change to a connector, the catalog or an MCP tool, regenerate the site's reference pages with `uv run mia dev site-reference` in `backend/`; `infra/scripts/gate site:check` fails while they are out of date.
