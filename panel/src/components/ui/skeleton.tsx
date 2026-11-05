// SPDX-License-Identifier: AGPL-3.0-only
// Derived from shadcn/ui new-york-v4 (MIT, see panel/NOTICE); adapted to the panel gates (P13.02).

import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

function Skeleton({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="skeleton"
      className={cn("animate-pulse rounded-md bg-accent", className)}
      {...props}
    />
  );
}

export { Skeleton };
