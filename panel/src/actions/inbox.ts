// SPDX-License-Identifier: AGPL-3.0-only

import {
  Ban,
  CircleCheck,
  CircleCheckBig,
  CircleDashed,
  CircleHelp,
  CircleMinus,
  CircleX,
  Clock,
  Hand,
  Hourglass,
  type LucideIcon,
  NotebookPen,
  RefreshCw,
  Send,
  Undo2,
} from "lucide-react";

import type { MemoryProposalView, ProposalListItem } from "@/api/client";
import type { HeldWrites } from "@/api/queries";
import { utcInText } from "@/lib/time";

/** The Approvals inbox's URL state (P24.04, X-29): tab, kind filter and the selected item. */
export interface InboxSearch {
  view?: "history";
  kind?: "ad" | "memory";
  item?: string;
}

export function parseInboxSearch(search: Record<string, unknown>): InboxSearch {
  const out: InboxSearch = {};
  const { view, kind, item } = search;
  if (view === "history") out.view = "history";
  if (kind === "ad" || kind === "memory") out.kind = kind;
  if (typeof item === "string" && item !== "" && item.length <= 200) out.item = item;
  return out;
}

export type InboxTone = "warning" | "info" | "success" | "destructive" | "muted";

/** A state as the inbox shows it: an icon, a word and a tone that only repeats the word. */
export interface InboxState {
  word: string;
  icon: LucideIcon;
  iconName: string;
  tone: InboxTone;
}

function state(word: string, icon: LucideIcon, iconName: string, tone: InboxTone): InboxState {
  return { word, icon, iconName, tone };
}

/**
 * An event's detail as the screen shows it (P24.23): a note MIA wrote (actor `system`: read-back, refusal,
 * reconcile notes) has its instants in the one UTC format; an admin's or agent's own text stays verbatim (S-08).
 */
export function engineDetail(event: { actor: string; detail: string | null }): string | null {
  if (event.detail === null) return null;
  return event.actor === "system" ? utcInText(event.detail) : event.detail;
}

/** A failed or partial outcome whose detail is the engine's read-back (`approval.py`): a mismatch. */
export function isReadBack(detail: string | null | undefined): boolean {
  return detail?.startsWith("read-back at ") === true;
}

/** What the engine says beyond the status (P24.49): `ActionReview.outcome_kind`. */
export type OutcomeKind = "not_confirmed" | "guardrail" | null | undefined;

/**
 * The inbox state of an ad action from its status (`ACTION_STATUSES`) and the engine's `outcome_kind`
 * (P24.49): one word per status, except a partial read-back that confirmed no field ("Not confirmed": a moved
 * dependency such as a campaign budget) and a guardrail refusal ("Blocked", like a stale value). Any other
 * failure reads "Apply failed" (P24.24: a read-back mismatch is explained in the detail, not renamed).
 */
export function adState(status: string, kind?: OutcomeKind): InboxState {
  if (
    kind === "not_confirmed" &&
    (status === "partially_applied" || status === "reconciled_partially_applied")
  ) {
    return state("Not confirmed", CircleHelp, "circle-help", "warning");
  }
  if (kind === "guardrail" && (status === "failed" || status === "reconciled_failed")) {
    return state("Blocked", Ban, "ban", "destructive");
  }
  switch (status) {
    case "pending_approval":
      return state("Waiting for you", Clock, "clock", "warning");
    case "approved":
      return state("Approved, not sent yet", CircleCheck, "circle-check", "info");
    case "dispatching":
      return state("Being sent", Send, "send", "info");
    case "applied":
    case "reconciled_applied":
      return state("Applied", CircleCheckBig, "circle-check-big", "success");
    case "partially_applied":
    case "reconciled_partially_applied":
      return state("Partially applied", CircleDashed, "circle-dashed", "warning");
    case "failed":
    case "reconciled_failed":
      return state("Apply failed", CircleX, "circle-x", "destructive");
    case "unknown":
      return state("Unknown, reconciling", RefreshCw, "refresh-cw", "warning");
    case "stale":
      return state("Blocked", Ban, "ban", "destructive");
    case "expired":
      return state("Expired", Hourglass, "hourglass", "muted");
    case "rejected":
      return state("Rejected", Undo2, "undo-2", "muted");
    case "cancelled":
      return state("Cancelled by the agent", CircleMinus, "circle-minus", "muted");
    case "manual_required":
      return state("Apply it yourself", Hand, "hand", "warning");
    default:
      return state(status, CircleDashed, "circle-dashed", "muted");
  }
}

/** The inbox state of a held memory write. */
export function memoryState(status: MemoryProposalView["proposal_status"]): InboxState {
  if (status === "approved") return state("Applied", CircleCheckBig, "circle-check-big", "success");
  if (status === "rejected") return state("Rejected", Undo2, "undo-2", "muted");
  return state("Held for you", NotebookPen, "notebook-pen", "warning");
}

const MEMORY_ACTION: Record<MemoryProposalView["action"], string> = {
  create: "New note",
  update: "Edit to the note",
  archive: "Archive the note",
  restore: "Restore the note",
  revert: "Revert the note",
  delete: "Delete note",
};

