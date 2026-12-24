// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";

import { cn } from "@/lib/utils";

/**
 * P24.50: beside every disabled approve control while ad account changes are off (`useWritesOff` in
 * `shared.ts`): 'Turn on ad account changes in Guardrails to approve this change.', Guardrails linking to
 * its page.
 */
export function WritesOffNote({ className }: { className?: string }) {
  return (
    <p className={cn("text-sm", className)} data-testid="writes-off">
      Turn on ad account changes in{" "}
      <Link to="/actions/guardrails" className="font-medium underline">
        Guardrails
      </Link>{" "}
      to approve this change.
    </p>
  );
}
