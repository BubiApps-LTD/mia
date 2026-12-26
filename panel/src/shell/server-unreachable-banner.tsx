// SPDX-License-Identifier: AGPL-3.0-only

import { useQueryClient } from "@tanstack/react-query";
import { WifiOffIcon } from "lucide-react";
import { useEffect } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { UtcTime } from "@/components/utc-time";
import { useReachability } from "@/shell/reachability";

/** How often the panel asks again while the server cannot be reached. */
export const RETRY_INTERVAL_MS = 30_000;

/**
 * P24.35 (OPS-17): the one shell-level line that says the MIA server cannot be reached. It refetches
 * the active reads (same origin only, U-05) every 30 seconds and on "Try now"; the first answer clears
 * it. A server-side error such as a 500 never shows it.
 */
export function ServerUnreachableBanner() {
  const { unreachableSince } = useReachability();
  const queryClient = useQueryClient();
  const shown = unreachableSince !== null;
  useEffect(() => {
    if (!shown) return undefined;
    const timer = window.setInterval(() => {
      void queryClient.refetchQueries({ type: "active" });
    }, RETRY_INTERVAL_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [shown, queryClient]);
  if (unreachableSince === null) return null;
  return (
    <div className="border-b border-border px-6 py-3">
      <Alert
        variant="warning"
        role="status"
        data-reachability="unreachable"
        className="flex flex-wrap items-center gap-3"
      >
        <WifiOffIcon aria-hidden="true" className="size-4 shrink-0" />
        <AlertDescription className="block min-w-0 flex-1">
          <p>
            Can't reach the MIA server since <UtcTime value={unreachableSince} />. The panel tries
            again every 30 seconds; what you see may be out of date.
          </p>
        </AlertDescription>
        <Button
          size="sm"
          variant="outline"
          onClick={() => {
            void queryClient.refetchQueries({ type: "active" });
          }}
        >
          Try now
        </Button>
      </Alert>
    </div>
  );
}
