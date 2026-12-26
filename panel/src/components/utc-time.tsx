// SPDX-License-Identifier: AGPL-3.0-only

import { aheadText, ageText, ageTitle, localTitle, utcText } from "@/lib/time";

/**
 * A moment on screen (P24.22, docs/panel/panel.md "Times"): the UTC time in the one format, with the
 * reader's own time on hover. `<time dateTime="2026-12-21T14:11:00Z" title="Your time: 2026-12-21
 * 17:11 GMT+3">2026-12-21 14:11 UTC</time>`. `relative="age"` shows how long ago ("12 min ago", the
 * "Last sync" and "Last call" ages) and keeps the UTC time and the reader's time in the title;
 * `relative="ahead"` shows the UTC time with how far off it is ("… (in about 48 min)").
 */
export function UtcTime({
  value,
  relative,
  seconds,
  now,
  className,
}: {
  value: string;
  relative?: "age" | "ahead";
  seconds?: boolean;
  now?: Date;
  className?: string;
}) {
  const exact = utcText(value, { seconds: seconds === true });
  const text =
    relative === "age" ? ageText(value, now) : relative === "ahead" ? aheadText(value, now) : exact;
  const title = relative === "age" ? ageTitle(value) : localTitle(value);
  return (
    <time dateTime={value} title={title} className={className}>
      {text}
    </time>
  );
}
