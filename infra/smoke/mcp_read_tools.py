# SPDX-License-Identifier: AGPL-3.0-only
"""verify:smoke MCP check, run inside the container with `python -` after `mia demo` + `mia rebuild-warehouse`.

With the bearer token in MIA_SMOKE_TOKEN it lists the tools on http://127.0.0.1:8790/mcp and calls every read
tool once on the demo data (J-01, P3.14). Each answer must succeed and start with provenance (U-03).
Prints `read tools ok: <n> tools, first answer <s>s`, or `read tools FAIL: <problems>` and exits 1.
"""

import asyncio
import os
import sys
import time

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES
from mia.mcp.read_tools import READ_TOOLS

URL = os.environ.get("MIA_SMOKE_MCP_URL", "http://127.0.0.1:8790/mcp")
PROJECT = ADS_PROJECT_ID
TABLE = "core.ad_perf_campaign_country_daily"


def text(result):
    return "".join(getattr(c, "text", "") for c in result.content)


async def run(token):
    problems, called, first = [], [], None
    started = time.monotonic()
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with http, Client(streamable_http_client(URL, http_client=http)) as client:
        listed = {t.name for t in (await client.list_tools()).tools}
        missing = sorted(set(READ_TOOLS) - listed)
        if missing:
            problems.append(f"tools/list misses {', '.join(missing)}")
        sql = f"SELECT * FROM {TABLE} ORDER BY source_date, campaign_id, country"  # noqa: S608 - fixed name
        plan = [
            ("mia_overview", {}),
            ("projects_list", {}),
            ("project_resolve", {"text": PROJECT_NAMES[0].lower()}),
            ("project_overview", {"project": PROJECT}),
            ("catalog_list", {}),
            ("catalog_describe", {"table": TABLE, "project": PROJECT}),
            ("sql_query", {"project": PROJECT, "sql": sql, "budget": 1000}),
            ("sync_status", {"project": PROJECT}),
            ("entity_history", {"project": PROJECT, "entity_id": "123"}),
        ]
        query_id = None
        for name, args in plan:
            result = await client.call_tool(name, args)
            first = first if first is not None else time.monotonic() - started
            called.append(name)
            body = text(result)
            if result.is_error or "provenance: " not in body[:40]:
                problems.append(f"{name}: {body[:160]!r}")
            elif name == "sql_query":
                query_id = (result.structured_content or {}).get("query_id")
        if query_id:
            result = await client.call_tool("sql_page", {"project": PROJECT, "query_id": query_id})
            called.append("sql_page")
            if result.is_error or "provenance: " not in text(result)[:40]:
                problems.append(f"sql_page: {text(result)[:160]!r}")
        else:
            problems.append("sql_query returned no query_id, sql_page not called")
    not_called = sorted(set(READ_TOOLS) - set(called))
    if not_called:
        problems.append(f"not called: {', '.join(not_called)}")
    return problems, len(called), first or 0.0


def main():
    token = os.environ.get("MIA_SMOKE_TOKEN", "")
    if not token:
        print("read tools FAIL: MIA_SMOKE_TOKEN is empty")
        return 1
    problems, n, first = asyncio.run(run(token))
    if problems:
        print("read tools FAIL: " + "; ".join(problems))
        return 1
    print(f"read tools ok: {n} tools, first answer {first:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
