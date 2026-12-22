// SPDX-License-Identifier: AGPL-3.0-only

import { TriangleAlertIcon } from "lucide-react";

import { cn } from "@/lib/utils";
import { FRESHNESS_TONE_CLASS, type FreshnessBucketKey } from "@/shell/freshness";
import { FreshnessIcon } from "@/shell/freshness-pill";

/** A freshness state, or `attention` for something that waits for the human (warning colour). */
export type StatusTone = FreshnessBucketKey | "attention";

/**
 * A page's state header (P24.01, ux-audit X-40): one line before the content with an icon, a word and
 * a one-line cause, so the state never relies on colour alone.
 */
export function StatusHeader({
  tone,
  word,
  cause,
  className,
}: {
  tone: StatusTone;
  word: string;
  cause: string;
  className?: string;
}) {
  return (
    <p
      data-status-header={tone}
      className={cn(
        "flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border-2 border-border bg-card px-3 py-2 text-sm",
        className,
      )}
    >
      <span
        className={cn(
          "inline-flex items-center gap-1.5 font-semibold",
          tone === "attention" ? "text-warning" : FRESHNESS_TONE_CLASS[tone],
        )}
      >
        {tone === "attention" ? (
          <TriangleAlertIcon aria-hidden="true" data-icon="attention" className="size-3.5" />
        ) : (
          <FreshnessIcon bucket={tone} />
        )}
        {word}
      </span>
      <span className="text-muted-foreground">{cause}</span>
    </p>
  );
}
