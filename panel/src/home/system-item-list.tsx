// SPDX-License-Identifier: AGPL-3.0-only

import { Link } from "@tanstack/react-router";

import type { SystemItem } from "@/home/system-items";

/**
 * The one list of system items (P24.61), shared by Home's System line and the top of System & security:
 * each item links to the card that answers it, so both screens give one verdict from one list.
 */
export function SystemItemList({ items }: { items: SystemItem[] }) {
  return (
    <ul className="list-disc space-y-1 pl-6 text-sm">
      {items.map((item) => (
        <li key={item.text}>
          <Link to="/settings/system" hash={item.anchor} className="underline">
            {item.text}
          </Link>
        </li>
      ))}
    </ul>
  );
}
