// SPDX-License-Identifier: AGPL-3.0-only

import { type ReactNode, useId } from "react";

import { Switch } from "@/components/ui/switch";

/**
 * A labelled on/off control (P13.12): the token-styled switch instead of a native checkbox, so it reads
 * in both themes (persona finding E-18). The label sits next to the switch; a hint, when given, is
 * linked through `aria-describedby`.
 */
export function SwitchField({
  label,
  checked,
  onCheckedChange,
  disabled,
  hint,
}: {
  label: ReactNode;
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  disabled?: boolean;
  hint?: ReactNode;
}) {
  const id = useId();
  const hintId = hint === undefined ? undefined : `${id}-hint`;
  return (
    <div className="space-y-1">
      <div className="flex items-center gap-3">
        <Switch
          id={id}
          checked={checked}
          disabled={disabled}
          aria-describedby={hintId}
          onCheckedChange={onCheckedChange}
        />
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
      </div>
      {hint === undefined ? null : (
        <p id={hintId} className="pl-12 text-sm text-muted-foreground">
          {hint}
        </p>
      )}
    </div>
  );
}
