# SPDX-License-Identifier: AGPL-3.0-only

"""Source connectors (blueprint §9).

Each connector lives in ``mia.connectors.<id>`` with a ``connector.yaml`` declaration and talks to its
source only through ``mia.connectors.base`` (T-07): the base owns the HTTP client, the egress allowlist
(U-05), the retry/backoff table, the request rate-limit buckets and window splitting.
"""
