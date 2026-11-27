// SPDX-License-Identifier: AGPL-3.0-only

import { CloudAlertIcon } from "lucide-react";
import type { WarehousePublish } from "@/api/client";
import { PUBLISH_REASON_TEXT } from "@/connections/state";
import { LocalTime } from "@/components/local-time";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";

/**
 * The warehouse publish banner on Overview, Connections and Data (P11.50, U-03): while publishing
 * fails, new data has reached the lake but not the agents. It names when the failure began, its
 * reason and what agents see now. A panel banner, never a notification (ADR-0020); the error text is
 * the stored, redacted one (S-01). Nothing renders while publishing works.
 */
export function PublishBanner({ warehouse }: { warehouse: WarehousePublish | undefined }) {
  if (warehouse === undefined || !warehouse.failing || warehouse.publish_failing_since === null) {
    return null;
  }
  const reason = PUBLISH_REASON_TEXT[warehouse.reason ?? "other"];
  return (
    <Alert variant="warning" data-testid="publish-banner">
      <CloudAlertIcon aria-hidden="true" />
      <AlertTitle className="line-clamp-none">New data is not visible to agents yet</AlertTitle>
      <AlertDescription>
        <p>
          New data has not been published since{" "}
          <LocalTime value={warehouse.publish_failing_since} />: {reason}.{" "}
          {warehouse.published_at === null ? (
            "Agents see no data yet."
          ) : (
            <>
              Agents see data as of <LocalTime value={warehouse.published_at} />.
            </>
          )}
        </p>
        {warehouse.error === null ? null : (
          <details>
            <summary className="cursor-pointer">Error details</summary>
            <code className="mt-1 block text-xs break-all whitespace-pre-wrap">
              {warehouse.error}
            </code>
          </details>
        )}
      </AlertDescription>
    </Alert>
  );
}
