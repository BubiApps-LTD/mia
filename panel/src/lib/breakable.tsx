// SPDX-License-Identifier: AGPL-3.0-only

import { Fragment, type ReactNode } from "react";

/** Characters after which a command or config line may wrap (P24.63). */
const BREAK_AFTER = new Set(["/", ",", ":", "=", "&", "?", ";", "|"]);

/**
 * The text with a `<wbr/>` after each separator, as plain React text nodes (never innerHTML: the text may
 * come from an agent, S-08). A word or key such as `headersHelper` holds no separator, so it never breaks.
 */
export function breakable(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let start = 0;
  for (let i = 0; i < text.length; i += 1) {
    if (BREAK_AFTER.has(text.charAt(i))) {
      parts.push(
        <Fragment key={i}>
          {text.slice(start, i + 1)}
          <wbr />
        </Fragment>,
      );
      start = i + 1;
    }
  }
  if (start < text.length) parts.push(text.slice(start));
  return parts;
}
