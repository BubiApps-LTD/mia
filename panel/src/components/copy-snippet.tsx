// SPDX-License-Identifier: AGPL-3.0-only

import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { breakable } from "@/lib/breakable";
import { hasPlaceholder } from "@/mcp/clients";

/** What the box holds: a secret wraps anywhere; a command or config wraps at spaces and after separators. */
export type SnippetKind = "secret" | "command" | "config";

const BOX_CLASS =
  "rounded-md bg-muted p-3 font-mono text-xs text-foreground whitespace-pre-wrap focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

/**
 * Every token, command and config snippet (P24.63): a header row with the label and Copy, then the full
 * text in a box that wraps and never scrolls sideways. Copy puts exactly `text` on the clipboard; the
 * status says "<label> copied", never the text itself (U-08). A text that still holds the token placeholder
 * cannot be copied: Copy is disabled and says why.
 */
export function CopySnippet({
  label,
  text,
  kind,
}: {
  label: string;
  text: string;
  kind: SnippetKind;
}) {
  const [copied, setCopied] = useState(false);
  const hintId = useId();
  const blocked = hasPlaceholder(text);
  return (
    <div className="min-w-0 space-y-1">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-medium">{label}</span>
        <span className="flex flex-wrap items-center gap-2">
          {blocked ? (
            <span id={hintId} className="text-xs text-muted-foreground">
              Create a token above first.
            </span>
          ) : null}
          <Button
            type="button"
            size="sm"
            variant="outline"
            aria-label={`Copy ${label}`}
            aria-describedby={blocked ? hintId : undefined}
            disabled={blocked}
            onClick={() => {
              void navigator.clipboard.writeText(text).then(() => {
                setCopied(true);
              });
            }}
          >
            {copied ? "Copied" : "Copy"}
          </Button>
        </span>
      </div>
      <pre
        tabIndex={0}
        role="region"
        aria-label={label}
        data-copy-snippet={kind}
        className={`${BOX_CLASS} ${kind === "secret" ? "break-all" : "break-words"}`}
      >
        {kind === "secret" ? text : breakable(text)}
      </pre>
      <span role="status" className="sr-only">
        {copied ? `${label} copied` : ""}
      </span>
    </div>
  );
}
