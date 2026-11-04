// SPDX-License-Identifier: AGPL-3.0-only
// Derived from shadcn/ui new-york-v4 (MIT, see panel/NOTICE); adapted to the panel gates (P13.02): a 2 px
// token boundary on the track (ADR-0035) and a thumb in the boundary colour while off.

import { Switch as SwitchPrimitive } from "radix-ui";
import type { ComponentProps } from "react";

import { cn } from "@/lib/utils";
import { SWITCH_CLASS } from "@/theme/controls";

function Switch({ className, ...props }: ComponentProps<typeof SwitchPrimitive.Root>) {
  return (
    <SwitchPrimitive.Root data-slot="switch" className={cn(SWITCH_CLASS, className)} {...props}>
      <SwitchPrimitive.Thumb
        data-slot="switch-thumb"
        className="pointer-events-none block size-3 rounded-full bg-input transition-transform data-[state=checked]:translate-x-[1.125rem] data-[state=checked]:bg-primary-foreground data-[state=unchecked]:translate-x-0.5"
      />
    </SwitchPrimitive.Root>
  );
}

export { Switch };
