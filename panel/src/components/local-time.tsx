// SPDX-License-Identifier: AGPL-3.0-only

import { formatDateTime, formatUtc } from "@/connections/shared";

/**
 * A moment shown as readable local time with the exact UTC time on hover (U-55, P13.23):
 * `<time dateTime="2026-11-05T01:50:00Z" title="2026-11-05 01:50 UTC">Nov 5, 4:50 AM</time>`.
 */
export function LocalTime({ value, className }: { value: string; className?: string }) {
  return (
    <time dateTime={value} title={formatUtc(value)} className={className}>
      {formatDateTime(value)}
    </time>
  );
}
