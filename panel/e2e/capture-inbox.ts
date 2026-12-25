// SPDX-License-Identifier: AGPL-3.0-only

// P25.40: the Approvals steps of the capture walk (e2e/capture.spec.ts), as data both the walk and a K1
// test read. The walk stopped after shot 57 when P24.50 and P24.52 made "Review and approve" a button
// (disabled while ad account changes are off) and its deep links to `?view=history&item=<id>` for an open
// item silently showed another item. src/test/capture-inbox.test.tsx renders the real panel with the
// walk's fixture and resolves every selector and deep link here, so a renamed control or a moved tab
// fails K1, not the next `pnpm capture`.

/**
 * The statuses Pending lists, as src/actions/inbox.ts `OPEN_STATUSES` names them (that module imports
 * through the `@/` alias the Playwright runner does not resolve; the K1 test keeps the two equal).
 */
export const CAPTURE_OPEN_STATUSES: ReadonlySet<string> = new Set([
  "pending_approval",
  "approved",
  "dispatching",
  "unknown",
  "manual_required",
]);

/** A role query both Playwright's `getByRole` and Testing Library's `getByRole` take as is. */
export interface RoleSelector {
  role: "button" | "link" | "region" | "heading" | "dialog" | "tab";
  name: string | RegExp;
}

/** The deep link that selects an ad action in the inbox: open ones under Pending, the rest under History. */
export function inboxStatePath(state: { id: string; status: string }): string {
  const tab = CAPTURE_OPEN_STATUSES.has(state.status) ? "" : "view=history&";
  return `/actions?${tab}kind=ad&item=${encodeURIComponent(state.id)}`;
}

/** The deep link of the walk's decision step: the pending change, under Pending. */
export const DECISION_ITEM = "act_wait";

/** The controls the walk's decision step needs. */
export const INBOX_SELECTORS = {
  /** The selected item beside the list. */
  detail: { role: "region", name: "Selected item" },
  /**
   * The primary of the decision bar. The walk's fresh instance keeps ad account changes off (the master
   * switch is off by default, S-05), so it is a disabled button, never the link to the review (P24.50).
   */
  approve: { role: "button", name: /Review and approve/ },
  /** The outline Reject that opens the reject sheet. */
  reject: { role: "button", name: /^Reject/ },
  /** The reject sheet. */
  rejectSheet: { role: "dialog", name: /Reject/ },
} as const satisfies Record<string, RoleSelector>;
