// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";

import type { BindingCreate, ProjectDetail } from "@/api/client";
import { CONNECTIONS_QUERY_KEY, PROJECTS_QUERY_KEY, projectQueryKey } from "@/api/queries";
import { formatAccountId } from "@/lib/ad-account";

export { SELECT_CLASS } from "@/theme/controls";

/** What part of a connection a binding selects, in the words the panel uses. */
export const SELECTOR_LABELS: Record<BindingCreate["selector_type"], string> = {
  store_app: "Store app",
  ad_account: "Ad account",
  campaign: "Campaign",
  rc_project: "RevenueCat project",
  adapty_app: "Adapty app",
  superwall_app: "Superwall application",
  ga4_property: "GA4 property",
  bq_dataset: "BigQuery dataset",
  ad_unit: "Ad unit",
  mmp_app: "MMP app",
  repo: "Repository",
};

/**
 * Keeps the project's cached detail, the project list and the connections (each lists the projects it
 * feeds, so an assignment changes it; P13.24) in step after a change.
 */
export function useProjectUpdate(onChange?: (detail: ProjectDetail) => void) {
  const queryClient = useQueryClient();
  return (detail: ProjectDetail) => {
    queryClient.setQueryData(projectQueryKey(detail.project.project_id), detail);
    void queryClient.invalidateQueries({ queryKey: PROJECTS_QUERY_KEY, exact: true });
    void queryClient.invalidateQueries({ queryKey: CONNECTIONS_QUERY_KEY, exact: true });
    onChange?.(detail);
  };
}

/** How one assigned part reads on the Sources tab: what it brings, then its ID (P13.20, V-05). */
const ASSIGNED_WORDS: Record<BindingCreate["selector_type"], string> = {
  store_app: "App",
  ad_account: "Campaigns in",
  campaign: "Campaign",
  rc_project: "RevenueCat project",
  adapty_app: "Adapty app",
  superwall_app: "Superwall application",
  ga4_property: "GA4 property",
  bq_dataset: "BigQuery dataset",
  ad_unit: "Ad unit",
  mmp_app: "App",
  repo: "Repository",
};

/**
 * One assigned part in plain words with its ID apart, e.g. `{ words: "Campaigns in", name: null,
 * id: "act_123" }`; with the name the source reported (P13.26, R-27) `name` is "Snap Notes Ads" and `id`
 * is written the network's way ("123-456-7890").
 */
export interface AssignedPart {
  words: string;
  name: string | null;
  id: string;
}

/**
 * The parts of a connection assigned to a project, in plain words ("Campaigns in Snap Notes Ads
 * (123-456-7890)", "Campaigns in act_123", "App …").
 */
export function assignedParts(
  bindings: readonly {
    source?: string;
    selector_type: string;
    selector_value: string;
    name?: string | null;
  }[],
): AssignedPart[] {
  return bindings.map((b) => ({
    words:
      b.selector_type in ASSIGNED_WORDS
        ? ASSIGNED_WORDS[b.selector_type as BindingCreate["selector_type"]]
        : "Part",
    name: b.name ?? null,
    id:
      b.selector_type === "ad_account"
        ? formatAccountId(b.source ?? "", b.selector_value)
        : b.selector_value,
  }));
}

const PART_PLURAL: Readonly<Record<string, string>> = {
  Campaign: "campaigns",
  App: "apps",
  "Ad unit": "ad units",
  Repository: "repositories",
};

/**
 * A source row's assigned parts as one count when there are more than two (P24.05, ux-audit X-06):
 * "3 campaigns", or "4 parts" for mixed kinds; `null` when the parts are few enough to list inline.
 */
export function partsSummary(parts: readonly AssignedPart[]): string | null {
  if (parts.length <= 2) return null;
  const words = new Set(parts.map((p) => p.words));
  const [only] = words;
  const plural = words.size === 1 && only !== undefined ? PART_PLURAL[only] : undefined;
  return `${String(parts.length)} ${plural ?? "parts"}`;
}
