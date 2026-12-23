// SPDX-License-Identifier: AGPL-3.0-only

import {
  Ban,
  CircleCheck,
  CircleCheckBig,
  CircleDashed,
  CircleMinus,
  CircleX,
  Clock,
  Hand,
  Hourglass,
  type LucideIcon,
  NotebookPen,
  RefreshCw,
  Send,
  TriangleAlert,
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

/** A failed or partial outcome whose detail is the engine's read-back (`approval.py`): a mismatch. */
/**
 * An event's detail as the screen shows it (P24.23): a note MIA wrote (actor `system`: read-back, refusal,
 * reconcile notes) has its instants in the one UTC format; an admin's or agent's own text stays verbatim (S-08).
 */
export function engineDetail(event: { actor: string; detail: string | null }): string | null {
  if (event.detail === null) return null;
  return event.actor === "system" ? utcInText(event.detail) : event.detail;
}

export function isReadBack(detail: string | null | undefined): boolean {
  return detail?.startsWith("read-back at ") === true;
}

/**
 * The inbox state of an ad action from its status (`ACTION_STATUSES`) and the detail of the event that set
 * it: a failure whose detail is the read-back reads "Read-back mismatch".
 */
export function adState(status: string, detail?: string | null): InboxState {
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
      return isReadBack(detail)
        ? state("Read-back mismatch", TriangleAlert, "triangle-alert", "destructive")
        : state("Apply failed", CircleX, "circle-x", "destructive");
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

/** Every ad action and held memory write as one list, newest first. */
export function inboxItems(proposals: ProposalListItem[], held: HeldWrites[]): InboxItem[] {
  const items: InboxItem[] = [];
  for (const proposal of proposals) {
    for (const action of proposal.actions) {
      items.push({ kind: "ad", key: action.action_id, proposal, action, at: proposal.created_at });
    }
  }
  for (const project of held) {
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

function plural(n: number, one: string, many: string): string {
  return `${String(n)} ${n === 1 ? one : many}`;
}

/**
 * "4 decisions wait for you: 3 ad changes and 1 memory edit."; null when nothing waits (the empty state
 * says it).
 */
export function decisionsText(ads: number, edits: number): string | null {
  const total = ads + edits;
  if (total <= 0) return null;
  const parts = [
    ads > 0 ? plural(ads, "ad change", "ad changes") : null,
    edits > 0 ? plural(edits, "memory edit", "memory edits") : null,
  ].filter((p): p is string => p !== null);
  return `${plural(total, "decision waits", "decisions wait")} for you: ${parts.join(" and ")}.`;
}
