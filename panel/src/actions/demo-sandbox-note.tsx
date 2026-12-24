// SPDX-License-Identifier: AGPL-3.0-only

import { FlaskConicalIcon } from "lucide-react";

import { demoSandboxText } from "@/actions/shared";
import { cn } from "@/lib/utils";

/**
 * One muted line with the Demo data flask (P24.54): "Demo sandbox: nothing is sent to <platform>." under the
 * account line of a demo connection's change. A span, so it sits inside the account paragraph too.
 */
export function DemoSandboxNote({ source, className }: { source: string; className?: string }) {
  return (
    <span
      className={cn(
        "flex items-center gap-1.5 text-xs break-words text-muted-foreground",
        className,
      )}
    >
      <FlaskConicalIcon aria-hidden="true" className="size-3.5 shrink-0 text-info" />
      <span>{demoSandboxText(source)}</span>
    </span>
  );
}
