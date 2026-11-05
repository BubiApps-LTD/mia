// SPDX-License-Identifier: AGPL-3.0-only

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
