// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";

import type { BindingCreate, ProjectDetail } from "@/api/client";
import { PROJECTS_QUERY_KEY, projectQueryKey } from "@/api/queries";

export const SELECT_CLASS =
  "flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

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

/** Keeps the project's cached detail and the project list in step after a change. */
export function useProjectUpdate(onChange?: (detail: ProjectDetail) => void) {
  const queryClient = useQueryClient();
  return (detail: ProjectDetail) => {
    queryClient.setQueryData(projectQueryKey(detail.project.project_id), detail);
    void queryClient.invalidateQueries({ queryKey: PROJECTS_QUERY_KEY, exact: true });
    onChange?.(detail);
  };
}
