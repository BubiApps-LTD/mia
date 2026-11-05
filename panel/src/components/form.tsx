// SPDX-License-Identifier: AGPL-3.0-only

import { type ReactNode, useId } from "react";

/** An error the user must notice; announced by screen readers. */
export function ErrorText({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="text-sm font-medium text-destructive">
      {children}
    </p>
  );
}

/**
 * A labelled form control with an optional hint linked through `aria-describedby`. `hiddenLabel` is read
 * after the visible label by screen readers only: it tells repeated rows apart without the visible label
 * repeating the sentence above it (P13.32).
 */
export function Field({
  label,
  hiddenLabel,
  children,
  hint,
}: {
  label: string;
  hiddenLabel?: string;
  hint?: string;
  children: (id: string, hintId: string | undefined) => ReactNode;
}) {
  const id = useId();
  const hintId = hint === undefined ? undefined : `${id}-hint`;
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-sm font-medium">
        {label}
        {hiddenLabel === undefined ? null : <span className="sr-only"> {hiddenLabel}</span>}
      </label>
      {children(id, hintId)}
      {hint === undefined ? null : (
        <p id={hintId} className="text-sm text-muted-foreground">
          {hint}
        </p>
      )}
    </div>
  );
}
