// SPDX-License-Identifier: AGPL-3.0-only

import { adState, type OutcomeKind } from "@/actions/inbox";
import { Badge } from "@/components/ui/badge";
import { STATUS_SWAP_MOTION } from "@/lib/motion";

/**
 * An action's status as a badge in the inbox's one word and tone (`adState`, P24.25); the words carry the
 * state, the tone only repeats it (P13.12). The engine's `outcome_kind` turns a moved dependency into "Not
 * confirmed" and a guardrail refusal into "Blocked", as in the approval box (P24.72).
 */
export function StatusBadge({ status, kind }: { status: string; kind?: OutcomeKind }) {
  const state = adState(status, kind);
  // keyed by the status, so a change cross-fades in (P13.13)
  return (
    <Badge key={`${status}:${kind ?? ""}`} variant={state.tone} className={STATUS_SWAP_MOTION}>
      {state.word}
    </Badge>
  );
}
