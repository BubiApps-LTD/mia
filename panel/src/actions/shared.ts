// SPDX-License-Identifier: AGPL-3.0-only

import type { ActionReview } from "@/api/client";

export type RejectCode = NonNullable<ActionReview["reject_reason_code"]>;

/** P24.12: the five reject codes the agent reads back from `actions_get`, in the panel's words. */
export const REJECT_CODES: readonly (readonly [RejectCode, string])[] = [
  ["too_large", "The change is too large"],
  ["wrong_target", "Wrong campaign or ad set"],
  ["stale_data", "Based on stale data"],
  ["not_now", "Not now"],
  ["other", "Other (say why)"],
];
export const REJECT_TEXT_MAX = 500;

export function rejectCodeLabel(code: string): string {
  return REJECT_CODES.find(([value]) => value === code)?.[1] ?? code;
}

export const PLATFORM_LABELS: Record<string, string> = {
  google_ads: "Google Ads",
  meta_ads: "Meta Ads",
  apple_ads: "Apple Ads",
  tiktok_ads: "TikTok Ads",
};

/**
 * What Undo can and cannot do (V-15, P13.23), shown next to every Undo: the panel's own wording of the
 * engine's notice, which stays in the API for agents.
 */
export const UNDO_NOTICE =
  "Undo restores the old setting. It can't refund money already spent or restore the platform's learning phase.";

export function platformLabel(source: string): string {
  return PLATFORM_LABELS[source] ?? source;
}

const STATUS_LABELS: Record<string, string> = {
  pending_approval: "Waiting for approval",
  approved: "Approved, not run yet",
  dispatching: "Being sent",
  applied: "Applied",
  partially_applied: "Partially applied",
  failed: "Failed",
  unknown: "Outcome unknown, being reconciled",
  reconciled_applied: "Applied (reconciled)",
  reconciled_failed: "Failed (reconciled)",
  reconciled_partially_applied: "Partially applied (reconciled)",
  stale: "Stale: changed on the platform, not sent",
  expired: "Expired",
  rejected: "Rejected",
  cancelled: "Cancelled",
  manual_required: "Apply manually in the platform",
};

export function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status;
}

/** A platform value as plain text (strings as they are, anything else as JSON). */
export function valueText(value: unknown): string {
  if (value === null || value === undefined) return "none";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

/** "set_daily_budget" -> "set daily budget". */
export function words(name: string): string {
  return name.replaceAll("_", " ");
}

/**
 * The panel's plain words for each catalog action type (P13.26, R-07). The catalog's own descriptions carry
 * the parameter syntax agents need over MCP, so the panel never shows them; it uses this map instead.
 */
const ACTION_TEXT: Record<string, { label: string; hint: string }> = {
  set_status: {
    label: "Pause or resume a campaign",
    hint: "Pause or resume a campaign, ad group or ad.",
  },
  set_daily_budget: {
    label: "Change a daily budget",
    hint: "Raise or lower a campaign's daily budget.",
  },
  set_bid_target: {
    label: "Change a bid target",
    hint: "Adjust a target CPA or ROAS within the current bid strategy. The strategy itself never changes.",
  },
  keywords_add: { label: "Add keywords", hint: "Add keywords to an ad group." },
  negative_keywords_add: {
    label: "Add negative keywords",
    hint: "Add negative keywords to a campaign or ad group.",
  },
  targeting_countries: {
    label: "Change target countries",
    hint: "Add or remove countries a campaign targets.",
  },
};

/** "Change a daily budget"; an action type the map does not know reads as its words. */
export function actionLabel(actionType: string): string {
  const known = ACTION_TEXT[actionType];
  if (known !== undefined) return known.label;
  const text = words(actionType);
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** One plain sentence on what the action type does; never the catalog's parameter syntax. */
export function actionHint(actionType: string, catalogText: string): string {
  return ACTION_TEXT[actionType]?.hint ?? catalogText.replace(/\s*\(params:[^)]*\)/g, "");
}

/** Built-in platform limits whose catalog wording reads like a spec, in the panel's words (R-07). */
const CONSTRAINT_TEXT: Record<string, string> = {
  "App campaign strategy type is locked: only the tCPA/tROAS value changes.":
    "App campaigns keep their bid strategy. Only the target CPA or ROAS value can change.",
  "Ad group pause in App campaigns follows SP-09; legacy App campaigns are rejected.":
    "Ad groups in App campaigns can be paused only where Google allows it. Older (legacy) App campaigns are refused.",
  "The budget is an average daily budget: daily spend can reach 2 times this amount.":
    "Google treats the budget as an average. Spend on a single day can reach twice the daily budget.",
};

export function constraintText(constraint: string): string {
  return CONSTRAINT_TEXT[constraint] ?? constraint;
}
