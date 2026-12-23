// SPDX-License-Identifier: AGPL-3.0-only

// The command palette's model (P24.08, docs/panel/panel.md#command-palette): the Go to targets with their
// G-key sequences, the safe actions and the search match. Nothing here approves, applies or reveals a
// secret (U-02, U-08): every entry opens a page or changes the theme; the decision stays on its page.

import type { NavItem } from "@/shell/nav";

export interface GoTarget {
  /** The second key of the sequence: G then this key. */
  key: string;
  label: string;
  to: NavItem["to"];
}

/** G then a key: the sidebar's pages, in the sidebar's order. */
export const GO_TARGETS: readonly GoTarget[] = [
  { key: "h", label: "Home", to: "/" },
  { key: "a", label: "Approvals", to: "/actions" },
  { key: "y", label: "Activity", to: "/activity" },
  { key: "p", label: "Projects", to: "/projects" },
  { key: "d", label: "Data", to: "/data" },
  { key: "c", label: "Connections", to: "/connections" },
  { key: "k", label: "Agents & access", to: "/agents" },
  { key: "s", label: "Settings", to: "/settings/general" },
];

/** The page a G sequence opens, or undefined for a key that is not one (the sequence then does nothing). */
export function goTargetFor(key: string): GoTarget | undefined {
  const k = key.toLowerCase();
  return GO_TARGETS.find((t) => t.key === k);
}

/** How long the second key of a G sequence may wait (ms). */
export const SEQUENCE_MS = 1500;

export type PaletteAction =
  | {
      kind: "link";
      label: string;
      to: "/projects" | "/connections" | "/agents" | "/actions/guardrails";
      hash?: string;
    }
  | { kind: "theme"; label: string; preference: "light" | "dark" | "system" };

/** The palette's actions: each opens the page where the step is done, or switches the theme. */
export const PALETTE_ACTIONS: readonly PaletteAction[] = [
  { kind: "link", label: "New project", to: "/projects", hash: "new-project" },
  { kind: "link", label: "Connect a source", to: "/connections" },
  { kind: "link", label: "Connect your agent", to: "/agents" },
  { kind: "link", label: "Ad change guardrails", to: "/actions/guardrails" },
  { kind: "theme", label: "Theme: light", preference: "light" },
  { kind: "theme", label: "Theme: dark", preference: "dark" },
  { kind: "theme", label: "Theme: same as the system", preference: "system" },
];

function fold(text: string): string {
  return text.normalize("NFKC").toLocaleLowerCase();
}

/**
 * 1 when every word of the search is in the entry's text, else 0 (cmdk's filter). Plain containment,
 * not a Latin-only fuzzy score, so "Москва" and "東京" match names written in any script.
 */
export function paletteMatch(
  text: string,
  search: string,
  keywords: readonly string[] = [],
): number {
  const words = fold(search)
    .split(/\s+/)
    .filter((w) => w !== "");
  if (words.length === 0) return 1;
  const haystack = fold([text, ...keywords].join(" "));
  return words.every((w) => haystack.includes(w)) ? 1 : 0;
}

/** True when a key press goes to a field the user types in; a G sequence never starts there. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName;
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag !== "INPUT") return false;
  const type = (target as HTMLInputElement).type;
  return !["button", "checkbox", "radio", "submit", "reset", "range", "color", "file"].includes(
    type,
  );
}
