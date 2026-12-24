// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";

import { useReauthSentence } from "@/actions/shared";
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

/**
 * P24.51: the engine's one re-authentication sentence (`useReauthSentence`), verbatim, so every screen says
 * the same thing about when MIA asks again. Nothing while the write settings load.
 */
export function ReauthSentence({ className }: { className?: string }) {
  const text = useReauthSentence();
  if (text === null || text === "") return null;
  return <p className={cn("text-sm text-muted-foreground", className)}>{text}</p>;
}
