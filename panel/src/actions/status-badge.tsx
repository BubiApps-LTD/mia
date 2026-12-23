// SPDX-License-Identifier: AGPL-3.0-only

import { adState } from "@/actions/inbox";
import { Badge } from "@/components/ui/badge";
import { STATUS_SWAP_MOTION } from "@/lib/motion";

/**
 * An action's status as a badge in the inbox's one word and tone (`adState`, P24.25); the words carry the
 * state, the tone only repeats it (P13.12).
 */
export function StatusBadge({ status }: { status: string }) {
  const state = adState(status);
  // keyed by the status, so a change cross-fades in (P13.13)
  return (
    <Badge key={status} variant={state.tone} className={STATUS_SWAP_MOTION}>
      {state.word}
    </Badge>
  );
}
