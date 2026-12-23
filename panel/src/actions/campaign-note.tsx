// SPDX-License-Identifier: AGPL-3.0-only

import { type CampaignNames, campaignName } from "@/actions/shared";
import { cn } from "@/lib/utils";

/**
 * The campaign ID, small and muted, beneath an entity named by its synced campaign ("campaign 40417736201";
 * P24.26). Nothing when the campaign has no synced name, as the label already reads "Campaign <id>".
 */
export function CampaignNote({
  campaignId,
  connectionId,
  names,
  className,
}: {
  campaignId: string;
  connectionId: string;
  names: CampaignNames;
  className?: string;
}) {
  if (campaignId === "" || campaignName(campaignId, connectionId, names) === null) return null;
  return (
    <span className={cn("block text-xs break-words text-muted-foreground", className)}>
      campaign <span className="font-mono break-all">{campaignId}</span>
    </span>
  );
}
