// SPDX-License-Identifier: AGPL-3.0-only

import { useId, useRef } from "react";

import { useOverflows } from "@/hooks/use-overflows";
import { cn } from "@/lib/utils";

/** The line under a scroll box that holds more than it shows (P24.69). */
export const CONTINUES_TEXT = "The note continues. Scroll inside the box to read the rest.";

/**
 * A scroll box's "it continues" cue: a bottom fade over the box and a line under it that the box names
 * as its description. Render the fade inside a `relative` wrapper of the box.
 */
export function ContinuesNote({ id }: { id: string }) {
  return (
    <p id={id} className="text-xs text-muted-foreground">
      {CONTINUES_TEXT}
    </p>
  );
}

export function ContinuesFade() {
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none absolute inset-x-0 bottom-0 h-8 rounded-b-md bg-linear-to-t from-muted to-transparent"
    />
  );
}

/**
 * A unified diff, one line each, added and removed lines marked by colour and their +/- sign; the
 * `---`/`+++` headers stay plain. One empty text for every diff: 'No visible change.' (P24.69, moved
 * from memory-review.tsx and used for the held edit in Approvals too).
 */
export function UnifiedDiff({ diff, label }: { diff: string; label: string }) {
  const ref = useRef<HTMLPreElement>(null);
  const noteId = useId();
  const overflows = useOverflows(ref, diff);
  if (diff === "") return <p className="text-sm text-muted-foreground">No visible change.</p>;
  return (
    <div className="space-y-1">
      <div className="relative">
        <pre
          ref={ref}
          aria-label={label}
          aria-describedby={overflows ? noteId : undefined}
          tabIndex={0}
          className="max-h-80 overflow-auto rounded-md border border-border bg-muted p-3 font-mono text-xs leading-5"
        >
          {diff.split("\n").map((line, i) => (
            <span
              // the diff is static text: its line number is its identity
              key={i}
              className={cn(
                "block break-words whitespace-pre-wrap",
                line.startsWith("+") && !line.startsWith("+++") && "text-success",
                line.startsWith("-") && !line.startsWith("---") && "text-destructive",
              )}
            >
              {line}
            </span>
          ))}
        </pre>
        {overflows ? <ContinuesFade /> : null}
      </div>
      {overflows ? <ContinuesNote id={noteId} /> : null}
    </div>
  );
}
