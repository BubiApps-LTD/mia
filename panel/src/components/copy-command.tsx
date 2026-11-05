// SPDX-License-Identifier: AGPL-3.0-only

import { useState } from "react";

import { Button } from "@/components/ui/button";

/**
 * A shell command with a Copy button (V-12, P13.23): the command stays visible and selectable; Copy
 * puts exactly that text on the clipboard and says "Copied" until the next render cycle resets it.
 */
export function CopyCommand({ command, label }: { command: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-start gap-2">
      <pre className="min-w-0 flex-1 overflow-x-auto rounded-md bg-muted p-2 font-mono text-sm text-foreground">
        <code>{command}</code>
      </pre>
      <Button
        type="button"
        size="sm"
        variant="outline"
        aria-label={`Copy ${label}`}
        onClick={() => {
          void navigator.clipboard.writeText(command).then(() => {
            setCopied(true);
          });
        }}
      >
        {copied ? "Copied" : "Copy"}
      </Button>
    </div>
  );
}
