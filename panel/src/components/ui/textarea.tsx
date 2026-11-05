// SPDX-License-Identifier: AGPL-3.0-only
// Derived from shadcn/ui new-york-v4 (MIT, see panel/NOTICE); adapted to the panel gates (P13.02).

import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";
import { TEXTAREA_CLASS } from "@/theme/controls";

function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  return <textarea data-slot="textarea" className={cn(TEXTAREA_CLASS, className)} {...props} />;
}

export { Textarea };
