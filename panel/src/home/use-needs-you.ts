// SPDX-License-Identifier: AGPL-3.0-only

import {
  useActions,
  useConnections,
  useHeldWrites,
  useMcpTab,
  useOpenRequests,
  useUnassigned,
} from "@/api/queries";
import { useCampaignNames } from "@/actions/shared";
import { type NeedsYou, needsYou } from "@/home/needs-you";

/**
 * The queries behind Needs you, read once for Home and the sidebar (the same cached queries the
 * Approvals and Connections pages use), and the one selector over them (P24.02, J-20).
 */
export function useNeedsYou(): NeedsYou & { failed: string[]; failedAt: number } {
  const actions = useActions("open");
  const held = useHeldWrites();
  const connections = useConnections();
  const openRequests = useOpenRequests();
  const unassigned = useUnassigned();
  const mcp = useMcpTab();
  const campaignNames = useCampaignNames();
  const failed = [
    ...(actions.isError ? ["approvals"] : []),
    ...(held.unknown
      ? ["held memory edits (the project list did not load)"]
      : held.failed.map((p) => `held memory edits of ${p}`)),
    ...(connections.isError ? ["connections"] : []),
    ...(openRequests.isError ? ["open requests"] : []),
    ...(unassigned.isError ? ["unassigned items"] : []),
    ...(mcp.isError ? ["access tokens"] : []),
  ];
  // P24.48: when the latest failed read ended (0 when none failed)
  const failedAt = Math.max(
    0,
    ...[actions, connections, openRequests, unassigned, mcp].map((q) =>
      q.isError ? q.errorUpdatedAt : 0,
    ),
    ...held.failedAt,
  );
  return {
    ...needsYou({
      actions: actions.data,
      held: held.loading || held.failed.length > 0 ? undefined : held.held,
      connections: connections.data,
      openRequests: openRequests.data,
      unassigned: unassigned.data,
      tokens: mcp.data?.tokens,
      campaignNames,
    }),
    failed,
    failedAt,
  };
}
