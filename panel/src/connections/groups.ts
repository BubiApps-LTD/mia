// SPDX-License-Identifier: AGPL-3.0-only

import type { ConnectionSummary } from "@/api/client";
import { connectionHealth } from "@/connections/state";
import { type FreshnessBucketKey, freshnessBucket } from "@/shell/freshness";

/** The list's group order (P24.05, mockup 05a): what needs the owner first, demo data last. */
const GROUP_ORDER: readonly FreshnessBucketKey[] = ["failing", "quiet", "fresh", "off", "demo"];

/**
 * The connections in the pill's buckets (P24.01, one mapping), each group in the API's order; empty
 * groups are left out.
 */
export function groupByState(
  list: readonly ConnectionSummary[],
  now: Date = new Date(),
): { bucket: FreshnessBucketKey; connections: ConnectionSummary[] }[] {
  const groups = new Map<FreshnessBucketKey, ConnectionSummary[]>();
  for (const c of list) {
    const { bucket } = freshnessBucket(connectionHealth(c, now).kind);
    groups.set(bucket, [...(groups.get(bucket) ?? []), c]);
  }
  return GROUP_ORDER.flatMap((bucket) => {
    const connections = groups.get(bucket) ?? [];
    return connections.length === 0 ? [] : [{ bucket, connections }];
  });
}