/** "Edit to the note Overview": what a held write does, with the note's whole title. */
export function memoryTitle(held: MemoryProposalView): string {
  return `${MEMORY_ACTION[held.action]} ${held.title}`;
}

export type InboxItem =
  | {
      kind: "ad";
      key: string;
      proposal: ProposalListItem;
      action: ProposalListItem["actions"][number];
      at: string;
    }
  | {
      kind: "memory";
      key: string;
      projectId: string;
      projectName: string;
      held: MemoryProposalView;
      at: string;
    };

export function memoryKey(projectId: string, proposalId: string): string {
  return `memory.${projectId}.${proposalId}`;
}

/**
 * The statuses of an ad action that is not finished: the keys of `TRANSITIONS` in
 * backend/mia/actions/state_machine.py (its `OPEN` set). Pending lists these, History the rest (P24.24).
 */
export const OPEN_STATUSES: ReadonlySet<string> = new Set([
  "pending_approval",
  "approved",
  "dispatching",
  "unknown",
  "manual_required",
]);

/** Open actions that wait on MIA or the platform, not on the owner's decision. */
export const IN_PROGRESS_STATUSES: ReadonlySet<string> = new Set([
  "approved",
  "dispatching",
  "unknown",
]);

/**
 * The inbox list for a tab, newest first. "open" (Pending): the ad actions still open plus the held
 * memory writes; "history": the decided or ended ad actions only (a proposal lists in both when its
 * actions are in both).
 */
export function inboxItems(
  proposals: ProposalListItem[],
  held: HeldWrites[],
  view: "open" | "history",
): InboxItem[] {
  const items: InboxItem[] = [];
  for (const proposal of proposals) {
    for (const action of proposal.actions) {
      if (OPEN_STATUSES.has(action.status) !== (view === "open")) continue;
      items.push({ kind: "ad", key: action.action_id, proposal, action, at: proposal.created_at });
    }
  }
  for (const project of view === "open" ? held : []) {
    for (const write of project.proposals) {
      items.push({
        kind: "memory",
        key: memoryKey(project.projectId, write.proposal_id),
        projectId: project.projectId,
        projectName: project.projectName,
        held: write,
        at: write.created_at,
      });
    }
  }
  // newest first; a stable sort keeps the actions of one proposal in their order
  return items.sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0));
}

/** Who an audit actor is, in the panel's words: the agent's name, "Admin" or "MIA"; never an ID. */
export function actorName(actor: string, proposedBy: string): string {
  if (actor.startsWith("token:")) return proposedBy;
  if (actor.startsWith("panel") || actor === "cli") return "Admin";
  return "MIA";
}

function plural(n: number, one: string, many: string, atLeast = false): string {
  // P24.46: a count read from the loaded pages only is a lower bound, "50+ ad changes"
  return atLeast ? `${String(n)}+ ${many}` : `${String(n)} ${n === 1 ? one : many}`;
}

/**
 * "4 decisions wait for you: 3 ad changes and 1 memory edit. 1 more change is being sent or checked.";
 * the second sentence names the listed open actions that wait on MIA, so the count adds up to the
 * Pending list (P24.24). Null when nothing is open (the empty state says it). With `morePages`, older
 * pages of ad changes are not loaded yet, so the ad and in-progress counts read "50+" like the kind
 * chips (P24.46); the memory edits are all loaded and stay exact.
 */
export function decisionsText(
  ads: number,
  edits: number,
  inProgress = 0,
  morePages = false,
): string | null {
  const total = ads + edits;
  if (total <= 0) {
    if (inProgress <= 0) return null;
    // older pages may still hold a decision, so only the loaded ones are said to have none
    const none = morePages ? "No loaded decision waits for you." : "No decision waits for you.";
    return `${none} ${plural(inProgress, "change is", "changes are", morePages)} being sent or checked.`;
  }
  const more =
    inProgress > 0
      ? `${plural(inProgress, "more change is", "more changes are", morePages)} being sent or checked.`
      : null;
  const parts = [
    ads > 0 ? plural(ads, "ad change", "ad changes", morePages) : null,
    edits > 0 ? plural(edits, "memory edit", "memory edits") : null,
  ].filter((p): p is string => p !== null);
  const decisions = `${plural(total, "decision waits", "decisions wait", morePages)} for you: ${parts.join(" and ")}.`;
  return more === null ? decisions : `${decisions} ${more}`;
}

/**
 * What Off means, true to the list (P24.24): with changes still waiting from before the switch went off,
 * it says they stay and how they can be decided.
 */
export function masterOffCallout(waiting: number, inProgress = 0): string {
  const base =
    waiting > 0
      ? "Your agent can't suggest new changes and MIA sends nothing. Changes suggested before you turned this off still wait here: you can reject them now and approve them after you turn changes on in Guardrails."
      : "Your agent can't suggest changes and MIA sends nothing. Turn them on in Guardrails.";
  // P24.49: a change already sent is still read back while the switch is off
  return inProgress > 0
    ? `${base} Changes already sent are still read back; nothing new is sent.`
    : base;
}
