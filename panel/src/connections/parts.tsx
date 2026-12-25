// SPDX-License-Identifier: AGPL-3.0-only

import {
  CircleCheckIcon,
  CircleDashedIcon,
  CircleHelpIcon,
  CircleXIcon,
  ClockIcon,
  CloudUploadIcon,
  FlaskConicalIcon,
  FolderInputIcon,
  HourglassIcon,
  KeyRoundIcon,
  Lock,
  LogInIcon,
  RefreshCwIcon,
  Share2,
  TriangleAlertIcon,
} from "lucide-react";
import { useState } from "react";

import { STATUS_SWAP_MOTION } from "@/lib/motion";
import { cn } from "@/lib/utils";
import type { CardError, ConnectionSummary, ConnectionTestResult } from "@/api/client";
import { errorMessage, useApi } from "@/api/context";
import { ErrorText } from "@/components/form";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useConnectionUpdate } from "@/connections/shared";
import {
  connectionHealth,
  type Health,
  type HealthInput,
  type HealthKind,
  incrementalActivity,
  kindText,
  syncLine,
} from "@/connections/state";

type StatusVariant = "success" | "warning" | "destructive" | "muted" | "info";

/**
 * The one icon and tone per status (P13.25, R-13): every screen that shows a source's state (catalog
 * tile, provider dialog, Done, Projects, Overview, project Sources, Connections, connection page) draws
 * it from here, so "Key verified" has the same key icon everywhere.
 */
const STATUS_STYLE: Readonly<
  Record<HealthKind, { icon: typeof CircleCheckIcon; variant: StatusVariant }>
> = {
  demo: { icon: FlaskConicalIcon, variant: "info" },
  failed: { icon: CircleXIcon, variant: "destructive" },
  retrying: { icon: RefreshCwIcon, variant: "warning" },
  binding: { icon: FolderInputIcon, variant: "warning" },
  data: { icon: CircleCheckIcon, variant: "success" },
  unpublished: { icon: CloudUploadIcon, variant: "warning" },
  syncing: { icon: RefreshCwIcon, variant: "info" },
  queued: { icon: HourglassIcon, variant: "info" },
  verified: { icon: KeyRoundIcon, variant: "info" },
  needs_sign_in: { icon: LogInIcon, variant: "destructive" },
  expiring: { icon: ClockIcon, variant: "warning" },
  attention: { icon: TriangleAlertIcon, variant: "destructive" },
  untested: { icon: CircleHelpIcon, variant: "muted" },
  no_credential: { icon: CircleDashedIcon, variant: "muted" },
  off: { icon: CircleDashedIcon, variant: "muted" },
};

const TEXT_TONE: Readonly<Record<StatusVariant, string>> = {
  success: "text-success",
  warning: "text-warning",
  destructive: "text-destructive",
  info: "text-info",
  muted: "text-muted-foreground",
};

/** A status as a badge with its icon and words (never colour alone). */
export function StatusBadge({ health }: { health: Health }) {
  const { icon: Icon, variant } = STATUS_STYLE[health.kind];
  return (
    // keyed by the state, so a change (Key not tested → Key verified) cross-fades in (P13.13)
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

/** A status as an inline icon and words, for dense rows (catalog tiles, project source rows). */
export function StatusText({ health, className }: { health: Health; className?: string }) {
  const { icon: Icon, variant } = STATUS_STYLE[health.kind];
  return (
    <span
      key={health.kind}
      data-health={health.kind}
      className={cn("inline-flex min-w-0 items-center gap-1", STATUS_SWAP_MOTION, className)}
    >
      <Icon aria-hidden="true" className={cn("size-4 shrink-0", TEXT_TONE[variant])} />
      <span className="truncate">{health.text}</span>
    </span>
  );
}

/**
 * A status's icon alone, for a line that says the state in its own words (the Overview's first-sync
 * lines, P13.31): the same icon the Sources list shows for that state.
 */
export function StatusIcon({ health }: { health: Health }) {
  const { icon: Icon, variant } = STATUS_STYLE[health.kind];
  return (
    <Icon
      aria-hidden="true"
      data-health={health.kind}
      className={cn("size-4 shrink-0", TEXT_TONE[variant])}
    />
  );
}

/** A connection's status as a badge with an icon and words (never colour alone). */
export function HealthBadge({ connection }: { connection: HealthInput }) {
  return <StatusBadge health={connectionHealth(connection)} />;
}

/**
 * The connection's one sync line (P13.18): waiting with the next run in UTC, queued, running
 * with feed progress, or the newest day of data with the last and next sync. The reader's own time is in the
 * title. Nothing when the credential itself is the problem.
 */
export function SyncLine({
  connection,
  className,
  fallback,
}: {
  connection: HealthInput & Pick<ConnectionSummary, "last_sync_at" | "source">;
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
 * (`POST /api/connections/{id}/sync`); the connection's state then reads "queued" or "running". P11.44: only
 * a scheduled or manual pull of the connection (the incremental lane) disables it; a history import running
 * for days never does, and a pull already waiting is promoted by the backend.
 */
// R-25: a queued sync is not "in progress" yet
const SYNC_WORDS = { idle: "Sync now", queued: "Sync queued", running: "Syncing…" } as const;

export function SyncNowButton({
  connection,
  variant = "outline",
  size,
  label,
}: {
  connection: Pick<ConnectionSummary, "connection_id" | "sync">;
  variant?: "outline" | "default";
  size?: "sm";
  /** Names the source where several buttons share a screen ("Sync now: RevenueCat"). */
  label?: string;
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
  const activity = incrementalActivity(connection.sync);
  return (
    <span className="inline-flex flex-col gap-1">
      <Button
        variant={variant}
        size={size ?? "default"}
        disabled={!connection.sync.can_sync_now || busy || activity !== "idle"}
        onClick={() => void run()}
        {...(label === undefined ? {} : { "aria-label": `${SYNC_WORDS[activity]}: ${label}` })}
      >
        <RefreshCwIcon aria-hidden="true" />
        {SYNC_WORDS[activity]}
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
