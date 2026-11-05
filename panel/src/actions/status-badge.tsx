// SPDX-License-Identifier: AGPL-3.0-only

import type { VariantProps } from "class-variance-authority";

import { statusLabel } from "@/actions/shared";
import { Badge, type badgeVariants } from "@/components/ui/badge";

type Tone = NonNullable<VariantProps<typeof badgeVariants>["variant"]>;

const TONES: Record<string, Tone> = {
  pending_approval: "warning",
  approved: "info",
  dispatching: "info",
  applied: "success",
  reconciled_applied: "success",
  partially_applied: "warning",
  reconciled_partially_applied: "warning",
  unknown: "warning",
  manual_required: "warning",
  failed: "destructive",
  reconciled_failed: "destructive",
  stale: "destructive",
};

/** An action's status as a badge; the words carry the state, the tone only repeats it (P13.12). */
export function StatusBadge({ status }: { status: string }) {
  return <Badge variant={TONES[status] ?? "muted"}>{statusLabel(status)}</Badge>;
}
