// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";
import { TriangleAlertIcon } from "lucide-react";
import { useId, useState } from "react";

import { useSettings, useSetupState } from "@/api/queries";
import { systemItems } from "@/home/system-items";

/**
 * Home's System line (P24.38): "System: n to check" with each item and a link to System & security.
 * Not a Needs you item and not in any badge; nothing renders while a read is pending or failed, or when
 * every item is fine.
 */
export function SystemLine() {
  const settings = useSettings();
  const setup = useSetupState(true);
  const headingId = useId();
  // the time Home opened: a backup's age is checked against it, not re-read on every render
  const [now] = useState(() => Date.now());
  if (settings.data === undefined || setup.data === undefined) return null;
  const items = systemItems(settings.data, setup.data, now);
  if (items.length === 0) return null;
  return (
    <section
      aria-labelledby={headingId}
      className="space-y-2 rounded-lg border border-border bg-card p-4"
    >
      <h2 id={headingId} className="flex items-center gap-2 text-base font-semibold">
        <TriangleAlertIcon aria-hidden="true" className="size-4 shrink-0 text-warning" />
        System: {items.length} to check
      </h2>
      <ul className="list-disc space-y-1 pl-6 text-sm">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
      <Link to="/settings/system" className="text-sm font-medium underline">
        Open System &amp; security
      </Link>
    </section>
  );
}
