// SPDX-License-Identifier: AGPL-3.0-only

import { useMcpTab } from "@/api/queries";
import { QueryFallback } from "@/components/states";
import { RecentCalls } from "@/mcp/mcp-page";

/**
 * The Activity page (`/activity`, ADR-0060). P24.01 gives it its sidebar place with the agent calls the
 * panel already reads (`GET /api/mcp/calls`, MCP `mcp_calls_list`); P24.03 replaces the body with
 * the one stream of agent, human, memory, source and access events and `activity_list`.
 */
export function ActivityPage() {
  const tab = useMcpTab();
  return (
    <section className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-2xl font-semibold">Activity</h1>
        <p className="text-muted-foreground">What your agents asked MIA, newest first.</p>
      </header>
      <QueryFallback query={tab} label="the agent tokens" />
      {tab.data === undefined ? null : <RecentCalls tokens={tab.data.tokens} />}
    </section>
  );
}
