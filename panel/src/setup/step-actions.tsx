// SPDX-License-Identifier: AGPL-3.0-only

import { ArrowLeftIcon } from "lucide-react";
import { type ReactNode, useContext, useId } from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { BackContext } from "@/setup/back-context";

/** Back's reassurance, said once: as its tooltip and its accessible description (V-24). */
export const BACK_HINT = "Going back doesn't delete what you saved.";

function BackButton({ onBack }: { onBack: () => void }) {
  const hintId = useId();
  return (
    <>
      <Button
        type="button"
        variant="outline"
        title={BACK_HINT}
        aria-describedby={hintId}
        onClick={onBack}
      >
        <ArrowLeftIcon aria-hidden="true" />
        Back
      </Button>
      <span id={hintId} className="sr-only">
        {BACK_HINT}
      </span>
    </>
  );
}

/**
 * A wizard step's button row (P13.22, V-24): Back on the left of the step's primary button, hidden on
 * step 1. Each step renders exactly one row; Back only navigates, it never deletes anything.
 */
export function StepActions({ children, className }: { children?: ReactNode; className?: string }) {
  const onBack = useContext(BackContext);
  return (
    <div className={cn("flex flex-wrap items-center gap-3 pt-2", className)} data-step-actions="">
      {onBack === null ? null : <BackButton onBack={onBack} />}
      {children}
    </div>
  );
}
