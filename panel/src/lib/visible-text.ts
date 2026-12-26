// SPDX-License-Identifier: AGPL-3.0-only

const INVISIBLE = /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu;

/**
 * Text from outside the panel (a browser's user agent, an agent's name) on one visible line (P24.09):
 * control, format and line-separator characters, such as a right-to-left override that would reverse
 * what follows it, are shown as `\u{XXXX}` instead of being obeyed. Every other character, non-ASCII
 * included, stays as it is; React escapes HTML, so markup stays text.
 */
export function visibleText(text: string): string {
  return text.replace(INVISIBLE, (ch) => {
    const code = ch.codePointAt(0) ?? 0;
    return `\\u{${code.toString(16).toUpperCase().padStart(4, "0")}}`;
  });
}
