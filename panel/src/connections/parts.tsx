// SPDX-License-Identifier: AGPL-3.0-only

import {
  CircleCheckIcon,
  CircleDashedIcon,
  CircleHelpIcon,
  ClockIcon,
  KeyRoundIcon,
  Lock,
  RefreshCwIcon,
  Share2,
  TriangleAlertIcon,
} from "lucide-react";
import { useState } from "react";

import { STATUS_SWAP_MOTION } from "@/lib/motion";
import type { CardError, ConnectionSummary, ConnectionTestResult } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ErrorText } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useConnectionUpdate } from "@/connections/shared";
import {
  connectionHealth,
  type HealthInput,
  type HealthKind,
  kindText,
  syncLine,
} from "@/connections/state";

const HEALTH: Record<
  HealthKind,
  {
    icon: typeof CircleCheckIcon;
    variant: "success" | "warning" | "destructive" | "muted" | "info";
  }
> = {
  data: { icon: CircleCheckIcon, variant: "success" },
  syncing: { icon: RefreshCwIcon, variant: "info" },
  verified: { icon: KeyRoundIcon, variant: "info" },
  expiring: { icon: ClockIcon, variant: "warning" },
  attention: { icon: TriangleAlertIcon, variant: "destructive" },
  untested: { icon: CircleHelpIcon, variant: "muted" },
  no_credential: { icon: CircleDashedIcon, variant: "muted" },
};

/** A connection's status as a badge with an icon and words (never colour alone). */
export function HealthBadge({ connection }: { connection: HealthInput }) {
  const health = connectionHealth(connection);
  const { icon: Icon, variant } = HEALTH[health.kind];
  return (
    // keyed by the state, so a change (Testing → Connected) cross-fades in (P13.13)
    <Badge
      key={health.kind}
      variant={variant}
      data-health={health.kind}
      className={STATUS_SWAP_MOTION}
    >
      <Icon aria-hidden="true" />
      {health.text}
    </Badge>
  );
}

/**
 * The connection's one sync line (P13.18): waiting with the next run in local time, queued, running
 * with feed progress, or the newest day of data with the last and next sync. The UTC time is in the
 * title. Nothing when the credential itself is the problem.
 */
export function SyncLine({
  connection,
  className,
  fallback,
}: {
  connection: HealthInput & Pick<ConnectionSummary, "last_sync_at">;
  className?: string;
  /** Said when the credential stops the sync (the list's cell is never empty). */
  fallback?: string;
}) {
  const line = syncLine(connection);
  if (line === null) {
    return fallback === undefined ? null : (
      <span className={className ?? "text-sm text-muted-foreground"}>{fallback}</span>
    );
  }
  return (
    <span
      className={className ?? "text-sm text-muted-foreground"}
      data-sync-line=""
      {...(line.title === undefined ? {} : { title: line.title })}
    >
      {line.text}
    </span>
  );
}

/**
 * "Sync now" (P13.18): asks the in-process scheduler to pull every data feed that is on right away
 * (`POST /api/connections/{id}/sync`); the connection's state then reads "queued" or "running".
 */
export function SyncNowButton({
  connection,
  variant = "outline",
}: {
  connection: Pick<ConnectionSummary, "connection_id" | "sync">;
  variant?: "outline" | "default";
}) {
  const client = useApi();
  const update = useConnectionUpdate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async () => {
    setBusy(true);
    setError(null);
    const { data, error: refused } = await client.POST("/api/connections/{connection_id}/sync", {
      params: { path: { connection_id: connection.connection_id } },
    });
    setBusy(false);
    if (data === undefined) {
      setError(errorMessage(refused, "The sync could not be started."));
      return;
    }
    update(data);
  };
  const waiting = connection.sync.activity !== "idle";
  return (
    <span className="inline-flex flex-col gap-1">
      <Button
        variant={variant}
        disabled={!connection.sync.can_sync_now || busy || waiting}
        onClick={() => void run()}
      >
        <RefreshCwIcon aria-hidden="true" />
        {waiting ? "Sync in progress" : "Sync now"}
      </Button>
      {error === null ? null : <ErrorText>{error}</ErrorText>}
    </span>
  );
}

/** Shared or Project-only, with the catalog legend's icon. */
export function KindBadge({ level }: { level: ConnectionSummary["level"] }) {
  const Icon = level === "account" ? Share2 : Lock;
  return (
    <Badge variant="outline">
      <Icon aria-hidden="true" />
      {kindText(level)}
    </Badge>
  );
}

/** A source's refusal (test or discovery) with its fix link. */
export function FailureText({ error }: { error: CardError }) {
  return (
    <div role="alert" className="space-y-1 text-sm">
      <p className="font-medium text-destructive">{error.reason}</p>
      {error.fix_url === null ? null : (
        <a href={error.fix_url} target="_blank" rel="noreferrer noopener" className="underline">
          How to fix this
        </a>
      )}
    </div>
  );
}

/** What a connection test answered. */
export function TestOutcome({ test }: { test: ConnectionTestResult | null }) {
  if (test === null) return null;
  if (test.ok) {
    return (
      <p role="status" className="text-sm">
        Connection works. {test.message}
      </p>
    );
  }
  return test.error === null ? null : <FailureText error={test.error} />;
}
